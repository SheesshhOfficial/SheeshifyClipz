"""Approval and resumable upload regressions without a live YouTube account."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sheeshify import youtube_api, youtube_upload as uploads


@pytest.fixture
def clip_review(monkeypatch, tmp_path):
    monkeypatch.setattr(uploads.config, "DATA", tmp_path)
    monkeypatch.setattr(uploads, "start_worker", lambda: None)
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"approved video")
    clip = {"id": "clip", "status": "done", "file": str(video), "title": "Example", "description": "Description", "hashtags": ["#Gaming"]}
    project = {"id": "project", "clips": [clip]}
    channel = {"id": "channel", "title": "Test channel"}
    monkeypatch.setattr(uploads.store, "load", lambda pid: project if pid == "project" else None)
    monkeypatch.setattr(uploads.oauth, "account", lambda: {"channel": channel})
    app = FastAPI()
    app.include_router(youtube_api.router)
    return TestClient(app), clip, channel


def test_approval_holds_current_render_until_an_upload_is_requested(clip_review):
    client, clip, channel = clip_review
    render = client.get("/api/youtube/projects/project").json()["clip"]["render"]
    base = "/api/youtube/projects/project/clips/clip"
    response = client.get(f"{base}/preview/{render['revision']}", headers={"Range": "bytes=0-7"})
    assert response.status_code == 206
    assert response.content == b"approved"
    approval = {"revision": render["revision"]}
    options = {**approval, "channel_id": channel["id"], "title": "My title", "description": render["description"], "made_for_kids": False}
    assert client.post(f"{base}/upload", json=options).status_code == 409
    assert client.post(f"{base}/approve", json={"revision": "stale"}).status_code == 409
    assert client.post(f"{base}/approve", json=approval).json()["status"] == "approved"
    assert client.post(f"{base}/approve", json=approval).status_code == 409
    assert uploads._claim_upload(datetime.now(timezone.utc)) == (None, None)
    assert client.get("/api/youtube/uploads").json()[0]["visibility"] == "private"
    assert client.post(f"{base}/upload", json={**options, "channel_id": "wrong"}).status_code == 409
    assert client.post(f"{base}/upload", json=options).json()["status"] == "queued"
    assert client.post(f"{base}/upload", json=options).status_code == 409
    key, job = next(iter(uploads._queue().items()))
    assert job["description"] == "Description\n\n#Gaming"
    assert uploads._snapshot(key).read_bytes() == b"approved video"
    clip["description"] = "Edited while queued"
    with pytest.raises(uploads.NeedsReview):
        uploads._transfer(key, job)


def test_future_upload_can_be_rescheduled_or_cancelled_and_claimed_after_restart(clip_review):
    client, _, channel = clip_review
    _, render = uploads.rendered("project", "clip")
    uploads.approve("project", "clip", render["revision"])
    base = "/api/youtube/projects/project/clips/clip"
    options = {"revision": render["revision"], "channel_id": channel["id"], "title": render["title"], "made_for_kids": False}
    now = datetime.now(timezone.utc)
    first = now + timedelta(hours=1)
    second = now + timedelta(hours=2)
    assert client.post(f"{base}/upload", json={**options, "upload_at": now.isoformat()}).status_code == 409
    assert client.post(f"{base}/upload", json={**options, "upload_at": first.isoformat()}).json()["status"] == "scheduled"
    assert client.post(f"{base}/cancel-schedule").json()["status"] == "approved"
    assert uploads._claim_upload(second) == (None, None)
    client.post(f"{base}/upload", json={**options, "upload_at": first.isoformat()})
    assert client.post(f"{base}/upload", json={**options, "upload_at": second.isoformat()}).json()["upload_at"] == second.isoformat()
    assert uploads._claim_upload(first) == (None, 30)
    assert uploads._claim_upload(second)[0] == uploads._key("project", "clip")
    assert client.get("/api/youtube/uploads").json()[0]["status"] == "uploading"
    assert client.post(f"{base}/cancel-schedule").status_code == 409


def test_resumable_transfer_queries_original_session_after_connection_loss(clip_review, monkeypatch):
    _, _, channel = clip_review
    _, render = uploads.rendered("project", "clip")
    uploads.approve("project", "clip", render["revision"])
    uploads.request_upload("project", "clip", render["revision"], channel["id"], "My title", "Description", "private", None, False)
    key, job = next(iter(uploads._queue().items()))
    monkeypatch.setattr(uploads.oauth, "access_token", lambda *_: "test-token")
    monkeypatch.setattr(uploads.oauth, "get_channel", lambda *_: channel)
    requests = []

    def handle(request):
        requests.append(request)
        if request.method == "POST":
            assert b'"privacyStatus":"private"' in request.content
            return httpx.Response(200, headers={"Location": uploads.UPLOAD_URL + "?upload_id=test"})
        if request.headers["Content-Range"].startswith("bytes */"):
            return httpx.Response(308, headers={"Range": "bytes=0-7"})
        if len(requests) == 2:
            assert request.content == b"approved video"
            raise httpx.ReadError("interrupted", request=request)
        assert request.headers["Content-Range"] == "bytes 8-13/14"
        assert request.content == b" video"
        return httpx.Response(201, json={"id": "testvideo01"})

    transport = httpx.MockTransport(handle)
    monkeypatch.setattr(uploads, "httpx", SimpleNamespace(Client=lambda **kwargs: httpx.Client(transport=transport, **kwargs),
                                                        Response=httpx.Response))
    with pytest.raises(httpx.ReadError):
        uploads._transfer(key, job)
    assert uploads._transfer(key, uploads._queue()[key]) == "testvideo01"
    assert [request.method for request in requests] == ["POST", "PUT", "PUT", "PUT"]
