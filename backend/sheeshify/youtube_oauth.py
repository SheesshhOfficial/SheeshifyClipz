"""Google desktop OAuth and Windows-protected channel credentials."""
from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import re
import secrets
import threading
import time
from ctypes import wintypes
from urllib.parse import urlencode

import httpx

from . import config

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://youtube.googleapis.com/youtube/v3"
SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
_lock = threading.RLock()
_flow: dict = {}


class YouTubeError(RuntimeError):
    pass


class _Blob(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(value: bytes, protect: bool) -> bytes:
    buffer = ctypes.create_string_buffer(value)
    source = _Blob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = _Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    operation = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.length)
    finally:
        kernel.LocalFree(result.data)


def _account_file():
    return config.DATA / "youtube-account.bin"


def account() -> dict:
    with _lock:
        path = _account_file()
        if not path.exists():
            return {}
        try:
            return json.loads(_dpapi(path.read_bytes(), False))
        except (OSError, ValueError, AttributeError) as exc:
            raise YouTubeError("The saved YouTube connection cannot be opened. Disconnect it and reconnect.") from exc


def status() -> dict:
    with _lock:
        try:
            channel, error = account().get("channel"), _flow.get("error")
        except YouTubeError as exc:
            channel, error = None, str(exc)
        return {"channel": channel, "error": error, "can_disconnect": _account_file().exists()}


def disconnect() -> None:
    with _lock:
        _flow.clear()
        _account_file().unlink(missing_ok=True)


def start(client: dict, port: int) -> str:
    installed = client.get("installed")
    if not isinstance(installed, dict):
        raise YouTubeError("Choose the JSON file for a Google OAuth Desktop app client.")
    client_id, client_secret = installed.get("client_id"), installed.get("client_secret")
    if not isinstance(client_id, str) or not re.fullmatch(r"[\w-]+\.apps\.googleusercontent\.com", client_id):
        raise YouTubeError("The Google OAuth client ID is missing or invalid.")
    if not isinstance(client_secret, str) or not client_secret or len(client_secret) > 512:
        raise YouTubeError("The Google OAuth client secret is missing or invalid.")
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    with _lock:
        if _account_file().exists():
            raise YouTubeError("Disconnect the current YouTube channel before connecting another.")
        _flow.clear()
        _flow.update(state=secrets.token_urlsafe(32), verifier=verifier, expires=time.monotonic() + 600,
                     redirect_uri=f"http://127.0.0.1:{port}/api/youtube/oauth/callback",
                     client_id=client_id, client_secret=client_secret)
        params = {"client_id": client_id, "redirect_uri": _flow["redirect_uri"], "response_type": "code",
                  "scope": SCOPES, "access_type": "offline", "prompt": "consent select_account",
                  "state": _flow["state"], "code_challenge": challenge, "code_challenge_method": "S256"}
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)


def _tokens(client: httpx.Client, credentials: dict, **params) -> dict:
    response = client.post(TOKEN_URL, data={"client_id": credentials["client_id"],
                                           "client_secret": credentials["client_secret"], **params})
    if response.is_error:
        raise YouTubeError("Google authorization failed. Check the OAuth app setup or reconnect your channel.")
    tokens = response.json()
    if not tokens.get("access_token"):
        raise YouTubeError("Google did not return an access token. Reconnect your channel.")
    return tokens


def access_token(client: httpx.Client, saved: dict) -> str:
    return _tokens(client, saved, grant_type="refresh_token", refresh_token=saved["refresh_token"])["access_token"]


def get_channel(client: httpx.Client, token: str) -> dict:
    response = client.get(f"{API}/channels", params={"part": "snippet", "mine": "true"},
                          headers={"Authorization": f"Bearer {token}"})
    if response.is_error:
        raise YouTubeError("YouTube could not verify the channel. Check that the YouTube Data API is enabled and reconnect.")
    result = response.json()
    items = result.get("items", [])
    if len(items) != 1 or result.get("nextPageToken"):
        raise YouTubeError("Google must authorize exactly one YouTube channel. Choose the channel during sign-in.")
    item = items[0]
    return {"id": item["id"], "title": item["snippet"]["title"], "handle": item["snippet"].get("customUrl")}


def finish(state: str, code: str | None, denied: bool) -> None:
    with _lock:
        if not _flow.get("state") or not secrets.compare_digest(_flow["state"].encode(), state.encode()) or _flow["expires"] < time.monotonic():
            raise YouTubeError("This YouTube sign-in link has expired or was already used. Start sign-in again.")
        flow = _flow.copy()
        _flow.pop("state")
    try:
        if denied or not code:
            raise YouTubeError("YouTube sign-in was cancelled or permissions were declined.")
        with httpx.Client(timeout=20) as client:
            tokens = _tokens(client, flow, grant_type="authorization_code", code=code,
                             redirect_uri=flow["redirect_uri"], code_verifier=flow["verifier"])
            if not tokens.get("refresh_token"):
                raise YouTubeError("Google did not grant offline access. Start sign-in again and grant the requested permissions.")
            channel = get_channel(client, tokens["access_token"])
        saved = {key: flow[key] for key in ("client_id", "client_secret")}
        saved.update(channel=channel, refresh_token=tokens["refresh_token"])
        with _lock:
            if _flow.get("verifier") != flow["verifier"]:
                raise YouTubeError("This YouTube sign-in was superseded. Return to SheeshifyClipz.")
            path = _account_file()
            temp = path.with_suffix(".tmp")
            temp.write_bytes(_dpapi(json.dumps(saved).encode(), True))
            temp.replace(path)
            _flow.clear()
    except (httpx.HTTPError, OSError, AttributeError, KeyError, ValueError, YouTubeError) as exc:
        message = str(exc) if isinstance(exc, YouTubeError) else "YouTube sign-in could not be completed. Try connecting again."
        with _lock:
            if _flow.get("verifier") == flow["verifier"]:
                _flow.clear()
                _flow["error"] = message
        raise YouTubeError(message) from exc
