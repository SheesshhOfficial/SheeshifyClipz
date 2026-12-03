"""Remember every link that was added and the folder its clips live in, so a repeat link is recognised."""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Optional

from . import config, store

_lock = threading.RLock()


def _file() -> Path:
    return config.DATA / "links.json"


def _load() -> dict:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_file())


def _key(video_id: Optional[str], url: str) -> str:
    """Same video through different link spellings gives the same id (youtu.be/X, watch?v=X, shorts/X)."""
    return str(video_id) if video_id else url.strip().rstrip("/").lower()


def record(url: str, video_id: Optional[str], title: str, project_id: str = "", folder: str = "") -> None:
    with _lock:
        data = _load()
        k = _key(video_id, url)
        entry = data.get(k, {"added_at": time.time(), "urls": []})
        if url and url not in entry["urls"]:
            entry["urls"].append(url)
        entry.update(video_id=video_id, title=title or entry.get("title", ""))
        if project_id:
            entry["project_id"] = project_id
        if folder:
            entry["folder"] = folder
        data[k] = entry
        _save(data)


def lookup(url: str, video_id: Optional[str]) -> dict:
    """{projects:[...live projects for this video], remembered: entry-or-None for a video whose project was removed}"""
    k = _key(video_id, url)
    projects = []
    for p in store.list_projects():
        if _key(p.get("video_id"), p.get("url", "")) == k or url.strip() == p.get("url"):
            folder = p.get("export_folder")
            projects.append({"id": p["id"], "title": p["title"], "status": p["status"], "clips": len(p.get("clips", [])),
                             "created_at": p.get("created_at"), "folder": folder,
                             "folder_name": Path(folder).name if folder else None})
    remembered = None
    with _lock:
        entry = _load().get(k)
    if entry and not projects:
        folder = entry.get("folder")
        remembered = {**entry, "folder_name": Path(folder).name if folder else None,
                      "folder_exists": bool(folder and Path(folder).exists())}
    return {"projects": projects, "remembered": remembered, "key": k}


def backfill() -> None:
    """Learn links from existing projects and export folders (made before links were recorded)."""
    for p in store.list_projects():
        record(p.get("url", ""), p.get("video_id"), p.get("title", ""), p["id"], p.get("export_folder") or "")
    base = Path(config.load_settings()["export_dir"])
    if not base.exists():
        return
    known = _load()
    for folder in base.iterdir():
        shortcut = folder / "source_link.url"
        match = re.search(r"\[([^\[\]]+)\](?: \(\d+\))?$", folder.name)
        if not (shortcut.exists() and match) or match.group(1) in known:
            continue
        url = re.search(r"URL=(\S+)", shortcut.read_text(encoding="utf-8", errors="ignore"))
        record(url.group(1) if url else "", match.group(1), folder.name[: match.start()].strip(), folder=str(folder))
