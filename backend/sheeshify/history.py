"""Clip history: before clips are replaced (new picks or a re-render) the old files move to
<export>/clipshistory/<date_time>/."""
from __future__ import annotations

import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

FOLDER = "clipshistory"
# what describes a rendered video; remembered at render time so later edits don't relabel the old file
SNAPSHOT_KEYS = ("title", "hook", "description", "hashtags", "start", "end", "score", "rank")


def snapshot(clip: dict) -> dict:
    return {k: clip[k] for k in SNAPSHOT_KEYS if k in clip}


def place(src: Path, dst: Path) -> Path:
    """Move a freshly rendered file to its final name. Never overwrites: if the old file is still there
    (it could not be moved to history, e.g. locked by a player), the new one becomes "name (2)"."""
    target, n = dst, 1
    while target.exists():
        n += 1
        target = dst.with_name(f"{dst.stem} ({n}){dst.suffix}")
    os.replace(src, target)
    return target


def _move(src: Path, dst: Path) -> bool:
    """Move a file. On Windows a clip that is being played can be locked: retry, then copy instead.
    Returns True when `dst` holds the file."""
    for attempt in range(4):
        try:
            os.replace(src, dst)
            return True
        except OSError:
            time.sleep(0.4 * (attempt + 1))
    try:
        shutil.copy2(src, dst)
    except OSError:
        return False
    try:
        src.unlink()
    except OSError:
        pass             # still locked: a spare copy stays in clips/, the history copy is complete
    return True


def archive(root: Path, clips: list[dict], log: Callable[[str], None] = lambda m: None,
            into: Optional[dict] = None, reason: str = "new clips") -> Optional[dict]:
    """Move the rendered files of `clips` into a batch folder (a new one, or the one of `into`).
    Returns the new/updated history entry, or None when there was nothing rendered to keep."""
    rendered = [c for c in clips if c.get("file") and Path(c["file"]).exists()]
    if not rendered:
        return None
    if into:
        folder = Path(into["folder"])
        folder.mkdir(parents=True, exist_ok=True)
    else:
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
        folder, n = root / FOLDER / stamp, 1
        while folder.exists():
            n += 1
            folder = root / FOLDER / f"{stamp}_{n}"
        folder.mkdir(parents=True)
        # the titles / descriptions / tags that belonged to these clips
        for extra in ("PUBLISH_KIT.md", "publish_kit.json"):
            if (root / extra).exists():
                shutil.copy2(root / extra, folder / extra)

    kept = []
    for c in rendered:
        video = Path(c["file"])
        new_video = folder / video.name
        if not _move(video, new_video):
            log(f"Could not move {video.name} to history; left it in clips/")
            new_video = video
        new_thumb = None
        if c.get("thumb") and Path(c["thumb"]).exists():
            thumb = Path(c["thumb"])
            new_thumb = folder / thumb.name
            if not _move(thumb, new_thumb):
                new_thumb = thumb
        extra = {}
        if c.get("silent") and Path(c["silent"]).exists():          # campaign clips: the copy without the song
            silent = Path(c["silent"])
            extra["silent"] = str(folder / silent.name if _move(silent, folder / silent.name) else silent)
        subtitle = root / "subtitles" / (video.stem + ".srt")
        if subtitle.exists():
            _move(subtitle, folder / subtitle.name)
        kept.append({**c, **c.get("rendered_as", {}), "status": "done", "error": None,
                     "file": str(new_video), "thumb": str(new_thumb) if new_thumb else None, **extra})

    if into:
        return {**into, "clips": into["clips"] + kept}
    return {"id": uuid.uuid4().hex[:10], "created_at": time.time(), "folder": str(folder), "reason": reason, "clips": kept}
