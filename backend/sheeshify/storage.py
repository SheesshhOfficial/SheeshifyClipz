"""What a project keeps on disk, how big it is, and what can safely be deleted.

Items are addressed by key (never by a path from the client)."""
from __future__ import annotations

import shutil
from pathlib import Path

from . import config, history, media, store


def _size(paths: list[Path]) -> tuple[int, int]:
    total = count = 0
    for p in paths:
        try:
            if p.is_file():
                total += p.stat().st_size
                count += 1
            elif p.is_dir():
                for f in p.rglob("*"):
                    if f.is_file():
                        total += f.stat().st_size
                        count += 1
        except OSError:
            continue
    return total, count


def _items(p: dict) -> list[dict]:
    """Every group of files belonging to a project: key, label, what deleting it means, its paths."""
    cache = config.CACHE / p["cache_key"]
    export = Path(p["export_folder"]) if p.get("export_folder") else None
    source = Path(p["source"]["path"]) if p.get("source") else cache / "source.mp4"
    files = lambda pattern: sorted(cache.glob(pattern))  # noqa: E731
    items = [
        {"key": "source", "group": "Source video", "label": source.name, "paths": [source], "folder": source.parent,
         "delete": None if p.get("local") else "Clips already made stay. It is downloaded again if you re-render or make new clips."},
        {"key": "audio", "group": "Working files", "label": "Extracted audio (for transcription)",
         "paths": [cache / media.AUDIO_CACHE_NAME, cache / "audio.wav"],
         "folder": cache, "delete": "Rebuilt from the source video when needed."},
        {"key": "transcript", "group": "Working files", "label": "Transcript", "folder": cache,
         "paths": files("transcript_*.json") + [store.project_dir(p["id"]) / "transcript.json"], "delete": None},
        {"key": "signals", "group": "Working files", "label": "Loudness, motion and gameplay analysis", "folder": cache,
         "paths": files("signals_*.json") + files("scenes_*.json") + files("vision_*.json"),
         "delete": "Measured again the next time clips are made (takes a few minutes)."},
        {"key": "previews", "group": "Working files", "label": "Live editor preview clips", "folder": cache,
         "paths": files("preview_*.mp4"), "delete": "Made again when you open a campaign clip."},
        {"key": "frames", "group": "Working files", "label": "Setup preview frames", "paths": [cache / "frames"], "folder": cache / "frames",
         "delete": None},
        {"key": "project", "group": "Working files", "label": "Project record", "paths": [store.project_dir(p["id"]) / "project.json"],
         "folder": store.project_dir(p["id"]), "delete": None},
    ]
    if export:
        items += [
            {"key": "clips", "group": "Exports", "label": "Current clips and thumbnails", "paths": [export / "clips"],
             "folder": export / "clips", "delete": None},
            {"key": "history", "group": "Exports", "label": "Clip history (older versions)", "paths": [export / history.FOLDER],
             "folder": export / history.FOLDER, "delete": "Removes every older version for good. Current clips stay."},
            {"key": "kit", "group": "Exports", "label": "Publish kit, subtitles, transcript copy", "folder": export,
             "paths": [export / n for n in ("PUBLISH_KIT.md", "publish_kit.json", "subtitles", "transcript.json",
                                            "transcript.txt", "setup.json", "source_link.url")], "delete": None},
        ]
    campaigns = p.get("campaigns") or {}
    for cid, c in campaigns.items():
        if c.get("folder"):
            items.append({"key": f"campaign:{cid}", "group": "Exports", "label": f"Personalized clips: {cid}",
                          "paths": [Path(c["folder"])], "folder": Path(c["folder"]), "delete": None})
    used = {c["track"]["file"]: c["track"]["name"] for rec in campaigns.values() for c in rec.get("clips", [])
            if c.get("track", {}).get("file")}
    for file, name in used.items():
        song = config.DATA / "songs" / file
        items.append({"key": f"song:{file.replace('/', '~')}", "group": "Songs used", "label": name, "paths": [song],
                      "folder": song.parent, "delete": None})
    for o in (p.get("setup") or {}).get("overlays", []):
        items.append({"key": f"overlay:{o['file']}", "group": "Overlays used", "label": o.get("name") or o["file"],
                      "paths": [config.DATA / "overlays" / o["file"]], "folder": config.DATA / "overlays", "delete": None})
    return items


def report(p: dict) -> dict:
    out = []
    total = 0
    for it in _items(p):
        size, count = _size(it["paths"])
        total += size
        first = next((x for x in it["paths"] if x.exists()), it["paths"][0] if it["paths"] else it["folder"])
        out.append({"key": it["key"], "group": it["group"], "label": it["label"], "size": size, "files": count,
                    "exists": count > 0, "path": str(first), "folder": str(it["folder"]), "delete_note": it["delete"]})
    shared = [q["title"] for q in store.list_projects() if q["cache_key"] == p["cache_key"] and q["id"] != p["id"]]
    src = p.get("source") or {}
    return {"items": out, "total": total, "shared_with": shared,
            "source": {"url": p.get("url"), "duration": p.get("duration"), "width": src.get("width"), "height": src.get("height"),
                       "fps": src.get("fps"), "codec": src.get("vcodec")},
            "disk_free": shutil.disk_usage(config.ROOT).free}


def path_of(p: dict, key: str) -> Path:
    for it in _items(p):
        if it["key"] == key:
            first = next((x for x in it["paths"] if x.exists()), None)
            return first if first else it["folder"]
    raise KeyError(key)


def delete(p: dict, key: str) -> int:
    """Delete a deletable group. Returns bytes freed. Raises KeyError / PermissionError."""
    for it in _items(p):
        if it["key"] != key:
            continue
        if not it["delete"]:
            raise PermissionError("These files are managed elsewhere and can't be deleted here")
        size, _ = _size(it["paths"])
        for path in it["paths"]:
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        if key == "history":
            store.update(p["id"], lambda x: x.update(history=[]))
        return size
    raise KeyError(key)
