"""What gets published: each clip's title / description plus the video's custom endings, and the publish kit.

The clip keeps its own title and description (editable, used for file names); the endings from
Setup > Custom details are added on the way out, so changing them never duplicates text.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import media
from .pipeline.highlights import name_streamer, strip_tags

TITLE_LIMIT = 100        # YouTube's maximum title length


def final_title(title: str, custom: dict | None) -> str:
    """Title + ending. If that is too long for YouTube, the clip's own title is shortened, never the ending."""
    title = strip_tags(title)                     # titles carry no hashtags
    ending = " ".join(((custom or {}).get("title_suffix") or "").split())
    if not ending:
        return title
    room = TITLE_LIMIT - len(ending) - 1
    if len(title) > room:
        cut = title[: max(room, 0) + 1]
        title = cut.rsplit(" ", 1)[0] if " " in cut else cut[: max(room, 0)]
        title = title.rstrip(" ,.-#")
    return f"{title} {ending}".strip()


def final_description(description: str, custom: dict | None, uploader: str | None = None) -> str:
    description = name_streamer((description or "").rstrip(), uploader)
    ending = ((custom or {}).get("description_suffix") or "").strip()
    return f"{description}\n\n{ending}".strip() if ending else description


def decorate(proj: dict) -> dict:
    """Add published_title / published_description to every clip (current and history) for the UI."""
    custom = (proj.get("setup") or {}).get("custom")
    clips = list(proj.get("clips", []))
    for batch in proj.get("history", []):
        clips += batch.get("clips", [])
    for c in clips:
        c["published_title"] = final_title(c.get("title", ""), custom)
        c["published_description"] = final_description(c.get("description", ""), custom, proj.get("uploader"))
    return proj


def write_kit(root: Path, proj: dict) -> None:
    """PUBLISH_KIT.md + publish_kit.json for the clips that currently have a video."""
    custom = (proj.get("setup") or {}).get("custom")
    ready = [c for c in proj.get("clips", []) if c.get("keep", True) and c.get("file") and Path(c["file"]).exists()]
    lines = [f"# {proj['title']}", "", f"- Source: {proj['url']}", f"- Channel: {proj.get('uploader') or 'unknown'}",
             f"- Clips: {len(ready)}", "- Created with SheeshifyClipz", ""]
    kit = []
    for c in ready:
        name = Path(c["file"]).name
        title = final_title(c["title"], custom)
        description = final_description(c["description"], custom, proj.get("uploader"))
        lines += [f"## {c['rank']}. {title}", "",
                  f"- File: `clips/{name}`",
                  f"- Source time: {media.fmt_ts(c['start'])} - {media.fmt_ts(c['end'])} ({c['end'] - c['start']:.0f}s)",
                  f"- Score: {c['score']}/100", f"- Hook text: {c['hook']}", f"- Why: {c.get('reason', '')}", "",
                  "**Description**", "", description, "", f"**Tags**: {' '.join(c['hashtags'])}", ""]
        kit.append({"file": f"clips/{name}", "title": title, "hook": c["hook"], "description": description,
                    "hashtags": c["hashtags"], "score": c["score"], "start": c["start"], "end": c["end"]})
    root.mkdir(parents=True, exist_ok=True)
    (root / "PUBLISH_KIT.md").write_text("\n".join(lines), encoding="utf-8")
    (root / "publish_kit.json").write_text(json.dumps(kit, indent=2, ensure_ascii=False), encoding="utf-8")
