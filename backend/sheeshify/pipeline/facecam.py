"""Find the streamer's facecam overlay automatically.

Game faces move around the frame; a webcam overlay is a face that stays in the same place for the whole
stream, usually inside a rectangle with persistent straight edges. We sample frames, keep faces that
stay put, then snap the rectangle to persistent edges (or the frame border). The user can always
redraw the region in the UI - this only provides a good starting point.
"""
from __future__ import annotations

import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from ..media import NO_WINDOW, ffmpeg_bin

SAMPLES = 48
DETECT_WIDTH = 1280        # webcam faces are small: look at them at a decent size
MAX_FACE = 0.12            # wider than this share of the frame = a full-screen camera shot, not an overlay


def grab_frame(src: Path, t: float, width: Optional[int] = None) -> Optional[np.ndarray]:
    """One frame at time t via ffmpeg. (OpenCV's own seeking times out on multi-hour Twitch recordings.)"""
    cmd = [ffmpeg_bin(), "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(src), "-frames:v", "1", "-an", "-sn"]
    if width:
        cmd += ["-vf", f"scale='min({width},iw)':-2"]
    cmd += ["-f", "image2pipe", "-vcodec", "bmp", "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=90, creationflags=NO_WINDOW).stdout
    except subprocess.TimeoutExpired:
        return None
    return cv2.imdecode(np.frombuffer(out, np.uint8), cv2.IMREAD_COLOR) if out else None


def _grab_many(src: Path, times: list[float], width: Optional[int]) -> list[tuple[float, np.ndarray]]:
    with ThreadPoolExecutor(max_workers=4) as ex:
        frames = list(ex.map(lambda t: grab_frame(src, t, width), times))
    return [(t, f) for t, f in zip(times, frames) if f is not None]


def sample_frames(src: Path, duration: float, n: int = SAMPLES, width: int = 960,
                  start: float = 0.04, stop: float = 0.96) -> list[tuple[float, np.ndarray]]:
    return _grab_many(src, [duration * (start + (stop - start) * i / max(1, n - 1)) for i in range(n)], width)


def _cascades() -> list[cv2.CascadeClassifier]:
    base = cv2.data.haarcascades
    names = ["haarcascade_frontalface_alt2.xml", "haarcascade_frontalface_default.xml"]
    return [cv2.CascadeClassifier(base + n) for n in names]


def _same(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return abs((ax + aw / 2) - (bx + bw / 2)) < max(aw, bw) / 2 and abs((ay + ah / 2) - (by + bh / 2)) < max(ah, bh) / 2


def _detect_faces(gray: np.ndarray, cascades) -> list[tuple[int, int, int, int]]:
    h, w = gray.shape
    min_side = max(18, int(min(w, h) * 0.035))
    boxes: list[tuple[int, int, int, int]] = []
    for c in cascades:
        for b in c.detectMultiScale(gray, scaleFactor=1.08, minNeighbors=6, minSize=(min_side, min_side)):
            box = tuple(int(v) for v in b)
            if not any(_same(box, other) for other in boxes):
                boxes.append(box)
    return boxes


def _persistent_edges(frames: list[np.ndarray], strength: int = 90) -> tuple[np.ndarray, np.ndarray]:
    """Fraction of frames in which each pixel has a vertical / horizontal edge."""
    h, w = frames[0].shape[:2]
    vx = np.zeros((h, w), np.float32)
    hy = np.zeros((h, w), np.float32)
    for f in frames:
        g = cv2.GaussianBlur(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (3, 3), 0)
        gx = np.abs(cv2.Sobel(g, cv2.CV_16S, 1, 0, ksize=3))
        gy = np.abs(cv2.Sobel(g, cv2.CV_16S, 0, 1, ksize=3))
        vx += (gx > strength)
        hy += (gy > strength)
    return vx / len(frames), hy / len(frames)


def _snap(edge: np.ndarray, face: tuple[int, int, int, int], axis_len: int, side: str,
          limit: int, other: tuple[int, int], vertical_lines: bool) -> Optional[int]:
    """Find the nearest persistent line beyond the face on one side. `edge` is the persistence map."""
    x, y, w, h = face
    lo, hi = other
    best, best_cov = None, 0.0
    rng = range(limit)
    for d in rng:
        if side in ("left", "top"):
            pos = (x if vertical_lines else y) - d
        else:
            pos = (x + w if vertical_lines else y + h) + d
        if pos < 1 or pos >= axis_len - 1:
            break
        for dp in (0, 1):  # tolerate 1 px offset
            p = min(axis_len - 1, pos + dp)
            line = edge[lo:hi, p] if vertical_lines else edge[p, lo:hi]
            cov = float((line >= 0.6).mean()) if line.size else 0.0
            if cov > best_cov:
                best_cov, best = cov, pos
        if best_cov >= 0.85 and d > 0:
            break
    return best if best_cov >= 0.7 else None


def detect(src: Path, duration: float) -> dict:
    """Returns {found, region:{x,y,w,h} normalized, confidence, method}."""
    frames_t = sample_frames(src, duration, width=DETECT_WIDTH)
    if len(frames_t) < 6:
        return {"found": False, "reason": "could not read frames"}
    frames = [f for _, f in frames_t]
    h, w = frames[0].shape[:2]
    if not hasattr(cv2, "CascadeClassifier"):
        return {"found": False, "reason": "this OpenCV build has no face detector (install opencv-python 4.x)"}
    cascades = _cascades()

    per_frame: list[list[tuple[int, int, int, int]]] = []
    for f in frames:
        g = cv2.equalizeHist(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY))
        per_frame.append(_detect_faces(g, cascades))

    # cluster by centre; a webcam face is present in >=40% of samples at ~the same place
    clusters: list[dict] = []
    for fi, boxes in enumerate(per_frame):
        for (x, y, bw, bh) in boxes:
            if bw > w * MAX_FACE:
                continue
            cx, cy = x + bw / 2, y + bh / 2
            for c in clusters:
                if abs(c["cx"] - cx) < w * 0.08 and abs(c["cy"] - cy) < h * 0.10:
                    c["boxes"].append((x, y, bw, bh))
                    c["frames"].add(fi)
                    n = len(c["boxes"])
                    c["cx"] += (cx - c["cx"]) / n
                    c["cy"] += (cy - c["cy"]) / n
                    break
            else:
                clusters.append({"cx": cx, "cy": cy, "boxes": [(x, y, bw, bh)], "frames": {fi}})
    if not clusters:
        return {"found": False, "reason": "no stable face"}
    best = max(clusters, key=lambda c: len(c["frames"]))
    support = len(best["frames"]) / len(frames)
    strong = support >= 0.35
    if not strong and (support < 0.12 or len(best["frames"]) < 5):
        return {"found": False, "reason": f"face not stable ({support:.0%})"}

    arr = np.array(best["boxes"], dtype=np.float32)
    fx, fy, fw, fh = [int(v) for v in np.median(arr, axis=0)]
    face = (fx, fy, fw, fh)

    supporting = [frames[i] for i in sorted(best["frames"])]
    reach = int(max(fw, fh) * 2.8)
    columns, rows = (max(0, fx - fw // 2), min(w, fx + fw + fw // 2)), (max(0, fy - fh // 2), min(h, fy + fh + fh // 2))
    # strong edges first; a dark cam against a dark game scene needs the more sensitive second pass
    for strength in (90, 60):
        vx, hy = _persistent_edges(supporting, strength)
        tops = _snap(hy, face, h, "top", reach, columns, False)
        bots = _snap(hy, face, h, "bottom", reach, columns, False)
        lefts = _snap(vx, face, w, "left", reach, rows, True)
        rights = _snap(vx, face, w, "right", reach, rows, True)
        if sum(v is not None for v in (tops, bots, lefts, rights)) >= 3:
            break

    # the webcam box often touches the frame corner: snap to the border when the face is close to it
    cx, cy = fx + fw / 2, fy + fh / 2
    top = tops if tops is not None else (0 if cy < h * 0.35 else None)
    bottom = bots if bots is not None else (h if cy > h * 0.65 else None)
    left = lefts if lefts is not None else (0 if cx < w * 0.35 else None)
    right = rights if rights is not None else (w if cx > w * 0.65 else None)
    sides = sum(v is not None for v in (tops, bots, lefts, rights))
    # seen less often than usual: only believe it when a clear overlay rectangle surrounds the face
    if not strong and sides < 3:
        return {"found": False, "reason": f"face not stable ({support:.0%}) and no overlay border around it"}
    method = "edges" if sides >= 2 else "face-expand"

    # fall back to expanding the face box (typical webcam framing: face ~ 40% of the box)
    ex_w, ex_h = fw * 2.4, fh * 2.2
    x0 = left if left is not None else max(0, cx - ex_w / 2)
    x1 = right if right is not None else min(w, cx + ex_w / 2)
    y0 = top if top is not None else max(0, cy - ex_h * 0.45)
    y1 = bottom if bottom is not None else min(h, cy + ex_h * 0.55)
    if (x1 - x0) < fw * 1.3 or (y1 - y0) < fh * 1.3:
        x0, x1 = max(0, cx - ex_w / 2), min(w, cx + ex_w / 2)
        y0, y1 = max(0, cy - ex_h * 0.45), min(h, cy + ex_h * 0.55)
        method = "face-expand"
    # sanity: a facecam never fills more than ~45% of the frame
    if (x1 - x0) * (y1 - y0) > 0.45 * w * h:
        return {"found": False, "reason": "region too large"}

    region = {"x": round(x0 / w, 4), "y": round(y0 / h, 4),
              "w": round((x1 - x0) / w, 4), "h": round((y1 - y0) / h, 4)}
    conf = round(min(1.0, 0.6 + 0.4 * support) if sides >= 3 else min(1.0, support * (1.0 if method == "edges" else 0.75)), 2)
    return {"found": True, "region": region, "confidence": conf, "method": method,
            "face": {"x": round(fx / w, 4), "y": round(fy / h, 4), "w": round(fw / w, 4), "h": round(fh / h, 4)}}


def save_preview_frames(src: Path, duration: float, out_dir: Path, count: int = 5) -> list[Path]:
    """Evenly spaced JPEGs used by the setup screen to draw regions on. frame_i is always time i."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    times = [duration * (0.08 + 0.84 * i / max(1, count - 1)) for i in range(count)]
    for t, frame in _grab_many(src, times, None):
        p = out_dir / f"frame_{times.index(t)}.jpg"
        cv2.imwrite(str(p), frame, [cv2.IMWRITE_JPEG_QUALITY, 88])
        paths.append(p)
    return paths
