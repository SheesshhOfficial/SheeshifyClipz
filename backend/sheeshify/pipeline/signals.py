"""Non-text highlight signals: audio loudness spikes and visual motion."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from ..media import NO_WINDOW, CancelToken, ffmpeg_bin

HOP = 0.5  # seconds per sample on every signal curve


def _rolling_median(x: np.ndarray, win: int) -> np.ndarray:
    n = len(x)
    out = np.empty(n)
    half = win // 2
    for i in range(n):
        lo, hi = max(0, i - half), min(n, i + half + 1)
        out[i] = np.median(x[lo:hi])
    return out


def audio_energy(wav: Path, duration: float, cancel: Optional[CancelToken] = None) -> dict:
    """Loudness curve from the 16 kHz mono wav. z = how far above the local (60 s) baseline, in robust sigmas."""
    cmd = [ffmpeg_bin(), "-v", "error", "-i", str(wav), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, creationflags=NO_WINDOW)
    assert p.stdout is not None
    step = int(16000 * HOP)
    block = step * 2 * 120            # one minute of 16-bit samples at a time: hours of audio stay cheap
    rms_parts, peak_parts = [], []
    try:
        while True:
            raw = p.stdout.read(block)
            if cancel:
                cancel.check()
            n = len(raw) // (step * 2)
            if n == 0:
                break
            frames = np.frombuffer(raw[: n * step * 2], dtype=np.int16).astype(np.float32).reshape(n, step) / 32768.0
            rms_parts.append(np.sqrt((frames ** 2).mean(axis=1) + 1e-10))
            # peak/crest: sudden shouts have high short-term peak relative to rms
            peak_parts.append(np.abs(frames).max(axis=1))
    finally:
        if p.poll() is None and cancel and cancel.cancelled:
            p.kill()
        p.wait()
    rms = np.concatenate(rms_parts) if rms_parts else np.full(1, 1e-5, dtype=np.float32)
    peak = np.concatenate(peak_parts) if peak_parts else np.zeros(1, dtype=np.float32)
    db = 20 * np.log10(rms + 1e-6)
    base = _rolling_median(db, 120)
    dev = db - base
    mad = float(np.median(np.abs(dev - np.median(dev)))) * 1.4826 + 1e-3
    z = dev / mad
    return {
        "hop": HOP,
        "db": np.round(db, 2).tolist(),
        "z": np.round(z, 2).tolist(),
        "peak": np.round(peak, 3).tolist(),
        "silence_db": float(np.percentile(db, 15)),
    }


def _motion_chunk(src: Path, start: float, length: float, fps: float, cancel: Optional[CancelToken]) -> np.ndarray:
    w, h = 64, 36
    cmd = [ffmpeg_bin(), "-v", "error", "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(src), "-an", "-sn",
           "-vf", f"fps={fps},scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, creationflags=NO_WINDOW)
    if cancel:
        cancel._track(p)
    assert p.stdout is not None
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
    fr = np.frombuffer(raw, dtype=np.uint8)
    fr = fr[: (len(fr) // (w * h)) * w * h].reshape(-1, w * h).astype(np.float32)
    if len(fr) < 2:
        return np.zeros(len(fr), dtype=np.float32)
    d = np.abs(np.diff(fr, axis=0)).mean(axis=1)
    return np.concatenate([[d[0]], d])


def video_motion(src: Path, duration: float, fps: float = 2.0,
                 on_progress: Optional[Callable[[float], None]] = None,
                 cancel: Optional[CancelToken] = None, workers: int = 0) -> dict:
    """Mean absolute frame difference on a tiny gray stream = how much is happening on screen.
    The video is decoded in parallel chunks (decode is the bottleneck, not the maths)."""
    import os
    from concurrent.futures import ThreadPoolExecutor

    workers = workers or max(2, min(6, (os.cpu_count() or 8) // 3))
    n_chunks = workers * 2
    span = duration / n_chunks
    jobs = [(i * span, span) for i in range(n_chunks)]
    done = [0]

    def run(j: tuple[float, float]) -> np.ndarray:
        out = _motion_chunk(src, j[0], j[1], fps, cancel)
        want = int(round(j[1] * fps))          # keep every chunk exactly on the 1/fps grid
        out = out[:want] if len(out) >= want else np.concatenate([out, np.full(want - len(out), out[-1] if len(out) else 0.0)])
        done[0] += 1
        if on_progress:
            on_progress(done[0] / n_chunks)
        return out

    with ThreadPoolExecutor(max_workers=workers) as ex:
        parts = list(ex.map(run, jobs))
    d = np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)
    if d.size == 0:
        return {"hop": 1.0 / fps, "m": [], "z": []}
    per = max(1, int(round(HOP * fps)))
    pooled = np.array([d[i:i + per].max() for i in range(0, len(d), per)])
    base = _rolling_median(pooled, 120)
    dev = pooled - base
    mad = float(np.median(np.abs(dev - np.median(dev)))) * 1.4826 + 1e-3
    return {"hop": HOP, "m": np.round(pooled, 3).tolist(), "z": np.round(dev / mad, 2).tolist()}
