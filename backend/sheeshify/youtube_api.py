"""Review and approval endpoints for the local YouTube uploader."""
from __future__ import annotations

from html import escape
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, StrictBool

from . import store, youtube_oauth as oauth, youtube_upload as uploads

router = APIRouter(prefix="/api/youtube")


@router.get("/channel")
def channel() -> dict:
    return oauth.status()


@router.get("/uploads")
def upload_list() -> list[dict]:
    return uploads.jobs()


@router.post("/oauth/start")
def connect(request: Request, client: dict) -> dict:
    try:
        return {"url": oauth.start(client, request.scope["server"][1])}
    except oauth.YouTubeError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/oauth/callback", response_class=HTMLResponse)
def callback(state: str = "", code: str | None = None, error: str | None = None) -> HTMLResponse:
    try:
        oauth.finish(state, code, bool(error))
        message, status_code = "YouTube channel connected. Return to SheeshifyClipz.", 200
    except oauth.YouTubeError as exc:
        message, status_code = str(exc), 400
    return HTMLResponse(f"<!doctype html><meta charset=utf-8><title>SheeshifyClipz YouTube sign-in</title><p>{escape(message)}</p>",
                        status_code=status_code, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.post("/disconnect")
def disconnect() -> dict:
    try:
        uploads.disconnect()
    except oauth.YouTubeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return oauth.status()


@router.get("/projects/{pid}")
def reviews(pid: str) -> dict:
    project = store.load(pid)
    if project is None:
        raise HTTPException(404, "Project not found")
    return uploads.reviews(project)


@router.get("/projects/{pid}/clips/{cid}/preview/{revision}")
def preview(pid: str, cid: str, revision: str) -> FileResponse:
    try:
        path, current = uploads.rendered(pid, cid)
        if current["revision"] != revision:
            raise uploads.NeedsReview("The clip changed. Open the current preview.")
    except uploads.NeedsReview as exc:
        raise HTTPException(409, str(exc)) from exc
    return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "no-store"})


class Approval(BaseModel):
    revision: str


class UploadRequest(BaseModel):
    revision: str
    channel_id: str
    title: str
    description: str = ""
    visibility: Literal["private", "unlisted", "public"] = "private"
    upload_at: str | None = None
    made_for_kids: StrictBool


@router.post("/projects/{pid}/clips/{cid}/approve", status_code=202)
def approve(pid: str, cid: str, approval: Approval) -> dict:
    try:
        return uploads.approve(pid, cid, approval.revision)
    except oauth.YouTubeError as exc:
        raise HTTPException(409, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(409, "The rendered clip could not be copied for upload. Check the file and free disk space.") from exc


@router.post("/projects/{pid}/clips/{cid}/upload", status_code=202)
def request_upload(pid: str, cid: str, request: UploadRequest) -> dict:
    try:
        return uploads.request_upload(pid, cid, **request.model_dump())
    except oauth.YouTubeError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/projects/{pid}/clips/{cid}/cancel-schedule")
def cancel_schedule(pid: str, cid: str) -> dict:
    try:
        return uploads.cancel_schedule(pid, cid)
    except oauth.YouTubeError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/projects/{pid}/clips/{cid}/retry", status_code=202)
def retry(pid: str, cid: str) -> dict:
    try:
        return uploads.retry(pid, cid)
    except oauth.YouTubeError as exc:
        raise HTTPException(409, str(exc)) from exc
