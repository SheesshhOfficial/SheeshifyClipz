"""The campaign songs: the artists' official uploads, kept in data/songs and played over the muted clip."""
from __future__ import annotations

import subprocess
import json
import threading
from functools import lru_cache
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from .. import config, media

HOP = 0.25
_RATE = 4000
_lock = threading.Lock()


def path(track: dict) -> Path:
    return config.DATA / "songs" / track["file"]


def ensure(track: dict, log: Callable[[str], None] = lambda m: None) -> Path:
    """The song file, downloaded from the official upload if it isn't here yet."""
    target = path(track)
    if target.exists():
        return target
    import yt_dlp
    from ..pipeline.download import _base_opts

    log(f"Downloading the song “{track['name']}” from its official upload")
    target.parent.mkdir(parents=True, exist_ok=True)
    opts = _base_opts() | {"format": "bestaudio[ext=m4a]/bestaudio", "outtmpl": str(target.with_suffix(".%(ext)s")),
                           "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "m4a"}]}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([track["source"]])
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Couldn't download the song “{track['name']}”: {str(exc)[:200]}") from exc
    if not target.exists():
        raise ValueError(f"Couldn't download the song “{track['name']}”")
    return target


def _defaults_file() -> Path:
    return config.DATA / "song_defaults.json"


def _defaults() -> dict:
    try:
        return json.loads(_defaults_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def default_start(track: dict) -> Optional[float]:
    """Where the user wants this song to start in new clips (None: let the app find the strong part)."""
    return _defaults().get(track["file"])


def set_default_start(track: dict, start: Optional[float]) -> None:
    with _lock:
        data = _defaults()
        if start is None:
            data.pop(track["file"], None)
        else:
            data[track["file"]] = round(float(start), 2)
        _defaults_file().write_text(json.dumps(data, indent=2), encoding="utf-8")


@lru_cache(maxsize=16)
def _loudness(file: str, mtime: float) -> np.ndarray:
    raw = subprocess.run([media.ffmpeg_bin(), "-v", "error", "-i", file, "-ac", "1", "-ar", str(_RATE), "-f", "f32le", "-"],
                         capture_output=True, check=True, creationflags=media.NO_WINDOW).stdout
    samples = np.frombuffer(raw, dtype=np.float32)
    step = int(_RATE * HOP)
    n = len(samples) // step
    return np.sqrt(np.mean(samples[: n * step].reshape(n, step) ** 2, axis=1))


def loudness(file: Path) -> np.ndarray:
    return _loudness(str(file), file.stat().st_mtime)


def duration(file: Path) -> float:
    return len(loudness(file)) * HOP


def best_start(file: Path, length: float) -> float:
    """Where to start the song so the clip opens on a strong part: a loud stretch that follows a quieter one (a drop)."""
    level = loudness(file)
    window = int(length / HOP)
    last = len(level) - window
    if last <= 0:
        return 0.0
    around = int(4 / HOP)
    best, best_score = 0, -1.0
    for i in range(0, last + 1):
        before = level[max(0, i - around):i]
        jump = float(level[i:i + around].mean() - before.mean()) if len(before) == around else 0.0
        score = float(level[i:i + window].mean()) + 0.6 * max(0.0, jump)
        if score > best_score:
            best, best_score = i, score
    return round(best * HOP, 2)


def mix(video: Path, song: Path, start: float, length: float, out: Path, cancel: Optional[media.CancelToken] = None) -> None:
    """`video`'s picture with only the song as audio (the stream's own sound is dropped). Speed is never changed."""
    fade = f"afade=t=in:st=0:d=0.05,afade=t=out:st={max(0.0, length - 0.35):.3f}:d=0.35"
    media.run([media.ffmpeg_bin(), "-y", "-v", "error", "-i", str(video), "-ss", f"{start:.3f}", "-t", f"{length:.3f}",
               "-i", str(song), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-af", fade, "-c:a", "aac", "-b:a", "192k",
               "-ar", "48000", "-t", f"{length:.3f}", "-movflags", "+faststart", str(out)], cancel)
