"""ffmpeg / ffprobe helpers: probing, audio extraction, cancellable runs with progress."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
AUDIO_CACHE_NAME = "audio_timeline.wav"
TIMELINE_AUDIO_FILTER = "aresample=async=1:first_pts=0"


class Cancelled(Exception):
    pass


class CancelToken:
    """Thread-safe cancel flag that can also kill a running subprocess."""

    def __init__(self) -> None:
        self._ev = threading.Event()
        self._procs: set[subprocess.Popen] = set()
        self._lock = threading.Lock()

    def cancel(self) -> None:
        self._ev.set()
        with self._lock:
            for p in list(self._procs):
                try:
                    p.kill()
                except OSError:
                    pass

    @property
    def cancelled(self) -> bool:
        return self._ev.is_set()

    def check(self) -> None:
        if self._ev.is_set():
            raise Cancelled()

    def _track(self, p: subprocess.Popen) -> None:
        with self._lock:
            self._procs.add(p)

    def _untrack(self, p: subprocess.Popen) -> None:
        with self._lock:
            self._procs.discard(p)


def _find(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    # winget installs ffmpeg under a versioned folder that may not be on PATH for GUI-launched apps
    local = os.environ.get("LOCALAPPDATA")
    if local:
        base = Path(local) / "Microsoft" / "WinGet" / "Packages"
        if base.exists():
            for hit in base.rglob(f"{name}.exe"):
                return str(hit)
    raise FileNotFoundError(f"{name} not found. Install FFmpeg and make sure it is on PATH.")


_cache: dict[str, str] = {}


def ffmpeg_bin() -> str:
    if "ffmpeg" not in _cache:
        _cache["ffmpeg"] = _find("ffmpeg")
    return _cache["ffmpeg"]


def ffprobe_bin() -> str:
    if "ffprobe" not in _cache:
        _cache["ffprobe"] = _find("ffprobe")
    return _cache["ffprobe"]


def probe(path: Path) -> dict:
    out = subprocess.run(
        [ffprobe_bin(), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True, creationflags=NO_WINDOW, check=True,
    ).stdout
    data = json.loads(out)
    v = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
    if v is None:
        raise ValueError("No video stream found")
    num, _, den = (v.get("avg_frame_rate") or v.get("r_frame_rate") or "30/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 30.0
    dur = float(data["format"].get("duration") or v.get("duration") or 0)
    return {
        "width": int(v["width"]), "height": int(v["height"]), "fps": round(fps, 3),
        "duration": dur, "vcodec": v.get("codec_name"), "has_audio": a is not None,
        "acodec": a.get("codec_name") if a else None,
        "size": int(data["format"].get("size") or 0),
    }


def run(cmd: list[str], cancel: Optional[CancelToken] = None, cwd: Optional[Path] = None,
        on_progress: Optional[Callable[[float], None]] = None, total: float = 0.0,
        timeout: Optional[float] = None) -> str:
    """Run ffmpeg. Parses `-progress pipe:1` for out_time and reports fraction of `total`."""
    full = list(cmd)
    if on_progress and total > 0 and "-progress" not in full:
        full[1:1] = ["-progress", "pipe:1", "-nostats"]
    if cancel:
        cancel.check()
    p = subprocess.Popen(
        full, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        errors="replace", cwd=str(cwd) if cwd else None, creationflags=NO_WINDOW,
    )
    if cancel:
        cancel._track(p)
    err_chunks: list[str] = []

    def _drain_err() -> None:
        assert p.stderr is not None
        for line in p.stderr:
            err_chunks.append(line)
            if len(err_chunks) > 400:
                del err_chunks[:200]

    t = threading.Thread(target=_drain_err, daemon=True)
    t.start()
    try:
        assert p.stdout is not None
        for line in p.stdout:
            if on_progress and total > 0 and line.startswith("out_time_us="):
                try:
                    us = int(line.split("=", 1)[1])
                    on_progress(min(1.0, max(0.0, us / 1e6 / total)))
                except ValueError:
                    pass
        p.wait(timeout=timeout)
    finally:
        if cancel:
            cancel._untrack(p)
        if p.poll() is None:
            p.kill()
    t.join(timeout=2)
    if cancel and cancel.cancelled:
        raise Cancelled()
    if p.returncode != 0:
        tail = "".join(err_chunks[-25:])
        raise RuntimeError(f"ffmpeg failed ({p.returncode}):\n{tail}")
    return "".join(err_chunks)


def extract_audio(src: Path, dest: Path, cancel: Optional[CancelToken] = None) -> Path:
    """16 kHz mono WAV with silence inserted for gaps in the source timestamps."""
    if dest.exists() and dest.stat().st_size > 1000:
        return dest
    tmp = dest.with_suffix(".part.wav")
    run([ffmpeg_bin(), "-y", "-v", "error", "-i", str(src), "-vn", "-af", TIMELINE_AUDIO_FILTER, "-ac", "1", "-ar", "16000",
         "-c:a", "pcm_s16le", str(tmp)], cancel)
    tmp.replace(dest)
    return dest


_encoders: dict[str, bool] = {}


def has_nvenc() -> bool:
    """True when h264_nvenc actually works on this machine (driver + GPU), not just compiled in."""
    if "nvenc" not in _encoders:
        try:
            subprocess.run(
                [ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2",
                 "-c:v", "h264_nvenc", "-f", "null", "-"],
                capture_output=True, check=True, timeout=30, creationflags=NO_WINDOW,
            )
            _encoders["nvenc"] = True
        except Exception:
            _encoders["nvenc"] = False
    return _encoders["nvenc"]


def video_encoder_args(pref: str = "auto", quality: str = "high") -> list[str]:
    use_nv = pref == "nvenc" or (pref == "auto" and has_nvenc())
    if use_nv:
        cq = {"high": "22", "balanced": "26"}.get(quality, "22")
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", cq,
                "-b:v", "0", "-maxrate", "14M", "-bufsize", "28M", "-profile:v", "high",
                "-g", "120", "-pix_fmt", "yuv420p"]
    crf = {"high": "17", "balanced": "21"}.get(quality, "17")
    return ["-c:v", "libx264", "-preset", "fast", "-crf", crf, "-profile:v", "high",
            "-pix_fmt", "yuv420p", "-g", "120"]


def needs_index(path: Path) -> bool:
    """True when jumping to a time means reading the file from the start: fragmented MP4 (how some Twitch VODs
    arrive) or a raw MPEG-TS stream under an .mp4 name. A normal MP4 has one media block plus an index."""
    with open(path, "rb") as f:
        head = f.read(189)
        if len(head) == 189 and head[0] == 0x47 and head[188] == 0x47:
            return True
        if head[4:8] != b"ftyp":
            return False
        size, pos = path.stat().st_size, 0
        for _ in range(40):                       # walk the top-level boxes until the media data starts
            f.seek(pos)
            box = f.read(16)
            if len(box) < 8:
                break
            length, name = int.from_bytes(box[:4], "big"), box[4:8]
            if length == 1:
                length = int.from_bytes(box[8:16], "big")
            if name == b"moof":
                return True
            if name == b"mdat" or length < 8:
                break
            pos += length
            if pos >= size:
                break
    return False


def make_seekable(path: Path, cancel: Optional[CancelToken] = None,
                  on_progress: Optional[Callable[[float], None]] = None, duration: float = 0.0) -> Path:
    """Rewrite `path` as an indexed MP4 (stream copy: no re-encode, no quality change). Returns the file to use."""
    need = path.stat().st_size
    if shutil.disk_usage(path.parent).free < need * 1.05:
        raise RuntimeError(f"Not enough free disk space to prepare this video: about {need * 1.05 / 1e9:.0f} GB needed")
    tmp = path.with_name(path.stem + ".indexing.mp4")
    try:
        run([ffmpeg_bin(), "-y", "-v", "error", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
             "-f", "mp4", str(tmp)], cancel, on_progress=on_progress, total=duration)
        made = probe(tmp)["duration"]
        if duration and made < duration * 0.98:      # never replace a whole video with a cut-off copy
            raise RuntimeError(f"Preparing the video stopped early ({fmt_ts(made)} of {fmt_ts(duration)})")
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return path
            except OSError:                           # something is still reading the old file
                time.sleep(1 + attempt)
        final = path.with_name(path.stem + "_indexed.mp4")
        os.replace(tmp, final)
        return final
    finally:
        tmp.unlink(missing_ok=True)


def safe_name(text: str, limit: int = 80) -> str:
    """Windows-safe folder/file name."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text)
    text = re.sub(r"[^\w\s.\-()\[\]&'!,+@#]", "", text, flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text).strip(" .")
    return (text[:limit].rstrip(" .") or "untitled")


def fmt_ts(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:d}:{s:02d}"
