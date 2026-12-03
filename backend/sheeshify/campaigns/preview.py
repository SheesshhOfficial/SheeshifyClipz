"""What the live clip editor needs: a clean copy of the clip (no text, no sound) to play the song over,
and the on-screen text drawn alone, by the same subtitle engine as the final render."""
from __future__ import annotations

import hashlib
import json
import threading
import uuid
from pathlib import Path

from .. import config, media, store
from ..pipeline import captions, render
from . import run, sonic, specs

_lock = threading.Lock()          # one preview render at a time


def _files(proj: dict, clip_id: str) -> list[Path]:
    return list((config.CACHE / proj["cache_key"]).glob(f"preview_{clip_id}_*.mp4"))


def remove(proj: dict, clip_id: str) -> None:
    for f in _files(proj, clip_id):
        f.unlink(missing_ok=True)


def base_path(proj: dict, cid: str, clip: dict) -> Path:
    if specs.CAMPAIGNS[cid].get("builder") == "montage":
        return sonic.clean_path(proj, clip)
    setup = run.render_setup(proj, cid, clip, "mute")
    key = json.dumps([clip["start"], clip["end"], setup.layout.model_dump(), setup.fps], sort_keys=True)
    return store.cache_dir(proj["cache_key"]) / f"preview_{clip['id']}_{hashlib.sha1(key.encode()).hexdigest()[:8]}.mp4"


def base(proj: dict, cid: str, clip: dict) -> Path:
    """The clean clip, rendered the first time it is asked for."""
    with _lock:
        out = base_path(proj, cid, clip)
        if out.exists():
            return out
        remove(proj, clip["id"])
        if specs.CAMPAIGNS[cid].get("builder") == "montage":
            sonic.render_montage(proj, clip, out, None)
            return out
        setup = run.render_setup(proj, cid, clip, "mute")
        setup.hook = setup.hook.model_copy(update={"enabled": False})
        setup.extras = setup.extras.model_copy(update={"thumbnail": False})
        render.render_clip(Path(proj["source"]["path"]), proj["source"],
                           {"id": f"{clip['id']}_preview", "start": clip["start"], "end": clip["end"], "hook": "", "words": [],
                            "layout": setup.layout.model_dump(), "caption": setup.caption.model_dump()},
                           setup, {"segments": []}, out, config.load_settings()["encoder"])
        return out


def text_image(proj: dict, cid: str, clip: dict, text: str) -> bytes:
    """A transparent 540x960 PNG holding only the on-screen text, placed exactly as in the final clip."""
    setup = run.render_setup(proj, cid, clip, "mute")
    render.RENDER_DIR.mkdir(parents=True, exist_ok=True)
    captions.stage_fonts(render.RENDER_DIR / "fonts")
    name = f"text_{uuid.uuid4().hex[:10]}"
    ass, png = render.RENDER_DIR / f"{name}.ass", render.RENDER_DIR / f"{name}.png"
    ass.write_text(captions.build_ass([], 0, 10, setup.caption, text, setup.hook), encoding="utf-8")
    try:
        # drawn at the 1 s mark, after the text's fade-in
        media.run([media.ffmpeg_bin(), "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black@0.0:s=1080x1920:r=5:d=2,format=rgba",
                   "-vf", f"ass={ass.name}:fontsdir=fonts:alpha=1,scale=540:960", "-ss", "1", "-frames:v", "1", png.name],
                  cwd=render.RENDER_DIR, timeout=30)
        return png.read_bytes()
    finally:
        ass.unlink(missing_ok=True)
        png.unlink(missing_ok=True)
