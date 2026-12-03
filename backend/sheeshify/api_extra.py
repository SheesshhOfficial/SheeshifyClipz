"""Routes for per-project storage and the personalized campaigns."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from . import config, storage, store
from .campaigns import run as campaign_run
from .campaigns import preview, songs, sonic, specs, suggest, vision
from .engine import get_engine

router = APIRouter(prefix="/api")


def _project(pid: str) -> dict:
    p = store.load(pid)
    if not p:
        raise HTTPException(404, "Project not found")
    return p


def _idle(pid: str) -> None:
    if get_engine().is_busy(pid):
        raise HTTPException(409, "This project is busy. Wait for the running job to finish first")


def _reveal(path: Path) -> None:
    """Show a file (or folder) in Explorer."""
    target = path if path.exists() else path.parent
    if not target.exists():
        raise HTTPException(404, "That location does not exist yet")
    if sys.platform == "win32":
        if target.is_file():
            subprocess.Popen(["explorer", "/select,", str(target)])
        else:
            os.startfile(str(target))  # noqa: S606
    else:
        subprocess.Popen(["xdg-open", str(target if target.is_dir() else target.parent)])


# ------------------------------------------------------------------ storage

@router.get("/projects/{pid}/storage")
def get_storage(pid: str) -> dict:
    p = _project(pid)
    return {**storage.report(p), "busy": get_engine().is_busy(pid)}


@router.delete("/projects/{pid}/storage/{key}")
def delete_storage(pid: str, key: str) -> dict:
    p = _project(pid)
    _idle(pid)
    try:
        return {"freed": storage.delete(p, key)}
    except KeyError:
        raise HTTPException(404, "Nothing like that is stored for this project")
    except PermissionError as exc:
        raise HTTPException(400, str(exc))
    except OSError as exc:
        raise HTTPException(409, f"Couldn't delete: a file is still in use ({exc.strerror})")


@router.post("/projects/{pid}/redownload")
def redownload(pid: str) -> dict:
    p = _project(pid)
    _idle(pid)
    if p.get("source") and Path(p["source"]["path"]).exists():
        raise HTTPException(409, "The source video is already on disk")
    status = p["status"] if p["status"] in ("done", "awaiting_setup", "downloaded") else None
    get_engine().submit(pid, "fetch", restore=status)
    return {"ok": True}


@router.post("/projects/{pid}/reveal")
def reveal(pid: str, key: str) -> dict:
    p = _project(pid)
    try:
        _reveal(storage.path_of(p, key))
    except KeyError:
        raise HTTPException(404, "Nothing like that is stored for this project")
    return {"ok": True}


# ------------------------------------------------------------------ campaigns

@router.get("/campaigns")
def campaigns() -> dict:
    def tracks(spec: dict) -> list[dict]:
        out = []
        for t in spec["tracks"]:
            f = songs.path(t)
            out.append({**t, "seconds": songs.duration(f) if f.exists() else None})
        return out

    return {"campaigns": [{"id": cid, **{k: v for k, v in spec.items() if k not in ("forbidden", "caption")},
                           "tracks": tracks(spec), **({"movies_dir": str(sonic.movies_dir())} if spec.get("source") == "movies" else {})}
                          for cid, spec in specs.CAMPAIGNS.items()],
            "vision": [f"{c['name']} · {c['model']}" for c in vision.configs()]}


@router.post("/sonic/import")
def import_sonic_movies() -> dict:
    """One project per movie file in the Sonic folder (the files stay where they are)."""
    try:
        projects = sonic.import_library()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"Couldn't read the movie folder: {str(exc)[:200]}")
    return {"folder": str(sonic.movies_dir()), "projects": [p["id"] for p in projects]}


def _spec(cid: str) -> dict:
    if cid not in specs.CAMPAIGNS:
        raise HTTPException(404, "Unknown campaign")
    return specs.CAMPAIGNS[cid]


class RunBody(BaseModel):
    project_ids: list[str] = Field(min_length=1, max_length=20)
    formats: list[str] = []
    count: int = Field(3, ge=1, le=15)
    length: float = Field(12, ge=8, le=30)
    audio: str = ""
    suggest: bool = True                             # write ten text ideas for every new clip


@router.post("/campaigns/{cid}/run")
def run_campaign(cid: str, body: RunBody) -> dict:
    spec = _spec(cid)
    formats = [f for f in body.formats if f in spec["formats"]] or list(spec["formats"])
    started, skipped = [], []
    for pid in body.project_ids:
        p = _project(pid)
        if get_engine().is_busy(pid):
            skipped.append(p["title"])
            continue
        status = p["status"] if p["status"] in ("done", "awaiting_setup", "downloaded") else None
        get_engine().submit(pid, "campaign", campaign=cid, formats=formats, count=body.count, length=body.length,
                            audio=body.audio or spec["audio"], suggest=body.suggest, restore=status)
        started.append(pid)
    if not started:
        raise HTTPException(409, "Those videos are busy right now. Try again when they finish")
    return {"started": started, "skipped": skipped}


def _clip(p: dict, cid: str, clip_id: str, include_history: bool = True) -> dict:
    record = (p.get("campaigns") or {}).get(cid) or {}
    pools = [record.get("clips", [])] + ([b["clips"] for b in record.get("history", [])] if include_history else [])
    for pool in pools:
        for c in pool:
            if c["id"] == clip_id:
                return c
    raise HTTPException(404, "Clip not found")


def _send(path: Optional[str], kind: str) -> FileResponse:
    if not path or not Path(path).exists():
        raise HTTPException(404, "File not found")
    return FileResponse(path, media_type=kind)


@router.get("/projects/{pid}/campaigns/{cid}/clips/{clip_id}/media")
def clip_media(pid: str, cid: str, clip_id: str) -> FileResponse:
    return _send(_clip(_project(pid), cid, clip_id).get("file"), "video/mp4")


@router.get("/projects/{pid}/campaigns/{cid}/clips/{clip_id}/thumb")
def clip_thumb(pid: str, cid: str, clip_id: str) -> FileResponse:
    return _send(_clip(_project(pid), cid, clip_id).get("thumb"), "image/jpeg")


class EditBody(BaseModel):
    text: Optional[str] = Field(None, min_length=1, max_length=80)
    track: Optional[str] = None                      # track name
    song_start: Optional[float] = Field(None, ge=0, le=900)


@router.patch("/projects/{pid}/campaigns/{cid}/clips/{clip_id}")
def edit_clip(pid: str, cid: str, clip_id: str, body: EditBody) -> dict:
    spec = _spec(cid)
    p = _project(pid)
    _idle(pid)
    _clip(p, cid, clip_id, include_history=False)
    if body.text is not None:
        problem = specs.text_problem(cid, body.text)
        if problem:
            raise HTTPException(400, f"That text would break the brief: it {problem}")
    track = next((t for t in spec["tracks"] if t["name"] == body.track), None)
    if body.track is not None and not track:
        raise HTTPException(400, "That track is not part of this campaign")

    def mut(x: dict) -> None:
        for c in x["campaigns"][cid]["clips"]:
            if c["id"] == clip_id:
                if body.text is not None:
                    c["text"] = body.text.strip()
                if track:
                    if track["name"] != c["track"]["name"]:
                        c["song_start"] = None          # find the strong part of the new song
                    c["track"] = track
                if body.song_start is not None:
                    c["song_start"] = body.song_start
                c["caption"] = campaign_run.caption_for(cid, c)
    store.update(pid, mut)
    status = p["status"] if p["status"] in ("done", "awaiting_setup", "downloaded") else None
    get_engine().submit(pid, "campaign", campaign=cid, clip_id=clip_id, restore=status)
    return {"ok": True}


@router.delete("/projects/{pid}/campaigns/{cid}/clips/{clip_id}")
def delete_clip(pid: str, cid: str, clip_id: str) -> dict:
    p = _project(pid)
    _idle(pid)
    clip = _clip(p, cid, clip_id, include_history=False)
    for key in ("file", "silent", "thumb"):
        if clip.get(key):
            Path(clip[key]).unlink(missing_ok=True)

    def mut(x: dict) -> None:
        x["campaigns"][cid]["clips"] = [c for c in x["campaigns"][cid]["clips"] if c["id"] != clip_id]
    x = store.update(pid, mut)
    record = x["campaigns"][cid]
    campaign_run.write_kit(Path(record["folder"]), x, cid, record["clips"])
    preview.remove(p, clip_id)
    return {"ok": True}


# ------------------------------------------------------------------ live editor

def _editable(pid: str, cid: str, clip_id: str) -> tuple[dict, dict]:
    _spec(cid)
    p = _project(pid)
    clip = _clip(p, cid, clip_id, include_history=False)
    if not p.get("source") or not Path(p["source"]["path"]).exists():
        raise HTTPException(409, "The source video was deleted. Download it again in the project's Storage tab")
    return p, clip


@router.post("/projects/{pid}/campaigns/{cid}/clips/{clip_id}/preview")
def prepare_preview(pid: str, cid: str, clip_id: str) -> dict:
    """Render the clean clip if needed and say where each song could start."""
    p, clip = _editable(pid, cid, clip_id)
    try:
        video = preview.base(p, cid, clip)
        tracks = []
        for t in specs.CAMPAIGNS[cid]["tracks"]:
            f = songs.ensure(t)
            tracks.append({"name": t["name"], "seconds": songs.duration(f), "default_start": songs.default_start(t),
                           "auto_start": songs.best_start(f, clip["end"] - clip["start"])})
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(500, str(exc)[:300])
    return {"version": video.stem, "tracks": tracks}


@router.get("/projects/{pid}/campaigns/{cid}/clips/{clip_id}/preview/video")
def preview_video(pid: str, cid: str, clip_id: str) -> FileResponse:
    p, clip = _editable(pid, cid, clip_id)
    return _send(str(preview.base_path(p, cid, clip)), "video/mp4")


@router.get("/projects/{pid}/campaigns/{cid}/clips/{clip_id}/preview/text")
def preview_text(pid: str, cid: str, clip_id: str, text: str = "") -> Response:
    p, clip = _editable(pid, cid, clip_id)
    try:
        png = preview.text_image(p, cid, clip, text[:80])
    except RuntimeError as exc:
        raise HTTPException(500, str(exc)[:300])
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


class SuggestBody(BaseModel):
    hint: str = Field("", max_length=200)


@router.post("/projects/{pid}/campaigns/{cid}/clips/{clip_id}/suggest")
def suggest_text(pid: str, cid: str, clip_id: str, body: SuggestBody) -> dict:
    p, clip = _editable(pid, cid, clip_id)
    if not vision.configs():
        raise HTTPException(409, "Add an NVIDIA, Groq or OpenRouter key in Settings first")
    try:
        lines = suggest.suggest(p, cid, clip, body.hint, [s["text"] for s in clip.get("suggestions", [])])
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"The AI couldn't write suggestions: {str(exc)[:200]}")

    def mut(x: dict) -> None:
        for c in x["campaigns"][cid]["clips"]:
            if c["id"] == clip_id:
                c["suggestions"] = lines
    store.update(pid, mut)
    return {"suggestions": lines}


def _track(cid: str, name: str) -> dict:
    track = next((t for t in _spec(cid)["tracks"] if t["name"] == name), None)
    if not track:
        raise HTTPException(404, "That track is not part of this campaign")
    return track


@router.get("/campaigns/{cid}/song")
def song_file(cid: str, track: str) -> FileResponse:
    return _send(str(songs.path(_track(cid, track))), "audio/mp4")


class DefaultStart(BaseModel):
    track: str
    start: Optional[float] = Field(None, ge=0, le=900)     # None clears it


@router.put("/campaigns/{cid}/song-default")
def song_default(cid: str, body: DefaultStart) -> dict:
    songs.set_default_start(_track(cid, body.track), body.start)
    return {"ok": True}


@router.post("/campaigns/{cid}/open-folder")
def open_campaign_folder(cid: str, pid: Optional[str] = None) -> dict:
    spec = _spec(cid)
    folder = Path(config.load_settings()["export_dir"]) / "Personalized" / spec["name"]
    if pid:
        record = (_project(pid).get("campaigns") or {}).get(cid) or {}
        folder = Path(record.get("folder") or folder)
    folder.mkdir(parents=True, exist_ok=True)
    _reveal(folder)
    return {"path": str(folder)}


# ------------------------------------------------------------------ hand-picked clips

class ManualBody(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(gt=0)


@router.post("/projects/{pid}/manual-clips")
def make_manual_clip(pid: str, body: ManualBody) -> dict:
    """A clip cut by hand from the source: it is added at once, then gets its words, AI details and render in the
    background (one after another), using the project's Setup."""
    import time
    import uuid
    p = _project(pid)
    start, end = round(body.start, 2), round(body.end, 2)
    if end - start < 3:
        raise HTTPException(400, "A clip needs at least 3 seconds")
    if end - start > 300:
        raise HTTPException(400, "A clip can be at most 5 minutes long")
    if p.get("duration") and end > p["duration"] + 0.5:
        raise HTTPException(400, "The end is past the end of the video")
    valid = ("done", "awaiting_setup", "downloaded")
    busy = get_engine().is_busy(pid)
    restore = (p.get("manual_restore") if busy else None) or (p["status"] if p["status"] in valid else None)
    clip_id = uuid.uuid4().hex[:10]

    def mut(x: dict) -> None:
        mine = [c.get("rank", 0) for c in x["clips"] if c.get("manual")]
        x["clips"].append({
            "id": clip_id, "rank": (max(mine) + 1) if mine else 1, "start": start, "end": end, "peak": start, "score": 0,
            "llm_score": None, "heur_score": 0, "scores": {}, "title": "Writing the title…", "hook": "", "description": "",
            "hashtags": [], "reason": "Cut by hand.", "signals": {"audio": 0, "motion": 0, "hype": 0, "speech": 0},
            "status": "pending", "file": None, "thumb": None, "error": None, "keep": True, "layout": None, "caption": None,
            "words": None, "manual": True, "generating": True, "created_at": time.time(),
        })
        if restore:
            x["manual_restore"] = restore
    store.update(pid, mut)
    get_engine().submit(pid, "manual", clip_id=clip_id, restore=restore)
    return {"id": clip_id}
