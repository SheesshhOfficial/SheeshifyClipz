"""Persistent, single-worker queue for explicitly approved YouTube uploads."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from . import config, publish, store, youtube_oauth as oauth

UPLOAD_URL = "https://youtube.googleapis.com/upload/youtube/v3/videos"
CHUNK_SIZE = 4 * 1024 * 1024
ACTIVE = {"queued", "uploading"}
_lock = threading.RLock()
_wake = threading.Event()
_worker: threading.Thread | None = None


class NeedsReview(oauth.YouTubeError):
    pass


class TemporaryError(oauth.YouTubeError):
    pass


def _folder() -> Path:
    return config.DATA / "youtube-uploads"


def _queue() -> dict:
    path = _folder() / "queue.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _save(queue: dict) -> None:
    folder = _folder()
    folder.mkdir(parents=True, exist_ok=True)
    temp = folder / "queue.tmp"
    temp.write_text(json.dumps(queue, ensure_ascii=False), encoding="utf-8")
    temp.replace(folder / "queue.json")


def _key(pid: str, cid: str) -> str:
    return hashlib.sha256(f"{pid}:{cid}".encode()).hexdigest()


def _snapshot(key: str) -> Path:
    return _folder() / f"{key}.mp4"


def _discard_snapshot(key: str) -> None:
    try:
        _snapshot(key).unlink(missing_ok=True)
    except OSError:
        # Keep the recorded outcome even if Windows has the file open.
        pass


def _rendered(project: dict, clip: dict) -> tuple[Path, dict]:
    if clip.get("status") != "done" or not clip.get("keep", True) or not clip.get("file"):
        raise NeedsReview("Render and keep this clip before reviewing it for YouTube.")
    path = Path(clip["file"])
    try:
        stat = path.stat()
    except OSError as exc:
        raise NeedsReview("The rendered video is missing. Render it again to review it.") from exc
    if not path.is_file() or not stat.st_size:
        raise NeedsReview("The rendered video is empty or missing. Render it again to review it.")
    custom = (project.get("setup") or {}).get("custom")
    title = publish.final_title(clip.get("title", ""), custom).replace("<", "").replace(">", "")[:100].strip()
    description = publish.final_description(clip.get("description", ""), custom, project.get("uploader"))
    hashtags = " ".join(clip.get("hashtags") or [])
    description = "\n\n".join(part for part in (description, hashtags) if part).replace("<", "").replace(">", "")
    revision = hashlib.sha256(repr((str(path), stat.st_size, stat.st_mtime_ns, stat.st_ino,
                                    clip.get("rendered_at"), title, description)).encode()).hexdigest()
    return path, {"revision": revision, "title": title, "description": description, "size": stat.st_size}


def rendered(pid: str, cid: str) -> tuple[Path, dict]:
    project = store.load(pid)
    clip = next((c for c in project.get("clips", []) if c["id"] == cid), None) if project else None
    if clip is None:
        raise NeedsReview("This clip is no longer in the project.")
    return _rendered(project, clip)


def _public(job: dict) -> dict:
    return {name: job.get(name) for name in ("pid", "cid", "project_title", "title", "description", "status", "sent",
                                            "size", "error", "video_id", "visibility", "upload_at", "publish_at",
                                            "made_for_kids", "channel", "revision")}


def jobs() -> list[dict]:
    with _lock:
        return [_public(job) for job in reversed(list(_queue().values()))]


def reviews(project: dict) -> dict:
    with _lock:
        queue = _queue()
    items = {}
    for clip in project["clips"]:
        try:
            _, manifest = _rendered(project, clip)
        except NeedsReview:
            manifest = None
        job = queue.get(_key(project["id"], clip["id"]))
        if manifest or job:
            items[clip["id"]] = {"render": manifest, "upload": _public(job) if job else None}
    return items


def _future(value: str, action: str = "publication") -> datetime:
    try:
        when = datetime.fromisoformat(value)
    except ValueError as exc:
        raise NeedsReview(f"Enter a valid scheduled {action} time.") from exc
    if when.tzinfo is None or when <= datetime.now(timezone.utc):
        raise NeedsReview(f"Choose a scheduled {action} time in the future.")
    return when.astimezone(timezone.utc)


def approve(pid: str, cid: str, revision: str) -> dict:
    with _lock:
        key = _key(pid, cid)
        queue = _queue()
        existing = queue.get(key)
        if existing and existing["status"] != "review" and (
            existing["status"] not in {"approved", "scheduled"} or existing["revision"] == revision
        ):
            raise NeedsReview("This clip is already approved. Check its status in YouTube Uploads.")
        path, current = rendered(pid, cid)
        if current["revision"] != revision:
            raise NeedsReview("The clip changed. Preview the current version and approve again.")
        destination = _snapshot(key)
        _folder().mkdir(parents=True, exist_ok=True)
        staging = destination.with_suffix(".tmp")
        try:
            shutil.copyfile(path, staging)
            if rendered(pid, cid)[1]["revision"] != revision or staging.stat().st_size != current["size"]:
                raise NeedsReview("The clip changed during approval. Preview the current version and approve again.")
            staging.replace(destination)
            project = store.load(pid) or {}
            job = {"pid": pid, "cid": cid, "project_title": project.get("title"), "revision": revision,
                   "title": current["title"], "description": current["description"], "visibility": "private",
                   "size": current["size"], "sent": 0, "status": "approved"}
            queue[key] = job
            _save(queue)
        finally:
            staging.unlink(missing_ok=True)
    _wake.set()
    return _public(job)


def request_upload(pid: str, cid: str, revision: str, channel_id: str, title: str, description: str,
                   visibility: str, upload_at: str | None, made_for_kids: bool) -> dict:
    title, description = title.strip(), description.strip()
    if not title or len(title) > 100 or any(char in title + description for char in "<>") or len(description.encode()) > 5000:
        raise NeedsReview("Use a title of 1–100 characters and a description of up to 5,000 UTF-8 bytes. Remove < and >.")
    when = _future(upload_at, "upload").isoformat() if upload_at is not None else None
    with _lock:
        key = _key(pid, cid)
        queue = _queue()
        job = queue.get(key)
        if not job or job["status"] not in {"approved", "scheduled"} or job["revision"] != revision:
            raise NeedsReview("This approval is no longer available for upload. Check the clip and its upload status.")
        channel = oauth.account().get("channel")
        if not channel or channel["id"] != channel_id:
            raise NeedsReview("The connected channel changed. Check the destination and try again.")
        try:
            if rendered(pid, cid)[1]["revision"] != revision:
                raise NeedsReview("The clip changed. Preview and approve the current version in YouTube Review.")
        except NeedsReview as exc:
            job.update(status="review", error=str(exc), upload_at=None)
            _save(queue)
            _discard_snapshot(key)
            raise
        job.update(channel=channel, title=title, description=description, visibility=visibility, publish_at=None,
                   made_for_kids=made_for_kids, upload_at=when, status="scheduled" if when else "queued", error=None)
        _save(queue)
    start_worker()
    _wake.set()
    return _public(job)


def cancel_schedule(pid: str, cid: str) -> dict:
    with _lock:
        queue = _queue()
        job = queue.get(_key(pid, cid))
        if not job or job["status"] != "scheduled":
            raise oauth.YouTubeError("This upload has no schedule to cancel.")
        job.update(status="approved", upload_at=None, channel=None, error=None)
        _save(queue)
    _wake.set()
    return _public(job)


def retry(pid: str, cid: str) -> dict:
    with _lock:
        queue = _queue()
        job = queue.get(_key(pid, cid))
        if not job or job["status"] != "failed":
            raise oauth.YouTubeError("This upload is unavailable for retry.")
        if oauth.account().get("channel", {}).get("id") != job["channel"]["id"]:
            raise oauth.YouTubeError("Reconnect the destination channel before retrying.")
        job.update(status="queued", error=None)
        _save(queue)
    start_worker()
    _wake.set()
    return _public(job)


def disconnect() -> None:
    with _lock:
        if any(job["status"] in ACTIVE or job["status"] == "scheduled" for job in _queue().values()):
            raise oauth.YouTubeError("Wait for active uploads and cancel scheduled uploads before disconnecting.")
        oauth.disconnect()


def _update(key: str, **changes) -> None:
    with _lock:
        queue = _queue()
        queue[key].update(changes)
        _save(queue)


def _require_success(response: httpx.Response) -> None:
    code = response.status_code
    if code in (408, 429) or code >= 500:
        raise TemporaryError(f"YouTube temporarily rejected the request (HTTP {code}).")
    if code >= 300:
        try:
            message = response.json()["error"]["message"]
        except (ValueError, TypeError, KeyError):
            message = f"HTTP {code}"
        raise oauth.YouTubeError(f"YouTube rejected the upload: {str(message)[:280]}")


def _session_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in {"youtube.googleapis.com", "www.googleapis.com"} or parts.path != "/upload/youtube/v3/videos":
        raise oauth.YouTubeError("YouTube did not return a valid upload session.")
    return url


def _interpret(response: httpx.Response, size: int) -> int | str:
    if response.status_code == 308:
        header = response.headers.get("Range", "")
        match = re.fullmatch(r"bytes=0-(\d+)", header)
        if not header:
            return 0
        if match and (offset := int(match[1]) + 1) < size:
            return offset
        raise TemporaryError("YouTube returned an unexpected upload offset.")
    _require_success(response)
    try:
        video_id = response.json()["id"]
        if isinstance(video_id, str) and re.fullmatch(r"[\w-]{11}", video_id):
            return video_id
    except (ValueError, TypeError, KeyError):
        pass
    raise TemporaryError("YouTube did not confirm the uploaded video ID.")


def _transfer(key: str, job: dict) -> str:
    session = job.get("session")
    if not session and rendered(job["pid"], job["cid"])[1]["revision"] != job["revision"]:
        raise NeedsReview("The clip changed while queued. Preview the new version before uploading.")
    saved = oauth.account()
    if saved.get("channel", {}).get("id") != job["channel"]["id"]:
        raise oauth.YouTubeError("Reconnect the channel that approved this upload.")
    snapshot = _snapshot(key)
    size = job["size"]
    if not snapshot.is_file() or snapshot.stat().st_size != size:
        if job.get("final_sent"):
            raise oauth.YouTubeError("The local upload copy is missing. Check YouTube Studio for the upload result.")
        raise NeedsReview("The local upload copy is missing. Preview and approve the clip again.")
    with httpx.Client(timeout=45) as client:
        token = oauth.access_token(client, saved)
        headers = {"Authorization": f"Bearer {token}"}
        if not session:
            if oauth.get_channel(client, token)["id"] != job["channel"]["id"]:
                raise oauth.YouTubeError("Google authorized a different channel. Reconnect the approved channel.")
            status = {"privacyStatus": "private" if job["publish_at"] else job["visibility"],
                      "selfDeclaredMadeForKids": job["made_for_kids"]}
            if job["publish_at"]:
                status["publishAt"] = _future(job["publish_at"]).isoformat()
            if rendered(job["pid"], job["cid"])[1]["revision"] != job["revision"]:
                raise NeedsReview("The clip changed while queued. Preview the new version before uploading.")
            response = client.post(UPLOAD_URL, params={"part": "snippet,status", "uploadType": "resumable"},
                                   headers={**headers, "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"},
                                   json={"snippet": {"title": job["title"], "description": job["description"], "categoryId": "20"},
                                         "status": status})
            _require_success(response)
            session = _session_url(response.headers.get("Location", ""))
            _update(key, session=session)
            result: int | str = 0
        else:
            response = client.put(_session_url(session), headers={**headers, "Content-Range": f"bytes */{size}", "Content-Length": "0"}, content=b"")
            if response.status_code in (404, 410):
                if job.get("final_sent"):
                    raise oauth.YouTubeError("YouTube lost the upload session after the final chunk. Check YouTube Studio before retrying.")
                _update(key, session=None, sent=0)
                raise TemporaryError("YouTube expired the upload session. Starting it again.")
            result = _interpret(response, size)
        with snapshot.open("rb") as video:
            while isinstance(result, int):
                if job["publish_at"]:
                    _future(job["publish_at"])
                _update(key, sent=result)
                video.seek(result)
                chunk = video.read(CHUNK_SIZE)
                if not chunk:
                    raise TemporaryError("The upload could not read the next part of the video.")
                end = result + len(chunk) - 1
                if end + 1 == size:
                    _update(key, final_sent=True)
                response = client.put(session, content=chunk, headers={**headers, "Content-Type": "video/mp4",
                                      "Content-Range": f"bytes {result}-{end}/{size}"})
                acknowledged = _interpret(response, size)
                if isinstance(acknowledged, int) and acknowledged <= result:
                    raise TemporaryError("YouTube paused the upload before acknowledging the next chunk.")
                result = acknowledged
    return result


def _claim_upload(now: datetime) -> tuple[str | None, float | None]:
    with _lock:
        queue = _queue()
        key = next((key for key, job in queue.items() if job["status"] in ACTIVE), None)
        if key is None:
            scheduled = [(datetime.fromisoformat(job["upload_at"]), key) for key, job in queue.items()
                         if job["status"] == "scheduled"]
            if not scheduled:
                return None, None
            when, key = min(scheduled)
            if when > now:
                return None, min((when - now).total_seconds(), 30)
        queue[key].update(status="uploading", error=None)
        _save(queue)
        return key, None


def _run() -> None:
    while True:
        _wake.clear()
        key, wait = _claim_upload(datetime.now(timezone.utc))
        if key is None:
            _wake.wait(wait)
        else:
            for attempt in range(4):
                try:
                    with _lock:
                        job = _queue()[key]
                    video_id = _transfer(key, job)
                    _update(key, status="uploaded", video_id=video_id, sent=job["size"], session=None)
                    _discard_snapshot(key)
                    break
                except (httpx.TransportError, TemporaryError) as exc:
                    if attempt == 3:
                        error = str(exc) if isinstance(exc, TemporaryError) else "The upload connection was interrupted. Retry to resume."
                        _update(key, status="failed", error=error)
                        break
                    time.sleep(2 ** attempt)
                except NeedsReview as exc:
                    with _lock:
                        _update(key, status="review", error=str(exc), session=None)
                        _discard_snapshot(key)
                    break
                except (oauth.YouTubeError, OSError, ValueError, KeyError, httpx.HTTPError) as exc:
                    error = str(exc) if isinstance(exc, oauth.YouTubeError) else "The upload could not finish. Check your connection and try again."
                    _update(key, status="failed", error=error)
                    break


def start_worker() -> None:
    global _worker
    with _lock:
        if not _worker or not _worker.is_alive():
            _worker = threading.Thread(target=_run, name="youtube-upload", daemon=True)
            _worker.start()
            _wake.set()
