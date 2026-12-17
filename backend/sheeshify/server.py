"""FastAPI app: REST API for the desktop UI (also serves the built UI)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Optional

import httpx
from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, api_extra, config, history, links, llm, media, publish, store, youtube_api, youtube_upload
from .engine import get_engine
from .pipeline import captions, facecam, highlights, layout, overlays, render, transcribe
from .schemas import CaptionCfg, ClipPatch, CustomCfg, LayoutCfg, Overlay, Setup

# Windows maps .js/.css via the registry, which is often wrong (text/plain breaks module scripts).
import mimetypes
for _ext, _type in ((".js", "text/javascript"), (".mjs", "text/javascript"), (".css", "text/css"),
                    (".json", "application/json"), (".svg", "image/svg+xml"), (".woff2", "font/woff2"),
                    (".ttf", "font/ttf"), (".otf", "font/otf"), (".map", "application/json")):
    mimetypes.add_type(_type, _ext)

app = FastAPI(title="SheeshifyClipz", version=__version__)
app.include_router(api_extra.router)
app.include_router(youtube_api.router)
UI_DIST = config.ROOT / "ui" / "dist"


@app.on_event("startup")
def _startup() -> None:
    try:
        links.backfill()
    except Exception:  # noqa: BLE001 - remembering old links is a nicety, never a reason not to start
        pass
    get_engine().resume_pending()
    youtube_upload.start_worker()


_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _hostname(value: str) -> str:
    """Hostname from a Host header ('127.0.0.1:7420', '[::1]:7420') or an Origin URL."""
    from urllib.parse import urlsplit
    value = value.strip()
    parts = urlsplit(value if "://" in value else "//" + value)
    return (parts.hostname or "").lower()


@app.middleware("http")
async def local_only(request: Request, call_next):
    """This API has no login. Only the local app may talk to it: reject a foreign Host (DNS rebinding)
    and a foreign Origin (a website open in your browser calling http://127.0.0.1)."""
    host = request.headers.get("host")
    if host and _hostname(host) not in _LOCAL_HOSTS:
        return JSONResponse({"detail": "Forbidden host"}, status_code=403)
    origin = request.headers.get("origin")
    if request.method == "POST" and request.url.path.startswith("/api/youtube/") and origin:
        from urllib.parse import urlsplit
        if urlsplit(origin).netloc != host:
            return JSONResponse({"detail": "Forbidden origin"}, status_code=403)
    if origin and origin != "null" and _hostname(origin) not in _LOCAL_HOSTS:
        return JSONResponse({"detail": "Forbidden origin"}, status_code=403)
    return await call_next(request)


# ------------------------------------------------------------------ meta

@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "version": __version__}


@app.get("/api/system")
def system() -> dict:
    info: dict[str, Any] = {"version": __version__, "python": sys.version.split()[0]}
    try:
        info["ffmpeg"] = media.ffmpeg_bin()
        info["nvenc"] = media.has_nvenc()
    except FileNotFoundError as exc:
        info["ffmpeg"], info["nvenc"], info["ffmpeg_error"] = None, False, str(exc)
    info |= {"gpu": transcribe.device_info()}
    s = config.load_settings()
    export = Path(s["export_dir"])
    probe_path = export if export.exists() else export.parent
    try:
        info["disk_free_gb"] = round(shutil.disk_usage(probe_path if probe_path.exists() else config.ROOT).free / 1e9, 1)
    except OSError:
        info["disk_free_gb"] = None
    info["whisper_model"] = s["whisper_model"]
    return info


@app.get("/api/meta")
def meta() -> dict:
    reg = captions.font_registry()
    return {
        "caption_styles": {k: {"label": v["label"], **{x: v.get(x) for x in
                          ("font", "size", "color", "highlight", "stroke", "uppercase", "words", "pos_y", "pop", "box", "box_color", "outline_color")}}
                           for k, v in captions.STYLES.items()},
        "fonts": [{"key": k, "family": v["family"], "file": v["file"]} for k, v in reg.items()],
        "providers": {k: {"label": v["label"], "model": v["model"], "base_url": v["base_url"]} for k, v in config.PROVIDERS.items()},
        "setup_defaults": Setup().model_dump(),
        "whisper_models": ["large-v3-turbo", "large-v3", "distil-large-v3", "medium", "small", "base"],
    }


@app.get("/api/settings")
def get_settings() -> dict:
    return config.public_settings()


@app.put("/api/settings")
def put_settings(patch: dict = Body(...)) -> dict:
    # never let the UI overwrite a key with its own masked placeholder
    for name, cfg in (patch.get("providers") or {}).items():
        if isinstance(cfg, dict) and "api_key" in cfg and "•" in str(cfg["api_key"]):
            cfg.pop("api_key")
        if isinstance(cfg, dict):
            for k in ("has_key", "key_source"):
                cfg.pop(k, None)
    if "export_dir" in patch:
        Path(patch["export_dir"]).mkdir(parents=True, exist_ok=True)
    config.save_settings(patch)
    return config.public_settings()


class ProviderTest(BaseModel):
    provider: str
    model: Optional[str] = None


@app.post("/api/settings/test-provider")
def test_provider(body: ProviderTest) -> dict:
    cfg = llm.resolve(body.provider, body.model)
    if not cfg:
        raise HTTPException(400, "Add an API key for this provider first")
    try:
        t0 = time.time()
        reply = llm.test(cfg)
        return {"ok": True, "reply": reply, "ms": int((time.time() - t0) * 1000), "model": cfg["model"]}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)[:300])


@app.get("/api/settings/models")
def provider_models(provider: str) -> dict:
    if provider not in config.PROVIDERS:
        raise HTTPException(404, "Unknown provider")
    cfg = llm.resolve(provider)
    if not cfg:
        raise HTTPException(400, "Add an API key for this provider first")
    try:
        return {"models": llm.list_models(cfg)}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)[:300])


# ------------------------------------------------------------------ projects

class ProbeBody(BaseModel):
    url: str


@app.post("/api/probe")
def probe(body: ProbeBody) -> dict:
    from .pipeline import download
    try:
        meta_ = download.probe(body.url.strip())
        return {**meta_, "existing": links.lookup(body.url.strip(), meta_.get("id"))}
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"Could not read this link: {str(exc)[:200]}")


class CreateBody(BaseModel):
    url: str
    setup: dict = {}
    auto_run: bool = False
    live_minutes: int = 10
    download_only: bool = False      # just fetch the video (used by the Personalized section)
    allow_duplicate: bool = False


def _light(p: dict) -> dict:
    q = {k: v for k, v in p.items() if k not in ("log",)}
    q["log"] = p.get("log", [])[-6:]
    q["queue"] = get_engine().queue_info(p["id"]) if p.get("status") == "queued" else None
    return q


@app.post("/api/projects")
def create_project(body: CreateBody) -> dict:
    from .pipeline import download
    url = body.url.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise HTTPException(400, "Paste a full link starting with https://")
    try:
        meta_ = download.probe(url)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)[:300])
    existing = links.lookup(url, meta_.get("id"))["projects"]
    if existing and not body.allow_duplicate:
        raise HTTPException(409, f"This link is already in your project \"{existing[0]['title']}\"")
    defaults = config.load_settings().get("setup_defaults") or {}
    merged = config._deep_merge(Setup().model_dump(), config._deep_merge(defaults, body.setup))
    setup = Setup.model_validate(merged)
    setup.review_setup = not body.auto_run
    proj = store.new_project(url, meta_, setup, body.auto_run)
    proj["live_minutes"] = body.live_minutes
    store.save(proj)
    links.record(url, proj.get("video_id"), proj["title"], proj["id"])
    get_engine().submit(proj["id"], "fetch" if body.download_only else "run")
    return _light(store.load(proj["id"]) or proj)


@app.get("/api/projects")
def list_projects() -> list[dict]:
    return [_light(p) for p in store.list_projects()]


def _get(pid: str) -> dict:
    p = store.load(pid)
    if not p:
        raise HTTPException(404, "Project not found")
    return p


@app.get("/api/projects/{pid}")
def get_project(pid: str) -> dict:
    p = _get(pid)
    p["busy"] = get_engine().is_busy(pid)
    p["queue"] = get_engine().queue_info(pid) if p["status"] == "queued" else None
    return publish.decorate(p)


@app.delete("/api/projects/{pid}")
def delete_project(pid: str, delete_exports: bool = False, delete_cache: bool = False) -> dict:
    p = _get(pid)
    try:
        cache_shared = get_engine().delete_project(pid, delete_cache=delete_cache)
    except KeyError as exc:
        raise HTTPException(404, "Project not found") from exc
    except (TimeoutError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(409, "The project or its download could not be deleted. Close any open files and try again.") from exc
    if delete_exports and p.get("export_folder"):
        shutil.rmtree(p["export_folder"], ignore_errors=True)
    return {"ok": True, "cache_shared": cache_shared}


@app.delete("/api/projects/{pid}/cache")
def free_cache(pid: str) -> dict:
    """Delete the big downloaded video + extracted audio. Transcript, frames and clips stay;
    the source is downloaded again automatically if you re-render."""
    p = _get(pid)
    if get_engine().is_busy(pid):
        raise HTTPException(409, "Wait for the running job to finish first")
    d = config.CACHE / p["cache_key"]
    freed = 0
    for name in ("source.mp4", "audio.wav"):
        f = d / name
        if f.exists():
            freed += f.stat().st_size
            f.unlink()
    return {"freed_mb": round(freed / 1e6)}


@app.post("/api/projects/{pid}/cancel")
def cancel_project(pid: str) -> dict:
    _get(pid)
    get_engine().cancel(pid)
    return {"ok": True}


@app.post("/api/projects/{pid}/retry")
def retry_project(pid: str) -> dict:
    p = _get(pid)
    get_engine().submit(pid, "run" if not p["clips"] else "render")
    return {"ok": True}


@app.put("/api/projects/{pid}/setup")
def put_setup(pid: str, body: dict = Body(...)) -> dict:
    _get(pid)
    try:
        merged = config._deep_merge(store.load(pid)["setup"], body)
        # a layout region sent as null means "remove it"
        for k in ("facecam", "gameplay"):
            if k in (body.get("layout") or {}) and body["layout"][k] is None:
                merged["layout"][k] = None
        setup = Setup.model_validate(merged)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, str(exc)[:400])
    before = Setup.model_validate(store.load(pid)["setup"]).custom
    p = store.update(pid, lambda x: x.update(setup=setup.model_dump()))
    if setup.custom != before:
        _custom_changed(p, before, setup.custom)
    return p["setup"]


def _custom_changed(proj: dict, before: CustomCfg, after: CustomCfg) -> None:
    """Remember the endings for new videos (when asked to) and refresh this video's publish kit."""
    remembered = (config.load_settings().get("setup_defaults") or {}).get("custom")
    if after.for_new_videos:
        config.save_settings({"setup_defaults": {"custom": after.model_dump()}})
    elif remembered and remembered == before.model_dump():
        # switched off for the text that was being carried over: stop carrying it (leave other videos' text alone)
        config.save_settings({"setup_defaults": {"custom": CustomCfg().model_dump()}})
    folder = proj.get("export_folder")
    if folder and Path(folder).exists() and not get_engine().is_busy(proj["id"]):
        publish.write_kit(Path(folder), proj)      # no re-render needed: only the text changes


@app.post("/api/projects/{pid}/confirm")
def confirm_setup(pid: str, restyle: bool = False) -> dict:
    p = _get(pid)
    if get_engine().is_busy(pid):
        store.update(pid, lambda x: x.update(setup_confirmed=True))
        return {"ok": True, "queued": False}
    store.update(pid, lambda x: x.update(setup_confirmed=True))
    action = "run" if not p["clips"] else ("render" if restyle else "run")
    get_engine().submit(pid, action, force=restyle)
    return {"ok": True, "queued": True}


@app.post("/api/projects/{pid}/rerank")
def rerank(pid: str) -> dict:
    _get(pid)
    store.update(pid, lambda x: x.update(setup_confirmed=True))
    get_engine().submit(pid, "rerank")
    return {"ok": True}


class RenderBody(BaseModel):
    clip_ids: Optional[list[str]] = None
    force: bool = False


@app.post("/api/projects/{pid}/render")
def render_clips(pid: str, body: RenderBody) -> dict:
    p = _get(pid)
    if not p.get("source"):
        raise HTTPException(409, "Source video is not ready yet")

    def mut(x: dict) -> None:
        for c in x["clips"]:
            if body.force or (body.clip_ids and c["id"] in body.clip_ids):
                c["status"] = "pending"
    store.update(pid, mut)
    get_engine().submit(pid, "render", clip_ids=body.clip_ids, force=body.force)
    return {"ok": True}


# ------------------------------------------------------------------ media

def _file(path: Optional[str], media_type: Optional[str] = None) -> FileResponse:
    if not path or not Path(path).exists():
        raise HTTPException(404, "File not found")
    return FileResponse(path, media_type=media_type)


@app.get("/api/projects/{pid}/frames")
def frames(pid: str) -> dict:
    p = _get(pid)
    d = config.CACHE / p["cache_key"] / "frames"
    n = len(list(d.glob("frame_*.jpg"))) if d.exists() else 0
    return {"count": n, "urls": [f"/api/projects/{pid}/frame/{i}.jpg" for i in range(n)]}


@app.get("/api/projects/{pid}/frame/{name}")
def frame_img(pid: str, name: str) -> FileResponse:
    p = _get(pid)
    stem = name.rsplit(".", 1)[0]
    if not stem.isdigit():
        raise HTTPException(404, "Frame not found")
    return _file(str(config.CACHE / p["cache_key"] / "frames" / f"frame_{int(stem)}.jpg"), "image/jpeg")


@app.get("/api/projects/{pid}/source")
def source_video(pid: str) -> FileResponse:
    p = _get(pid)
    return _file((p.get("source") or {}).get("path"), "video/mp4")


@app.get("/api/projects/{pid}/clips/{cid}/media")
def clip_media(pid: str, cid: str) -> FileResponse:
    c = _clip(_get(pid), cid)
    return _file(c.get("file"), "video/mp4")


@app.get("/api/projects/{pid}/clips/{cid}/thumb")
def clip_thumb(pid: str, cid: str) -> FileResponse:
    c = _clip(_get(pid), cid)
    return _file(c.get("thumb"), "image/jpeg")


def _history_clip(p: dict, batch_id: str, cid: str) -> dict:
    for batch in p.get("history", []):
        if batch["id"] == batch_id:
            for c in batch["clips"]:
                if c["id"] == cid:
                    return c
    raise HTTPException(404, "Clip not found in history")


@app.get("/api/projects/{pid}/history/{batch_id}/{cid}/media")
def history_media(pid: str, batch_id: str, cid: str) -> FileResponse:
    return _file(_history_clip(_get(pid), batch_id, cid).get("file"), "video/mp4")


@app.get("/api/projects/{pid}/history/{batch_id}/{cid}/thumb")
def history_thumb(pid: str, batch_id: str, cid: str) -> FileResponse:
    return _file(_history_clip(_get(pid), batch_id, cid).get("thumb"), "image/jpeg")


@app.get("/api/fonts/{name}")
def font_file(name: str) -> FileResponse:
    f = config.FONTS / Path(name).name
    return _file(str(f) if f.exists() else None)


def _clip(p: dict, cid: str) -> dict:
    for c in p["clips"]:
        if c["id"] == cid:
            return c
    raise HTTPException(404, "Clip not found")


# ------------------------------------------------------------------ overlays

@app.post("/api/overlays")
def upload_overlay(file: UploadFile = File(...)) -> dict:
    data = file.file.read(overlays.MAX_BYTES + 1)
    try:
        return overlays.save(data, file.filename or "overlay.png")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/overlays")
def list_overlays() -> list[dict]:
    return overlays.list_all()


@app.get("/api/overlays/{name}")
def overlay_file(name: str) -> FileResponse:
    p = overlays.path(name)
    return _file(str(p) if p else None, "image/png")


# ------------------------------------------------------------------ layout / preview

class PlanBody(BaseModel):
    layout: dict


@app.post("/api/projects/{pid}/plan")
def make_plan(pid: str, body: PlanBody) -> dict:
    p = _get(pid)
    src = p.get("source")
    if not src:
        raise HTTPException(409, "Source video is not ready yet")
    lay = LayoutCfg.model_validate(body.layout)
    return layout.build_plan(lay, src["width"], src["height"])


@app.post("/api/projects/{pid}/detect-facecam")
def detect_facecam(pid: str) -> dict:
    p = _get(pid)
    src = p.get("source")
    if not src:
        raise HTTPException(409, "Source video is not ready yet")
    det = facecam.detect(Path(src["path"]), src["duration"])
    store.update(pid, lambda x: x.update(facecam_detection=det))
    return det


class PreviewBody(BaseModel):
    layout: dict
    caption: dict = {}
    t: float = 60.0
    sample_text: Optional[str] = "THIS IS HOW YOUR CAPTIONS LOOK"
    hook_text: Optional[str] = None
    clip_id: Optional[str] = None
    overlays: Optional[list[Overlay]] = None    # unsaved overlay positions from the editor


@app.post("/api/projects/{pid}/preview")
def preview(pid: str, body: PreviewBody) -> Response:
    p = _get(pid)
    src = p.get("source")
    if not src:
        raise HTTPException(409, "Source video is not ready yet")
    setup = Setup.model_validate(p["setup"])
    if body.overlays is not None:
        setup.overlays = body.overlays
    lay = LayoutCfg.model_validate(body.layout)
    cap = CaptionCfg.model_validate({**setup.caption.model_dump(), **body.caption})
    out = config.WORK / "previews" / f"{uuid.uuid4().hex[:8]}.jpg"
    try:
        render.preview_frame(Path(src["path"]), src, body.t, lay, cap, setup, out, body.sample_text, body.hook_text)
        data = out.read_bytes()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"Preview failed: {str(exc)[-300:]}")
    finally:
        out.unlink(missing_ok=True)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------ clips

@app.get("/api/projects/{pid}/transcript")
def get_transcript(pid: str) -> dict:
    _get(pid)
    tr = transcribe.load(store.project_dir(pid) / "transcript.json")
    if not tr:
        raise HTTPException(404, "No transcript yet")
    return tr


@app.get("/api/projects/{pid}/clips/{cid}/words")
def clip_words(pid: str, cid: str) -> list[dict]:
    p = _get(pid)
    c = _clip(p, cid)
    tr = transcribe.load(store.project_dir(pid) / "transcript.json") or {"segments": []}
    return render.clip_words(tr, c["start"], c["end"], c.get("words"))


class RewriteWord(BaseModel):
    w: str
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(ge=0, allow_inf_nan=False)


class RewriteClipBody(BaseModel):
    provider: str = Field(default="default", max_length=40)
    model: str = Field(default="", max_length=250)
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(ge=0, allow_inf_nan=False)
    words: list[RewriteWord] | None = None


@app.post("/api/projects/{pid}/clips/{cid}/rewrite-details")
def rewrite_clip_details(pid: str, cid: str, body: RewriteClipBody) -> dict:
    project = _get(pid)
    clip = _clip(project, cid)
    duration = (project.get("source") or {}).get("duration") or project.get("duration")
    if body.end - body.start < 3 or (duration and body.end > duration + 0.5):
        raise HTTPException(422, "Clip must be at least 3 seconds and inside the video")
    override = clip.get("words") if (body.start, body.end) == (clip["start"], clip["end"]) else None
    if body.words is not None:
        override = [word.model_dump() for word in body.words]
    transcript = transcribe.load(store.project_dir(pid) / "transcript.json") or {}
    words = render.clip_words(transcript, body.start, body.end, override)
    spoken = " ".join(w["w"].strip() for w in words if w["end"] > body.start and w["start"] < body.end and w["w"].strip())
    if not spoken:
        raise HTTPException(422, "This clip range has no transcript words to rewrite from.")
    if len(spoken) > 24000:
        raise HTTPException(422, "Trim the clip to a shorter range before rewriting its details.")
    cfg = llm.resolve(body.provider, body.model.strip())
    if not cfg or not cfg["model"]:
        raise HTTPException(422, "Choose a configured AI provider and model, or configure one in Settings.")
    try:
        return highlights.rewrite_details(cfg, spoken, Setup.model_validate(project.get("setup") or {}))
    except llm.LLMError as exc:
        raise HTTPException(502, str(exc)) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "The selected model could not respond. Try again or choose another model.") from exc


@app.patch("/api/projects/{pid}/clips/{cid}")
def patch_clip(pid: str, cid: str, body: ClipPatch) -> dict:
    p = _get(pid)
    _clip(p, cid)
    data = body.model_dump(exclude_unset=True)
    dur = p["source"]["duration"] if p.get("source") else 1e9
    if "start" in data or "end" in data:
        c0 = _clip(p, cid)
        s, e = data.get("start", c0["start"]), data.get("end", c0["end"])
        if s is None or e is None or s < 0 or e > dur + 0.5 or e - s < 3:
            raise HTTPException(422, "Clip must be at least 3 seconds and inside the video")

    def mut(x: dict) -> None:
        for c in x["clips"]:
            if c["id"] != cid:
                continue
            if c.get("file") and not c.get("rendered_as"):
                c["rendered_as"] = history.snapshot(c)      # remember what the current video was before editing
            for k, v in data.items():
                if k in ("layout", "caption") and v is not None:
                    c[k] = v
                elif k in ("layout", "caption", "words") and v is None:
                    c[k] = None
                else:
                    c[k] = v
            if set(data) & {"start", "end", "hook", "layout", "caption", "words", "title"}:
                c["status"] = "pending"
    p = store.update(pid, mut)
    return _clip(p, cid)


@app.delete("/api/projects/{pid}/clips/{cid}")
def delete_clip(pid: str, cid: str) -> dict:
    p = _get(pid)
    c = _clip(p, cid)
    for k in ("file", "thumb"):
        if c.get(k):
            Path(c[k]).unlink(missing_ok=True)
    store.update(pid, lambda x: x.update(clips=[y for y in x["clips"] if y["id"] != cid]))
    return {"ok": True}


# ------------------------------------------------------------------ files

@app.post("/api/projects/{pid}/open-folder")
def open_folder(pid: str, target: str = "exports") -> dict:
    p = _get(pid)
    path = Path(p["export_folder"]) if target in ("exports", "history") and p.get("export_folder") else Path(config.load_settings()["export_dir"])
    if target == "history" and p.get("export_folder"):
        path = path / history.FOLDER
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606
    else:
        subprocess.Popen(["xdg-open", str(path)])
    return {"path": str(path)}


# ------------------------------------------------------------------ static UI

class FreshPage(StaticFiles):
    """index.html names the current build, so it must be checked every time (the assets have unique names)."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        if str(args[0]).endswith(".html"):
            response.headers["Cache-Control"] = "no-cache"
        return response


if UI_DIST.exists():
    app.mount("/", FreshPage(directory=str(UI_DIST), html=True), name="ui")
else:
    @app.get("/")
    def _root() -> JSONResponse:
        return JSONResponse({"app": "SheeshifyClipz API", "ui": "not built (run npm run build in ui/)"})
