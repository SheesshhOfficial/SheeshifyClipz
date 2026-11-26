"""Find the streamer's facecam overlay automatically.

Game faces move around the frame; a webcam overlay is a face that stays in the same place for the whole
stream, usually inside a rectangle with persistent straight edges. We sample frames, keep faces that
stay put, then snap the rectangle to persistent edges (or the frame border). The user can always
redraw the region in the UI - this only provides a good starting point.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import cv2
import numpy as np

SAMPLES = 24


def sample_frames(src: Path, duration: float, n: int = SAMPLES, width: int = 960,
                  start: float = 0.04, stop: float = 0.96) -> list[tuple[float, np.ndarray]]:
    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        return []
    out: list[tuple[float, np.ndarray]] = []
    try:
        for i in range(n):
            t = duration * (start + (stop - start) * i / max(1, n - 1))
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            h, w = frame.shape[:2]
            if w > width:
                frame = cv2.resize(frame, (width, int(h * width / w)), interpolation=cv2.INTER_AREA)
            out.append((t, frame))
    finally:
        cap.release()
    return out


def _cascades() -> list[cv2.CascadeClassifier]:
    base = cv2.data.haarcascades
    names = ["haarcascade_frontalface_alt2.xml", "haarcascade_frontalface_default.xml"]
    return [cv2.CascadeClassifier(base + n) for n in names]


def _detect_faces(gray: np.ndarray, cascades) -> list[tuple[int, int, int, int]]:
    h, w = gray.shape
    min_side = max(18, int(min(w, h) * 0.035))
    boxes: list[tuple[int, int, int, int]] = []
    for c in cascades:
        found = c.detectMultiScale(gray, scaleFactor=1.08, minNeighbors=6, minSize=(min_side, min_side))
        boxes.extend(tuple(int(v) for v in b) for b in found)
        if len(found):
            break
    return boxes


def _persistent_edges(frames: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """Fraction of frames in which each pixel has a vertical / horizontal edge."""
    h, w = frames[0].shape[:2]
    vx = np.zeros((h, w), np.float32)
    hy = np.zeros((h, w), np.float32)
    for f in frames:
        g = cv2.GaussianBlur(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (3, 3), 0)
        gx = np.abs(cv2.Sobel(g, cv2.CV_16S, 1, 0, ksize=3))
        gy = np.abs(cv2.Sobel(g, cv2.CV_16S, 0, 1, ksize=3))
        vx += (gx > 90)
        hy += (gy > 90)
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
    frames_t = sample_frames(src, duration)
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
            cx, cy = x + bw / 2, y + bh / 2
            for c in clusters:
                if abs(c["cx"] - cx) < w * 0.05 and abs(c["cy"] - cy) < h * 0.07 and fi not in c["frames"]:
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
    if support < 0.35:
        return {"found": False, "reason": f"face not stable ({support:.0%})"}

    arr = np.array(best["boxes"], dtype=np.float32)
    fx, fy, fw, fh = [int(v) for v in np.median(arr, axis=0)]
    face = (fx, fy, fw, fh)

    vx, hy = _persistent_edges(frames)
    reach = int(max(fw, fh) * 2.6)
    tops = _snap(hy, face, h, "top", reach, (max(0, fx - fw // 2), min(w, fx + fw + fw // 2)), False)
    bots = _snap(hy, face, h, "bottom", reach, (max(0, fx - fw // 2), min(w, fx + fw + fw // 2)), False)
    lefts = _snap(vx, face, w, "left", reach, (max(0, fy - fh // 2), min(h, fy + fh + fh // 2)), True)
    rights = _snap(vx, face, w, "right", reach, (max(0, fy - fh // 2), min(h, fy + fh + fh // 2)), True)

    # the webcam box often touches the frame corner: snap to the border when the face is close to it
    near = 0.12
    cx, cy = fx + fw / 2, fy + fh / 2
    top = tops if tops is not None else (0 if cy < h * 0.35 else None)
    bottom = bots if bots is not None else (h if cy > h * 0.65 else None)
    left = lefts if lefts is not None else (0 if cx < w * 0.35 else None)
    right = rights if rights is not None else (w if cx > w * 0.65 else None)
    method = "edges" if sum(v is not None for v in (tops, bots, lefts, rights)) >= 2 else "face-expand"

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
    conf = round(min(1.0, support * (1.0 if method == "edges" else 0.75)), 2)
    return {"found": True, "region": region, "confidence": conf, "method": method,
            "face": {"x": round(fx / w, 4), "y": round(fy / h, 4), "w": round(fw / w, 4), "h": round(fh / h, 4)}}


def save_preview_frames(src: Path, duration: float, out_dir: Path, count: int = 5) -> list[Path]:
    """Evenly spaced JPEGs used by the setup screen to draw regions on."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    cap = cv2.VideoCapture(str(src))
    try:
        for i in range(count):
            t = duration * (0.08 + 0.84 * i / max(1, count - 1))
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            ok, frame = cap.read()
            if not ok:
                continue
            p = out_dir / f"frame_{i}.jpg"
            cv2.imwrite(str(p), frame, [cv2.IMWRITE_JPEG_QUALITY, 88])
            paths.append(p)
    finally:
        cap.release()
    return paths
