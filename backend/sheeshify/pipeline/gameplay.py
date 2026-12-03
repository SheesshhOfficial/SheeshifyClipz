"""When is the game on screen? (as opposed to "just chatting", starting-soon, break or end screens)

The transcript and loudness can't tell: a loud giveaway sounds as exciting as a car chase. The picture can.
Streams with a facecam show it as a small overlay only while the game is on, so we learn what that overlay's
fixed edges look like (from frames where the face is inside it) and check every sampled frame for them.
Without a facecam, a large face filling the picture means a talking-to-camera segment.
"""
from __future__ import annotations

import base64
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

import cv2
import numpy as np

from ..media import NO_WINDOW, CancelToken, ffmpeg_bin

STEP = 4.0                 # seconds between looks
WIDTH = 640
PRESENT = 0.75             # share of the overlay's fixed edges that must be there
BIG_FACE = 0.11            # (no facecam) a face this wide, relative to the frame, is a camera shot


def _frames(src: Path, start: float, length: float, height: int, cancel: Optional[CancelToken]) -> np.ndarray:
    """Gray frames every STEP seconds. Only keyframes are decoded, so hours of video take seconds."""
    cmd = [ffmpeg_bin(), "-v", "error", "-skip_frame", "nokey", "-ss", f"{start:.2f}", "-t", f"{length:.2f}",
           "-i", str(src), "-an", "-sn", "-vf", f"fps=1/{STEP},scale={WIDTH}:{height},format=gray", "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, creationflags=NO_WINDOW)
    if cancel:
        cancel._track(p)
    try:
        raw = p.stdout.read()
        p.wait()
    finally:
        if cancel:
            cancel._untrack(p)
        if p.poll() is None:
            p.kill()
    if cancel:
        cancel.check()
    size = WIDTH * height
    f = np.frombuffer(raw, np.uint8)
    f = f[: len(f) // size * size].reshape(-1, height, WIDTH)
    want = int(round(length / STEP))                 # keep every part exactly on the STEP grid
    if len(f) >= want:
        return f[:want]
    pad = f[-1:] if len(f) else np.zeros((1, height, WIDTH), np.uint8)
    return np.concatenate([f, np.repeat(pad, want - len(f), axis=0)])


def _edges(a: np.ndarray) -> np.ndarray:
    return (np.abs(cv2.Sobel(a, cv2.CV_16S, 1, 0)) > 60) | (np.abs(cv2.Sobel(a, cv2.CV_16S, 0, 1)) > 60)


_cascade: Optional[cv2.CascadeClassifier] = None


def _faces(gray: np.ndarray, min_side: int) -> list:
    global _cascade
    if _cascade is None:
        _cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_alt2.xml")
    return list(_cascade.detectMultiScale(cv2.equalizeHist(gray), 1.1, 5, minSize=(min_side, min_side)))


def _has_face(roi: np.ndarray) -> bool:
    """Is the streamer visible inside the overlay area? (a face, but not one filling it)"""
    big = cv2.resize(roi, None, fx=3, fy=3)
    found = _faces(big, 40)
    return bool(found) and max(b[2] for b in found) < big.shape[1] * 0.6


def _smooth(flags: np.ndarray) -> np.ndarray:
    """Majority of three looks: one odd frame does not flip the verdict."""
    if len(flags) < 3:
        return flags
    padded = np.concatenate([flags[:1], flags, flags[-1:]]).astype(np.int8)
    return (padded[:-2] + padded[1:-1] + padded[2:]) >= 2


def scan(src: Path, duration: float, facecam: Optional[dict], src_width: int, src_height: int,
         cancel: Optional[CancelToken] = None, on_progress: Optional[Callable[[float], None]] = None) -> dict:
    """{step, gameplay:[0/1 per step], share, method}. method "unknown" = could not tell (don't filter)."""
    height = max(2, int(round(WIDTH * src_height / src_width / 2)) * 2)
    total = int(duration / STEP)
    if total < 3:
        return {"step": STEP, "gameplay": [], "share": 1.0, "method": "unknown"}
    parts = min(24, max(1, total // 30))
    per = total // parts
    jobs = [(i * per, per if i < parts - 1 else total - i * per) for i in range(parts)]

    roi_box = None
    if facecam:
        roi_box = (max(0, int(facecam["x"] * WIDTH) - 6), max(0, int(facecam["y"] * height) - 6),
                   min(WIDTH, int((facecam["x"] + facecam["w"]) * WIDTH) + 6),
                   min(height, int((facecam["y"] + facecam["h"]) * height) + 6))
    done = [0]

    def work(job):
        first, count = job
        frames = _frames(src, first * STEP, count * STEP, height, cancel)
        if roi_box:                                   # keep only the overlay area: hours stay small in RAM
            x0, y0, x1, y1 = roi_box
            out = frames[:, y0:y1, x0:x1].copy()
        else:
            out = np.array([not any(b[2] > WIDTH * BIG_FACE for b in _faces(f, int(WIDTH * BIG_FACE))) for f in frames])
        done[0] += 1
        if on_progress:
            on_progress(done[0] / len(jobs))
        return out

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(work, jobs))

    if not roi_box:
        flags, method = _smooth(np.concatenate(results)), "faces"
    else:
        rois = np.concatenate(results)
        stride = max(1, len(rois) // 300)
        seeds = [i for i in range(0, len(rois), stride) if _has_face(rois[i])]
        if len(seeds) < 8:
            return {"step": STEP, "gameplay": [], "share": 1.0, "method": "unknown"}
        template = np.stack([_edges(rois[i]) for i in seeds]).mean(axis=0) >= 0.7
        pixels = int(template.sum())
        if pixels < 150:
            return {"step": STEP, "gameplay": [], "share": 1.0, "method": "unknown"}
        kernel = np.ones((3, 3), np.uint8)
        score = _scores(rois, template)
        flags, method = _smooth(score >= PRESENT), "overlay"
        learned = {"box": list(roi_box), "shape": list(template.shape),
                   "bits": base64.b64encode(np.packbits(template).tobytes()).decode()}

    share = float(flags.mean())
    if share < 0.08:                                  # almost nothing qualifies: more likely we misread the stream
        return {"step": STEP, "gameplay": [], "share": share, "method": "unknown"}
    return {"step": STEP, "gameplay": flags.astype(int).tolist(), "share": round(share, 3), "method": method,
            **({"template": learned, "height": height} if method == "overlay" else {})}


def _scores(rois, template: np.ndarray) -> np.ndarray:
    """Share of the overlay's fixed edges present in each cropped overlay area."""
    kernel, pixels = np.ones((3, 3), np.uint8), max(1, int(template.sum()))
    return np.array([(cv2.dilate(_edges(r).astype(np.uint8), kernel).astype(bool) & template).sum() / pixels for r in rois])


def overlay_missing(info: Optional[dict], frames: list[np.ndarray]) -> int:
    """How many of these (BGR or gray) frames do NOT show the game's facecam overlay. 0 when it can't be told."""
    t = (info or {}).get("template")
    if not t:
        return 0
    shape = tuple(t["shape"])
    template = np.unpackbits(np.frombuffer(base64.b64decode(t["bits"]), np.uint8))[: shape[0] * shape[1]].reshape(shape).astype(bool)
    x0, y0, x1, y1 = t["box"]
    rois = []
    for f in frames:
        gray = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) if f.ndim == 3 else f
        rois.append(cv2.resize(gray, (WIDTH, info["height"]))[y0:y1, x0:x1])
    return int((_scores(rois, template) < 0.6).sum())


def cached_scan(cache: Path, source: dict, facecam: Optional[dict], cancel: Optional[CancelToken] = None,
                on_progress: Optional[Callable[[float], None]] = None) -> dict:
    """scan() once per video and facecam box; the answer is kept in the video's cache folder."""
    key = "_".join(f"{facecam[k]:.3f}" for k in "xywh") if facecam else "nocam"
    f = cache / f"scenes_{key}.json"
    if f.exists():
        info = json.loads(f.read_text())
        if info.get("method") != "overlay" or info.get("template"):
            return info
    info = scan(Path(source["path"]), source["duration"], facecam, source["width"], source["height"], cancel, on_progress)
    f.write_text(json.dumps(info))
    return info


def mask(info: Optional[dict], n: int, hop: float) -> Optional[np.ndarray]:
    """The verdict resampled to a grid of n points every `hop` seconds, or None when unknown."""
    if not info or info.get("method") == "unknown" or not info.get("gameplay"):
        return None
    g = np.array(info["gameplay"], dtype=bool)
    idx = np.minimum((np.arange(n) * hop / info["step"]).astype(int), len(g) - 1)
    return g[idx]
