"""Project persistence: one JSON file per project, atomic writes, in-process lock."""
from __future__ import annotations

import json
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from . import config
from .schemas import Setup

_lock = threading.RLock()


def project_dir(pid: str) -> Path:
    return config.PROJECTS / pid


def cache_dir(video_key: str) -> Path:
    d = config.CACHE / video_key
    d.mkdir(parents=True, exist_ok=True)
    return d


def new_project(url: str, meta: dict, setup: Setup, auto_run: bool) -> dict:
    pid = uuid.uuid4().hex[:12]
    proj = {
        "id": pid,
        "url": url,
        "created_at": time.time(),
        "updated_at": time.time(),
        "title": meta.get("title") or url,
        "uploader": meta.get("uploader"),
        "video_id": meta.get("id"),
        "platform": meta.get("extractor_key") or meta.get("extractor"),
        "duration": meta.get("duration") or 0,
        "thumbnail": meta.get("thumbnail"),
        "live_status": meta.get("live_status"),
        "cache_key": f"{(meta.get('extractor_key') or 'web').lower()}_{meta.get('id') or pid}",
        "status": "queued",
        "stage": "queued",
        "progress": 0.0,
        "message": "Waiting in queue",
        "error": None,
        "auto_run": auto_run,
        "setup_confirmed": auto_run,
        "setup": setup.model_dump(),
        "source": None,        # {path, width, height, fps, duration, vcodec}
        "clips": [],
        "log": [],
        "export_folder": None,
    }
    save(proj)
    return proj


def save(proj: dict) -> None:
    with _lock:
        proj["updated_at"] = time.time()
        d = project_dir(proj["id"])
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "project.json.tmp"
        tmp.write_text(json.dumps(proj, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(d / "project.json")


def load(pid: str) -> Optional[dict]:
    f = project_dir(pid) / "project.json"
    with _lock:
        if not f.exists():
            return None
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            return None


def list_projects() -> list[dict]:
    out = []
    with _lock:
        for d in config.PROJECTS.iterdir():
            f = d / "project.json"
            if f.exists():
                try:
                    p = json.loads(f.read_text(encoding="utf-8"))
                except ValueError:
                    continue
                out.append(p)
    out.sort(key=lambda p: p.get("created_at", 0), reverse=True)
    return out


def update(pid: str, mutate: Callable[[dict], Any]) -> dict:
    """Load-modify-save under the lock, so API edits and the worker never clobber each other."""
    with _lock:
        proj = load(pid)
        if proj is None:
            raise KeyError(pid)
        mutate(proj)
        save(proj)
        return proj


def _managed_directory(parent: Path, name: str) -> Path:
    root = parent.resolve()
    directory = root / name
    if directory.parent != root or directory.resolve() != directory:
        raise ValueError("This folder is outside SheeshifyClipz's managed storage.")
    return directory


def delete(pid: str, delete_cache: bool = False) -> bool:
    """Remove a project and optionally its unshared download cache. Return whether the cache is shared."""
    with _lock:
        directory = _managed_directory(config.PROJECTS, pid)
        project = load(pid)
        if project is None:
            raise KeyError(pid)
        shared = False
        if delete_cache and project.get("cache_key"):
            cache = _managed_directory(config.CACHE, project["cache_key"])
            for other in list_projects():
                if other["id"] == pid:
                    continue
                source = (other.get("source") or {}).get("path")
                if cache.parent / (other.get("cache_key") or "") == cache or (source and Path(source).resolve().is_relative_to(cache)):
                    shared = True
                    break
            if not shared and cache.exists():
                shutil.rmtree(cache)
        shutil.rmtree(directory)
        return shared
