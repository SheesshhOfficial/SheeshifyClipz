"""yt-dlp wrapper: probe a link, download VODs, record live streams."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable, Optional

from ..media import CancelToken, Cancelled, ffmpeg_bin


def _base_opts() -> dict:
    opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "noprogress": True,
        "retries": 8,
        "fragment_retries": 8,
        "socket_timeout": 30,
    }
    # YouTube needs a JS runtime + challenge solver to expose all formats.
    if shutil.which("deno"):
        opts["js_runtimes"] = {"deno": {}}
        opts["remote_components"] = ["ejs:github"]
    ff = ffmpeg_bin()
    opts["ffmpeg_location"] = str(Path(ff).parent)
    return opts


def _extractor_label(info: dict) -> str:
    return info.get("extractor_key") or info.get("extractor") or "web"


def probe(url: str) -> dict:
    """Fetch metadata only. Raises a readable ValueError for unsupported / private links."""
    import yt_dlp

    opts = _base_opts() | {"skip_download": True}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        raise ValueError(_clean_error(exc)) from exc
    if info.get("_type") == "playlist" and info.get("entries"):
        info = next(e for e in info["entries"] if e)
    return {
        "id": info.get("id"),
        "title": info.get("title"),
        "uploader": info.get("uploader") or info.get("channel"),
        "duration": info.get("duration") or 0,
        "thumbnail": info.get("thumbnail"),
        "live_status": info.get("live_status"),
        "extractor_key": _extractor_label(info),
        "webpage_url": info.get("webpage_url") or url,
        "width": info.get("width"), "height": info.get("height"), "fps": info.get("fps"),
        "description": (info.get("description") or "")[:1500],
    }


def _clean_error(exc: Exception) -> str:
    msg = str(exc)
    for prefix in ("ERROR: ", "[youtube] ", "[twitch:vod] "):
        msg = msg.replace(prefix, "")
    return msg.strip().splitlines()[-1][:400] if msg.strip() else "Could not read this link"


def download(url: str, dest_dir: Path, max_height: int = 1080,
             on_progress: Optional[Callable[[float, str], None]] = None,
             cancel: Optional[CancelToken] = None,
             live_seconds: Optional[int] = None,
             section: Optional[tuple[float, float]] = None) -> Path:
    """Download best video<=max_height + audio into dest_dir/source.mp4 and return the path.

    live_seconds: when set, the link is a live stream and that many seconds are recorded from now.
    section: (start, end) seconds - download only that part of a VOD.
    """
    import yt_dlp
    from yt_dlp.utils import download_range_func

    dest_dir.mkdir(parents=True, exist_ok=True)
    final = dest_dir / "source.mp4"
    if final.exists() and final.stat().st_size > 1_000_000 and not section:
        return final

    state = {"files_done": 0, "last": ""}

    def hook(d: dict) -> None:
        if cancel:
            cancel.check()  # raises Cancelled inside yt-dlp's loop
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            frac = (d.get("downloaded_bytes") or 0) / total if total else 0.0
            # video then audio => two files; map to a single 0..1 range
            overall = min(0.99, (state["files_done"] + frac) / 2.0)
            speed = d.get("speed")
            eta = d.get("eta")
            msg = "Downloading"
            if speed:
                msg += f" · {speed / 1e6:.1f} MB/s"
            if eta is not None:
                msg += f" · {int(eta) // 60}m {int(eta) % 60:02d}s left"
            if on_progress:
                on_progress(overall, msg)
        elif d.get("status") == "finished":
            state["files_done"] += 1

    h = int(max_height)
    fmt = (f"bestvideo[height<={h}][vcodec^=avc1]+bestaudio[ext=m4a]/"
           f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best")
    opts = _base_opts() | {
        "format": fmt,
        "merge_output_format": "mp4",
        "outtmpl": str(dest_dir / "source.%(ext)s"),
        "progress_hooks": [hook],
        "concurrent_fragment_downloads": 6,
        "overwrites": True,
    }
    if section:
        opts["download_ranges"] = download_range_func(None, [section])
        opts["force_keyframes_at_cuts"] = True
        opts["outtmpl"] = str(dest_dir / "source_section.%(ext)s")
        final = dest_dir / "source_section.mp4"
    if live_seconds:
        opts["format"] = f"best[height<={h}]/bestvideo[height<={h}]+bestaudio/best"
        opts["external_downloader"] = {"default": "ffmpeg"}
        opts["external_downloader_args"] = {"ffmpeg_i": ["-t", str(int(live_seconds))]}
        opts["live_from_start"] = False

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
    except yt_dlp.utils.DownloadError as exc:
        if cancel and cancel.cancelled:
            raise Cancelled() from exc
        raise RuntimeError(_clean_error(exc)) from exc
    except Cancelled:
        raise

    if not final.exists():
        # yt-dlp may leave another extension when merge is skipped (single-file format)
        cands = sorted(dest_dir.glob(final.stem + ".*"), key=lambda p: p.stat().st_size, reverse=True)
        cands = [c for c in cands if c.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov", ".ts"}]
        if not cands:
            raise RuntimeError("Download finished but no video file was produced")
        if cands[0].suffix.lower() != ".mp4":
            _remux(cands[0], final)
        else:
            cands[0].replace(final)
    if on_progress:
        on_progress(1.0, "Download complete")
    return final


def _remux(src: Path, dst: Path) -> None:
    import subprocess
    from ..media import NO_WINDOW
    subprocess.run([ffmpeg_bin(), "-y", "-v", "error", "-i", str(src), "-c", "copy", str(dst)],
                   check=True, creationflags=NO_WINDOW)
    src.unlink(missing_ok=True)
