"""User PNG overlays (logo, frame, sticker): validated, stored once by content hash, composited at render."""
from __future__ import annotations

import hashlib
import io
import json
import re
from pathlib import Path
from typing import Optional

from PIL import Image

from .. import config
from ..schemas import Overlay

MAX_BYTES = 20 * 1024 * 1024
MAX_SIDE = 8000
_NAME = re.compile(r"[0-9a-f]{16}\.png")
CW, CH = 1080, 1920


def folder() -> Path:
    d = config.DATA / "overlays"
    d.mkdir(parents=True, exist_ok=True)
    return d


def path(file: str) -> Optional[Path]:
    """Path of a stored overlay, or None. Only our own hash names are accepted (no traversal)."""
    if not _NAME.fullmatch(file or ""):
        return None
    p = folder() / file
    return p if p.exists() else None


def save(data: bytes, original_name: str = "") -> dict:
    """Validate and store a PNG. Raises ValueError with a message meant for the user."""
    if len(data) > MAX_BYTES:
        raise ValueError("That PNG is larger than 20 MB")
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.format != "PNG":
                raise ValueError("Only PNG files are supported")
            w, h = im.size
            if w > MAX_SIDE or h > MAX_SIDE:
                raise ValueError(f"That image is too large ({w}x{h}). Keep each side under {MAX_SIDE}px")
            im.verify()
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001 - any decoder error means it is not a usable PNG
        raise ValueError("That file is not a readable PNG") from exc
    file = hashlib.sha256(data).hexdigest()[:16] + ".png"
    name = Path(original_name or "overlay.png").name[:80]
    target = folder() / file
    if not target.exists():
        target.write_bytes(data)
    info = {"file": file, "name": name, "width": w, "height": h}
    (folder() / (file + ".json")).write_text(json.dumps(info), encoding="utf-8")
    return info


def list_all() -> list[dict]:
    out = []
    for meta in sorted(folder().glob("*.png.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            info = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if path(info.get("file", "")):
            out.append(info)
    return out


def place(overlay: Overlay, img_w: int, img_h: int) -> tuple[int, int, int, int]:
    """(left, top, width, height) in canvas pixels. x/y are the overlay's centre, width is a share of 1080.
    The UI preview uses the same formula."""
    w = max(2, int(round(overlay.width * CW)))
    h = max(2, int(round(w * img_h / img_w)))
    return int(round(overlay.x * CW - w / 2)), int(round(overlay.y * CH - h / 2)), w, h


def specs(items: list[Overlay]) -> list[dict]:
    """Resolve the enabled overlays that still exist on disk, in drawing order."""
    out = []
    for o in items:
        p = path(o.file)
        if not o.enabled or p is None:
            continue
        with Image.open(p) as im:
            iw, ih = im.size
        x, y, w, h = place(o, iw, ih)
        out.append({"path": p, "x": x, "y": y, "w": w, "h": h, "opacity": o.opacity, "above": o.above_captions})
    return out


def missing(items: list[Overlay]) -> list[str]:
    return [o.name or o.file for o in items if o.enabled and path(o.file) is None]
