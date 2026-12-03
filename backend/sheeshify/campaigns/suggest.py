"""Ten on-screen text ideas for one clip, written by an AI that looks at its frames and held to the brief."""
from __future__ import annotations

import re
from pathlib import Path

from ..media import CancelToken
from ..pipeline import captions
from . import run, specs, vision

WANTED = 10


def _tidy(line: object) -> str:
    text = captions.clean_text(str(line))                       # the clip can't draw emoji
    text = re.sub(r"^\s*(\d+[.)]\s*|[-*•]\s*)", "", text)       # numbering / bullets
    return " ".join(text.strip().strip('"“”').split())


def _accept(campaign: str, lines: list, seen: set[str]) -> list[str]:
    out = []
    for line in lines:
        text = _tidy(line)
        if 3 <= len(text) <= 70 and "#" not in text and text.lower() not in seen and not specs.text_problem(campaign, text):
            seen.add(text.lower())
            out.append(text)
    return out


def _prompt(campaign: str, clip: dict, hint: str, avoid: set[str]) -> str:
    spec = specs.CAMPAIGNS[campaign]
    fmt = spec["formats"][clip["format"]]
    examples = "; ".join(_tidy(x) for x in spec["text_bank"][clip["format"]])
    rules = ("Never say or suggest the song is in GTA 6, and never mention a radio or soundtrack. "
             if campaign == "djtunez" else
             "The text must be about the character, the scene or the line shown. Never mention other titles, release dates, "
             "rumors, links or the studios. Family friendly. " if campaign == "sonic" else "")
    return (
        f"These are frames in time order from a {clip['end'] - clip['start']:.0f}-second GTA 6 clip.\n"
        f"Campaign: {spec['summary']} Format: {fmt['label']} ({fmt['want']}).\n"
        f"Write 16 DIFFERENT on-screen text lines for this short video. Tone examples from the brief: {examples}.\n"
        "Rules: at most 9 words each; casual lowercase like a real viewer; one idea per line; no emojis, hashtags or quote "
        "marks; only talk about what is really visible; no invented events or names; no swearing, drugs, weapons, violence, "
        f"sex or politics. {rules}"
        "Mix the styles: some 'pov: ...', some reactions, some questions, some about the mood or the music.\n"
        + (f"The editor asks for: {hint}\n" if hint else "")
        + (f"Do not repeat these: {'; '.join(sorted(avoid)[:30])}\n" if avoid else "")
        + 'Return {"lines":["..."]}')


def suggest(proj: dict, campaign: str, clip: dict, hint: str = "", previous: list | None = None) -> list[dict]:
    """[{text, source: "ai" | "brief"}], ten of them. `previous` lines are not offered again."""
    length = clip["end"] - clip["start"]
    if clip.get("segments"):
        times = [seg["start"] + seg["dur"] / 2 for seg in clip["segments"][:6]]
    else:
        times = [clip["start"] + length * (i + 0.5) / 6 for i in range(6)]
    frames = [f for f in run._grab(Path(proj["source"]["path"]), times, 512, CancelToken()) if f is not None]
    if not frames:
        raise ValueError("Couldn't read frames from the source video")
    hint = " ".join(hint.split())[:200]
    seen = {clip.get("text", "").lower()} | {_tidy(x).lower() for x in (previous or [])}
    avoid = set(seen) - {""}
    found: list[str] = []
    for attempt in range(2):
        data = vision.ask([vision.sheet(frames, columns=3, size=(448, 252))], _prompt(campaign, clip, hint, avoid | {x.lower() for x in found}),
                          max_tokens=1500, temperature=0.9)
        found += _accept(campaign, data.get("lines", []) if isinstance(data, dict) else [], seen)
        if len(found) >= WANTED:
            break
    out = [{"text": t, "source": "ai"} for t in found[:WANTED]]
    # the brief's own lines fill any gap
    banks = specs.CAMPAIGNS[campaign]["text_bank"]
    spare = list(banks[clip["format"]]) if campaign == "sonic" else [x for bank in banks.values() for x in bank]
    for text in _accept(campaign, spare, seen)[: WANTED - len(out)]:
        out.append({"text": text, "source": "brief"})
    return out
