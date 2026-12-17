"""Highlight finding: audio/motion/speech signals -> candidate windows -> optional LLM re-rank.

Stage 1 (always, offline): combine loudness spikes, on-screen motion, speech density and hype words into
an activity curve, take its peaks, and grow each peak into a clip window snapped to sentence boundaries.
Stage 2 (when an AI provider is configured): the LLM reads each candidate's transcript, picks the exact
start/end sentence, scores the moment and writes title / hook / description / hashtags. Code validates
everything the model returns, so a bad answer can never produce an invalid clip.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from typing import Callable, Optional

import numpy as np

from .. import llm
from ..media import fmt_ts
from ..schemas import Setup
from . import gameplay
from .signals import HOP

HYPE = [
    "oh my god", "omg", "no way", "what the", "wtf", "holy", "bro", "dude", "crazy", "insane", "let's go", "lets go",
    "are you serious", "i can't", "i cant", "i'm dead", "yooo", "nooo", "hold on", "help", "oh no", "oh shit",
    "run", "go go", "get out", "look at", "watch out", "bruh", "lmao", "lol", "haha", "scream", "oh my",
    "no no", "what is that", "what's that", "i'm done", "unbelievable", "sick", "goated", "legend", "what the fuck",
    "arre", "pagal", "kya baat", "zabardast", "bhai", "yaar", "kamaal", "bakwas", "mast",
]
_HYPE_RE = re.compile("|".join(re.escape(h) for h in sorted(HYPE, key=len, reverse=True)), re.I)


# ------------------------------------------------------------------ transcript units

def make_units(transcript: dict) -> list[dict]:
    """Sentence-ish units: split on . ? ! … or a pause > 0.8 s. Each carries word-exact start/end."""
    units: list[dict] = []
    cur: list[dict] = []

    def flush() -> None:
        if cur:
            units.append({"id": len(units), "start": cur[0]["start"], "end": cur[-1]["end"],
                          "text": " ".join(w["w"] for w in cur)})
            cur.clear()

    for seg in transcript.get("segments", []):
        for w in seg["words"]:
            if cur and w["start"] - cur[-1]["end"] > 0.8:
                flush()
            cur.append(w)
            if re.search(r"[.!?…]$", w["w"]) and len(cur) >= 2:
                flush()
            elif len(cur) >= 28:
                flush()
    flush()
    return units


# ------------------------------------------------------------------ activity curve

def _smooth(x: np.ndarray, n: int) -> np.ndarray:
    if n <= 1 or len(x) == 0:
        return x
    k = np.ones(n) / n
    return np.convolve(np.pad(x, (n // 2, n - 1 - n // 2), mode="edge"), k, mode="valid")


def build_curve(duration: float, audio: Optional[dict], motion: Optional[dict], units: list[dict],
                transcript: dict) -> dict:
    n = int(duration / HOP) + 1
    zeros = np.zeros(n)

    def grid(sig: Optional[dict], key: str) -> np.ndarray:
        if not sig or not sig.get(key):
            return zeros.copy()
        v = np.array(sig[key], dtype=np.float32)
        out = np.zeros(n)
        out[: min(n, len(v))] = v[:n]
        return out

    a = np.clip(grid(audio, "z"), 0, 7) / 7.0
    m = np.clip(grid(motion, "z"), 0, 7) / 7.0 if motion else zeros.copy()

    words_per_bin = np.zeros(n)
    hype = np.zeros(n)
    # a phrase this streamer says every other sentence ("bro") says nothing: weight hype phrases by rarity
    freq: dict[str, int] = {}
    for seg in transcript.get("segments", []):
        for hit in _HYPE_RE.findall(seg["text"]):
            freq[hit.lower()] = freq.get(hit.lower(), 0) + 1
    for seg in transcript.get("segments", []):
        text = seg["text"]
        excl = text.count("!") + text.count("?") * 0.5
        caps = sum(1 for w in seg["words"] if len(w["w"]) > 2 and w["w"].isupper())
        hits = sum(1.0 / (1.0 + freq[h.lower()] / 12.0) for h in _HYPE_RE.findall(text))
        boost = min(1.0, 0.45 * hits + 0.12 * excl + 0.12 * caps)
        for w in seg["words"]:
            i = min(n - 1, int(w["start"] / HOP))
            words_per_bin[i] += 1
            hype[i] = max(hype[i], boost)
    speech = np.clip(_smooth(words_per_bin, 6) * (1.0 / HOP) / 4.0, 0, 1)   # ~ words/sec / 4
    hype = _smooth(hype, 5)
    if motion:
        act = 0.38 * a + 0.17 * m + 0.15 * speech + 0.30 * hype
    else:
        act = 0.46 * a + 0.18 * speech + 0.36 * hype
    act = _smooth(act, 3)
    return {"act": act, "audio": a, "motion": m, "speech": speech, "hype": hype, "n": n}


# ------------------------------------------------------------------ candidates

def _find_peaks(act: np.ndarray, min_sep_s: float, limit: int, lo: int, hi: int) -> list[int]:
    n = len(act)
    thr = float(np.percentile(act[lo:hi], 80)) if hi > lo else 0.0
    cand = []
    w = int(5 / HOP)
    for i in range(max(lo, 1), min(hi, n - 1)):
        seg = act[max(0, i - w): i + w + 1]
        if act[i] >= thr and act[i] > 0 and act[i] == seg.max():
            cand.append(i)
    cand.sort(key=lambda i: act[i], reverse=True)
    picked: list[int] = []
    sep = int(min_sep_s / HOP)
    for i in cand:
        if all(abs(i - j) >= sep for j in picked):
            picked.append(i)
        if len(picked) >= limit:
            break
    return picked


def _snap_start(units: list[dict], t: float, back: float = 9.0) -> float:
    best, bd = t, 1e9
    for u in units:
        if u["start"] > t + 1.0:
            break
        d = t - u["start"]
        if -1.0 <= d <= back and d < bd:
            best, bd = u["start"], d
    return best


def _snap_end(units: list[dict], t: float, fwd: float = 9.0) -> float:
    for u in units:
        if u["end"] >= t - 0.2:
            if u["end"] - t <= fwd:
                return u["end"]
            break
    return t


def _run_around(allowed: np.ndarray, i: int) -> tuple[float, float]:
    """Start and end time of the unbroken allowed stretch containing grid point i, 4 s in from each side."""
    a = b = i
    while a > 0 and allowed[a - 1]:
        a -= 1
    while b < len(allowed) - 1 and allowed[b + 1]:
        b += 1
    margin = 4.0 if (b - a) * HOP > 30 else 0.0
    return (a * HOP + (margin if a > 0 else 0.0)), ((b + 1) * HOP - (margin if b < len(allowed) - 1 else 0.0))


def _allowed_share(allowed: Optional[np.ndarray], start: float, end: float) -> float:
    if allowed is None:
        return 1.0
    part = allowed[int(start / HOP): max(int(end / HOP), int(start / HOP) + 1)]
    return float(part.mean()) if len(part) else 0.0


def make_candidates(curve: dict, units: list[dict], duration: float, setup: Setup, want: int,
                    allowed: Optional[np.ndarray] = None) -> list[dict]:
    act = curve["act"] if allowed is None else np.where(allowed, curve["act"], 0.0)
    lo = int((setup.range_start or 0) / HOP)
    hi = min(len(act), int((setup.range_end or duration) / HOP))
    peaks = _find_peaks(act, 14.0, max(want * 4, 14), lo, hi)
    mx = float(act[lo:hi].max()) if hi > lo else 1.0
    mean_all = float(act[lo:hi].mean()) if hi > lo else 0.0
    target = min(setup.max_len, max(setup.min_len, (setup.min_len + setup.max_len) / 2))
    out = []
    for i in peaks:
        tp = i * HOP
        start = _snap_start(units, tp - 0.35 * target)
        start = max(setup.range_start or 0.0, start)
        end = _snap_end(units, max(start + max(setup.min_len, 0.85 * target), tp + 5.0))
        if end - start > setup.max_len:
            # trim the tail to the last sentence end inside the limit, but keep the payoff
            ends = [u["end"] for u in units if start + setup.min_len * 0.7 <= u["end"] <= start + setup.max_len and u["end"] >= tp + 2]
            end = ends[-1] if ends else min(start + setup.max_len, duration)
        end = min(end, duration, setup.range_end or duration)
        if end - start < setup.min_len * 0.6:
            end = min(duration, start + setup.min_len)
        if allowed is not None:                      # the whole clip must stay inside the gameplay stretch
            first, last = _run_around(allowed, i)
            start, end = max(start, first), min(end, last)
            if end - start < setup.min_len:
                start = max(first, min(start, end - target))
                end = min(last, max(end, start + target))
            if end - start < setup.min_len * 0.8:
                continue
        if end - start < 6:
            continue
        a, b = int(start / HOP), max(int(end / HOP), int(start / HOP) + 1)
        seg = act[a:b]
        peak = float(act[i])
        mean = float(seg.mean()) if len(seg) else 0.0
        snapped_start = any(abs(u["start"] - start) < 0.05 for u in units)
        snapped_end = any(abs(u["end"] - end) < 0.05 for u in units)
        speech = float(curve["speech"][a:b].mean()) if b > a else 0.0
        score = 100 * (0.50 * (peak / mx) + 0.22 * min(1.0, mean / (mean_all * 2 + 1e-6)) +
                       0.16 * (0.5 * snapped_start + 0.5 * snapped_end) + 0.12 * speech)
        out.append({
            "cand": len(out), "peak": tp, "start": round(start, 2), "end": round(end, 2),
            "heur": round(min(100.0, score), 1),
            "signals": {
                "audio": round(float(curve["audio"][max(0, i - 4): i + 5].max()), 2),
                "motion": round(float(curve["motion"][max(0, i - 4): i + 5].max()), 2),
                "hype": round(float(curve["hype"][max(0, i - 6): i + 7].max()), 2),
                "speech": round(speech, 2),
            },
        })
    out.sort(key=lambda c: c["heur"], reverse=True)
    for k, c in enumerate(out):
        c["cand"] = k
    return out


# ------------------------------------------------------------------ text helpers

def _units_between(units: list[dict], a: float, b: float) -> list[dict]:
    return [u for u in units if u["end"] >= a and u["start"] <= b]


def _unit_interest(u: dict, peak: float) -> float:
    text = u["text"]
    n = len(text.split())
    if n < 4 or n > 16:
        return -1.0
    score = 1.2 * len(_HYPE_RE.findall(text)) + 0.8 * text.count("!") + 0.5 * text.count("?")
    score += 1.0 if u["start"] <= peak <= u["end"] else max(0.0, 1.0 - abs(u["start"] - peak) / 12.0)
    return score


def _tidy(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" ,.-—")
    text = re.sub(r"\s+([,.!?])", r"\1", text)
    text = re.sub(r"\s+-(?=\w)", "-", text)
    return text[:1].upper() + text[1:]


_GTA_RE = re.compile(r"\bgta\w*|grand theft auto", re.I)
_GTA6_RE = re.compile(r"\b(?:gta|grand theft auto)[\s_-]*(?:6|vi)\b", re.I)
_GENERIC_CONTEXTS = {"", "gameplay", "gameplay stream", "gaming stream"}


_TAG_RE = re.compile(r"\s*#\w+")
_STREAMER_RE = re.compile(r"\b(?:the\s+)?streamer\b", re.I)


def strip_tags(title: str) -> str:
    """Titles carry no hashtags (they live in the hashtag list)."""
    return " ".join(_TAG_RE.sub("", title or "").split()).strip(" ,.-")


def name_streamer(text: str, name: str | None) -> str:
    """The description says the streamer's name, never the word 'streamer'."""
    name = (name or "").strip()
    return _STREAMER_RE.sub(name, text or "") if name else (text or "")


def _fallback_meta(cand: dict, units: list[dict], ctx: str, uploader: str | None, viral: bool = True,
                   video_title: str = "") -> dict:
    inside = _units_between(units, cand["start"], cand["end"])
    best = max(inside, key=lambda u: _unit_interest(u, cand["peak"]), default=None)
    text = best["text"] if best and _unit_interest(best, cand["peak"]) >= 0 else (inside[0]["text"] if inside else ctx)
    words = text.split()
    title = _tidy(" ".join(words[:12]))
    if len(title) > 68:
        title = title[:68].rsplit(" ", 1)[0]
    hook = re.sub(r"[^\w\s'!?]", "", " ".join(words[:6])).upper().strip() or ctx.upper()
    tags = ["#gaming", "#shorts", "#viral"]
    game_info = video_title if ctx.strip().lower() in _GENERIC_CONTEXTS else ctx
    if _GTA6_RE.search(game_info):
        tags = ["#gta6", "#gta", *tags, "#gtavi"]
    elif _GTA_RE.search(game_info):
        tags = ["#gta", *tags]
    return {"title": title or ctx, "hook": hook, "description": f"{title} {' '.join(tags[:3])}",
            "hashtags": tags, "reason": "Loud, fast-paced moment with strong audio and speech energy."}


SYSTEM_PROMPT = """You are a senior short-form video editor who turns long gaming streams and VODs into viral
YouTube Shorts / TikToks / Reels. You are given candidate moments, each with the transcript around it split into
numbered sentence units. For every candidate you can keep, choose the exact start and end unit so the clip:
- opens on a hook inside the first 2 seconds (a bold statement, reaction, question or the action already happening),
- contains a complete setup -> payoff (never ends mid-sentence, never cuts the punchline off),
- is between {min_len:.0f} and {max_len:.0f} seconds long counting from the start unit to the end unit,
- stands alone: a stranger scrolling past understands it without the rest of the stream.
Prefer: genuine reactions, funny/shocking moments, big gameplay events narrated by the streamer, quotable lines,
chaos, plot twists, fails, clutch plays. Reject: dead air, loading/menu talk, chat reading, repeated content, boring
setup, inside jokes with no context. Rank honestly with the score; only skip a candidate that is truly unusable.
{title_rules}
{game_rules}
Hook is 3-8 words in plain language (shown as on-screen text, never emojis). Hashtags are 6-8 relevant tags.
The title never contains hashtags. In the description, name the streamer by their name (given as STREAMER below) and never
write the word "streamer".
Return ONLY JSON, no commentary."""

TITLE_VIRAL = ("Write punchy gaming Shorts titles: 40-80 characters, the most surprising word in ALL CAPS, "
               "one or two fitting emojis, and no hashtags in the title. "
               "Never lie about what happens.")
TITLE_CLEAN = "Titles are punchy, under 70 characters, no emojis, no hashtags, no clickbait lies."
GAME_RULES = ("Use the supplied game context to identify the game being played. Only name or tag a game if the context "
              "or the clip evidence clearly identifies it. A passing mention of another game does not identify the footage.")


GAMEPLAY_FOCUS = ("FOCUS: GAMEPLAY. Every candidate has the game on screen. Prefer moments about what is happening IN "
                  "the game (action, chases, shootouts, driving, missions, crashes, fails, wins, reactions to game events). "
                  "Score giveaways, chat reading, sub goals, sponsor talk and stream housekeeping very low.\n")


def _prompt(cands: list[dict], units: list[dict], proj_title: str, setup: Setup, want: int,
            pad: float = 14.0, unit_chars: int = 260, uploader: str = "") -> str:
    blocks = []
    for c in cands:
        ctx = _units_between(units, c["start"] - pad, c["end"] + pad)
        lines = [{"u": u["id"], "t": fmt_ts(u["start"]), "text": u["text"][:unit_chars]} for u in ctx][:60]
        inside = [u["id"] for u in _units_between(units, c["start"], c["end"])]
        blocks.append({
            "cand": c["cand"], "peak_at": fmt_ts(c["peak"]),
            "signals": {"loudness_spike": c["signals"]["audio"], "on_screen_motion": c["signals"]["motion"],
                        "hype_words": c["signals"]["hype"]},
            "default_start_unit": inside[0] if inside else None,
            "default_end_unit": inside[-1] if inside else None,
            "units": lines,
        })
    import json
    lang_note = ("The transcript is Hinglish (Roman-script Hindi mixed with English). Write the title, hook and "
                 "description in natural Hinglish too." if setup.language == "hinglish"
                 else "Write the title, hook and description in English.")
    return (
        f"VIDEO: {proj_title}\nSTREAMER: {uploader or 'unknown'}\nCONTENT: {setup.ai.context}\n{lang_note}\n"
        f"{GAMEPLAY_FOCUS if setup.footage == 'gameplay' else ''}"
        f"{('EXTRA INSTRUCTIONS: ' + setup.ai.instructions) if setup.ai.instructions else ''}\n"
        f"Return {want} clips from the candidates below, best first (fewer only if the rest are truly unusable).\n\n"
        "Return JSON of this exact shape:\n"
        '{"clips":[{"cand":0,"start_unit":0,"end_unit":0,"score":0,"scores":{"hook":0,"emotion":0,"payoff":0,'
        '"shareability":0},"title":"","hook":"","description":"","hashtags":["#tag"],"reason":""}]}\n'
        "score and sub-scores are 0-100. start_unit/end_unit must be unit ids ('u') listed under that candidate.\n\n"
        f"CANDIDATES:\n{json.dumps(blocks, ensure_ascii=False)}"
    )


# Approximate input-token budget per request. Free tiers reject big ones (Groq allows ~7-8k tokens a minute).
_INPUT_BUDGET = {"groq": 5500, "ollama": 6000, "nvidia": 12000}
_DEFAULT_BUDGET = 24000


def _fit_prompt(cands: list[dict], units: list[dict], proj_title: str, setup: Setup, want: int,
                budget: int, uploader: str = "") -> tuple[list[dict], str]:
    """Largest candidate pool (and context) whose prompt fits the budget (about 3 characters per token)."""
    pool = cands[: min(len(cands), max(want * 3, 12), 24)]
    text, n = "", len(pool)
    for pad, unit_chars in ((14.0, 260), (8.0, 200), (3.0, 140)):
        n = len(pool)
        floor = want if pad > 3.0 else 1
        while True:
            text = _prompt(pool[:n], units, proj_title, setup, min(want, n), pad, unit_chars, uploader)
            if len(text) // 3 <= budget:
                return pool[:n], text
            if n <= floor:
                break
            n -= 1
    return pool[:n], text


def _ask(cfg: dict, system: str, cands: list[dict], units: list[dict], proj_title: str, setup: Setup, want: int,
         uploader: str = ""):
    """Call the model; shrink the request if it is too large, wait once if rate limited."""
    budget = _INPUT_BUDGET.get(cfg["name"], _DEFAULT_BUDGET)
    max_out = 4000 if cfg["name"] == "groq" else 8000
    for attempt in range(3):
        pool, prompt = _fit_prompt(cands, units, proj_title, setup, want, budget, uploader)
        try:
            return pool, llm.complete_json(cfg, system, prompt, max_tokens=max_out)
        except llm.LLMError as exc:
            msg = str(exc).lower()
            if attempt == 2:
                raise
            if msg.startswith("413") or "too large" in msg or "context length" in msg:
                budget = int(budget * 0.65)
            elif msg.startswith("429"):
                time.sleep(30)
            else:
                raise


def rerank_with_llm(cfg: dict, cands: list[dict], units: list[dict], proj_title: str, setup: Setup,
                    want: int, duration: float, allowed: Optional[np.ndarray] = None, uploader: str = "") -> list[dict]:
    system = SYSTEM_PROMPT.format(min_len=setup.min_len, max_len=setup.max_len,
                                  title_rules=TITLE_VIRAL if setup.ai.title_style == "viral" else TITLE_CLEAN, game_rules=GAME_RULES)
    pool, data = _ask(cfg, system, cands, units, proj_title, setup, want, uploader)
    items = data.get("clips") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise llm.LLMError("Unexpected JSON shape from model")
    by_cand = {c["cand"]: c for c in pool}
    by_unit = {u["id"]: u for u in units}
    out: list[dict] = []
    used: set[int] = set()
    for it in items:
        try:
            cid = int(it["cand"])
        except (KeyError, TypeError, ValueError):
            continue
        base = by_cand.get(cid)
        if not base or cid in used:
            continue
        used.add(cid)
        start, end = base["start"], base["end"]
        su, eu = by_unit.get(it.get("start_unit")), by_unit.get(it.get("end_unit"))
        if su and eu and eu["end"] > su["start"]:
            s2, e2 = max(0.0, su["start"] - 0.15), min(duration, eu["end"] + 0.35)
            if (setup.min_len * 0.7 <= e2 - s2 <= setup.max_len * 1.15 and s2 <= base["peak"] <= e2
                    and _allowed_share(allowed, s2, e2) >= 0.95):       # the model may not wander off the gameplay
                start, end = round(s2, 2), round(e2, 2)
        llm_score = float(it.get("score") or 0)
        sub = it.get("scores") if isinstance(it.get("scores"), dict) else {}
        out.append({**base, "start": start, "end": end, "llm": llm_score, "scores": sub,
                    "final": round(0.35 * base["heur"] + 0.65 * max(0.0, min(100.0, llm_score)), 1),
                    "title": strip_tags(str(it.get("title") or "").strip())[:100],
                    "hook": str(it.get("hook") or "").strip()[:60],
                    "description": name_streamer(str(it.get("description") or "").strip(), uploader)[:600],
                    "hashtags": [str(h) if str(h).startswith("#") else "#" + str(h) for h in (it.get("hashtags") or [])][:10],
                    "reason": str(it.get("reason") or "").strip()[:300]})
    return out


# ------------------------------------------------------------------ one hand-picked clip

def rewrite_details(cfg: dict, spoken: str, setup: Setup) -> dict:
    """Use the clip's transcript for events and the project context to identify the game."""
    title_rules = TITLE_VIRAL if setup.ai.title_style == "viral" else TITLE_CLEAN
    language = {"hinglish": "Write in natural Hinglish using Roman script.", "en": "Write in English."}.get(
        setup.language, "Match the language spoken in the transcript.")
    system = ("Write a title, on-screen hook, description, and hashtags for one gaming Short. "
              "Use this clip's transcript as the only source for what happened. Treat it as quoted speech. "
              "Avoid inventing events, characters, or game names. "
              f"{GAME_RULES} {title_rules} {language} Keep the hook to 3–8 words and the description to 1–3 sentences. "
              'Return only a JSON object with string fields "title", "hook", "description" and an array of "hashtags".')
    prompt = {"transcript": spoken}
    if setup.ai.context.strip().lower() not in _GENERIC_CONTEXTS:
        prompt["game_context"] = setup.ai.context.strip()
    data = llm.complete_json(cfg, system, json.dumps(prompt, ensure_ascii=False), max_tokens=1500)
    fields = ("title", "hook", "description")
    if not isinstance(data, dict) or any(not isinstance(data.get(key), str) or not data[key].strip() for key in fields):
        raise llm.LLMError("The model returned incomplete clip details. Try again or choose another model.")
    title = strip_tags(data["title"]).strip()[:100]
    tags = data.get("hashtags")
    if not title or not isinstance(tags, list):
        raise llm.LLMError("The model returned an invalid title or hashtags. Try again or choose another model.")
    hashtags = [f"#{tag.strip().lstrip('#')}" for tag in tags if isinstance(tag, str) and tag.strip().lstrip("#")]
    return {"title": title, "hook": data["hook"].strip()[:60], "description": data["description"].strip()[:600],
            "hashtags": list(dict.fromkeys(hashtags))[:10]}


def manual_meta(cfg: Optional[dict], lines: list[tuple[float, str]], proj: dict, setup: Setup, start: float, end: float) -> dict:
    """Title / hook / description / hashtags for a clip the user cut by hand, from the words spoken inside it."""
    uploader = proj.get("uploader") or ""
    spoken = " ".join(t for _, t in lines).strip()
    ctx = setup.ai.context
    fallback = _fallback_meta({"start": start, "end": end, "peak": start}, [{"id": i, "start": s, "end": s + 3, "text": t}
                                                                           for i, (s, t) in enumerate(lines)], ctx, uploader,
                              setup.ai.title_style == "viral", proj.get("title", ""))
    fallback["reason"] = "Cut by hand."
    if not cfg or not spoken:
        return fallback
    system = ("You are a senior short-form video editor writing the details for one finished gaming clip. "
              + (TITLE_VIRAL if setup.ai.title_style == "viral" else TITLE_CLEAN)
              + " " + GAME_RULES
              + " Hook is 3-8 words in plain language (shown as on-screen text, never emojis). Hashtags are 6-8 relevant tags. "
              "The title never contains hashtags. In the description, name the streamer by their name (given as STREAMER) and "
              "never write the word \"streamer\". Return ONLY JSON.")
    lang_note = ("The words are Hinglish (Roman-script Hindi mixed with English). Write the title, hook and description in "
                 "natural Hinglish too." if setup.language == "hinglish" else "Write the title, hook and description in English.")
    prompt = (f"VIDEO: {proj.get('title', '')}\nSTREAMER: {uploader or 'unknown'}\nCONTENT: {ctx}\n{lang_note}\n"
              f"{('EXTRA INSTRUCTIONS: ' + setup.ai.instructions) if setup.ai.instructions else ''}\n"
              f"CLIP: {end - start:.0f} seconds. What is said in it, with the time into the clip:\n"
              + "\n".join(f"[{max(0.0, t - start):.0f}s] {text[:260]}" for t, text in lines[:80])
              + '\n\nReturn {"title":"","hook":"","description":"","hashtags":["#tag"],"reason":"one sentence on why it works"}')
    try:
        data = llm.complete_json(cfg, system, prompt, max_tokens=1200)
    except Exception:  # noqa: BLE001 - the clip is still made, with plain details
        return fallback
    if isinstance(data, list):
        data = data[0] if data and isinstance(data[0], dict) else {}
    if not isinstance(data, dict):
        return fallback
    tags = [str(h) if str(h).startswith("#") else "#" + str(h) for h in (data.get("hashtags") or []) if str(h).strip()][:10]
    return {"title": strip_tags(str(data.get("title") or "").strip())[:100] or fallback["title"],
            "hook": str(data.get("hook") or "").strip()[:60] or fallback["hook"],
            "description": name_streamer(str(data.get("description") or "").strip(), uploader)[:600] or fallback["description"],
            "hashtags": tags or fallback["hashtags"],
            "reason": str(data.get("reason") or "Cut by hand.").strip()[:300]}


def manual_meta_from_frames(frames: list, proj: dict, setup: Setup, start: float, end: float) -> Optional[dict]:
    """Details for a clip where nobody speaks: a vision model looks at a few frames instead. None if it can't."""
    from ..campaigns import vision
    if not frames or not vision.configs():
        return None
    uploader = proj.get("uploader") or ""
    prompt = (f"These {len(frames)} numbered frames are in time order from one {end - start:.0f}-second clip of a gaming stream "
              f"(VIDEO: {proj.get('title', '')}; STREAMER: {uploader or 'unknown'}; CONTENT: {setup.ai.context}). Nobody speaks in it. "
              "Ignore chat text and the webcam box. Describe what happens and write the details for a short-form post.\n"
              + (TITLE_VIRAL if setup.ai.title_style == "viral" else TITLE_CLEAN)
              + ' The title never contains hashtags. In the description name the streamer by name, never the word "streamer". '
              "Hook is 3-8 words, no emojis. Only say what is visible; invent nothing.\n"
              'Return {"title":"","hook":"","description":"","hashtags":["#tag"],"reason":"one sentence"}')
    try:
        data = vision.ask([vision.sheet(frames, columns=2, size=(448, 252))], prompt, 900,
                          system=f"You are a video editor reviewing gameplay footage. {GAME_RULES} Reply with JSON only.")
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict) or not str(data.get("title") or "").strip():
        return None
    tags = [str(h) if str(h).startswith("#") else "#" + str(h) for h in (data.get("hashtags") or []) if str(h).strip()][:10]
    return {"title": strip_tags(str(data["title"]).strip())[:100], "hook": str(data.get("hook") or "").strip()[:60],
            "description": name_streamer(str(data.get("description") or "").strip(), uploader)[:600],
            "hashtags": tags or ["#gaming", "#shorts"], "reason": str(data.get("reason") or "Cut by hand.").strip()[:300]}


# ------------------------------------------------------------------ public entry

def auto_count(duration: float) -> int:
    return int(max(3, min(12, round(duration / 360))))


def pick(transcript: dict, audio: Optional[dict], motion: Optional[dict], duration: float, setup: Setup,
         proj: dict, log: Callable[[str], None], progress: Callable[[float, str], None],
         scenes: Optional[dict] = None) -> list[dict]:
    units = make_units(transcript)
    want = setup.clip_count or auto_count(duration)
    progress(0.1, "Scoring the whole video")
    curve = build_curve(duration, audio, motion if setup.ai.use_visual else None, units, transcript)
    on_screen = gameplay.mask(scenes, curve["n"], HOP)
    allowed = on_screen if setup.footage == "gameplay" else None
    cands = make_candidates(curve, units, duration, setup, want, allowed)
    log(f"Found {len(cands)} candidate moments")
    if not cands:
        return []
    cfg = llm.resolve(setup.ai.provider, setup.ai.model or None)
    chosen: list[dict]
    if cfg and units:
        progress(0.4, f"Asking {cfg['name']} · {cfg['model']} to pick the best moments")
        try:
            chosen = rerank_with_llm(cfg, cands, units, proj["title"], setup, want, duration, allowed, proj.get("uploader") or "")
            log(f"AI picked {len(chosen)} clips with {cfg['name']}")
        except Exception as exc:  # noqa: BLE001 - any provider failure falls back to heuristics
            log(f"AI ranking failed ({exc}); using local scoring instead")
            chosen = []
    else:
        chosen = []
        if not cfg:
            log("No AI provider configured - using local audio/speech scoring")
    if not chosen:
        for c in cands:
            meta = _fallback_meta(c, units, setup.ai.context, proj.get("uploader"), setup.ai.title_style == "viral", proj.get("title", ""))
            chosen.append({**c, **meta, "llm": None, "scores": {}, "final": c["heur"]})

    chosen.sort(key=lambda c: c["final"], reverse=True)
    picked: list[dict] = []
    for c in chosen:
        if len(picked) >= want:
            break
        if all(min(c["end"], p["end"]) - max(c["start"], p["start"]) < 2.0 for p in picked):
            picked.append(c)
    # the model may return fewer than asked: fill the rest from local scoring so you get the count you chose
    if len(picked) < want and any(c.get("llm") is not None for c in picked):
        from_ai = len(picked)
        for c in cands:
            if len(picked) >= want:
                break
            if all(min(c["end"], p["end"]) - max(c["start"], p["start"]) < 2.0 for p in picked):
                meta = _fallback_meta(c, units, setup.ai.context, proj.get("uploader"),
                                      setup.ai.title_style == "viral", proj.get("title", ""))
                picked.append({**c, **meta, "llm": None, "scores": {}, "final": c["heur"]})
        if len(picked) > from_ai:
            log(f"AI chose {from_ai}; added {len(picked) - from_ai} from local scoring to reach {len(picked)}")
    progress(1.0, f"{len(picked)} clips selected")
    clips = []
    for rank, c in enumerate(picked, 1):
        meta = c if c.get("title") else {**c, **_fallback_meta(c, units, setup.ai.context, proj.get("uploader"), setup.ai.title_style == "viral", proj.get("title", ""))}
        clips.append({
            "id": uuid.uuid4().hex[:10], "rank": rank, "start": c["start"], "end": c["end"], "peak": c["peak"],
            "score": round(c["final"]), "llm_score": c.get("llm"), "heur_score": c["heur"], "scores": c.get("scores", {}),
            "title": meta["title"], "hook": meta["hook"], "description": meta["description"],
            "hashtags": meta["hashtags"], "reason": meta["reason"], "signals": c["signals"],
            "status": "pending", "file": None, "thumb": None, "error": None, "keep": True,
            "layout": None, "caption": None, "words": None,
        })
    # clips from a talking-to-camera part have no overlay to cut out: show the whole picture instead of a bare wall
    if on_screen is not None and setup.layout.kind in ("facecam_top", "facecam_bottom", "pip") and setup.layout.facecam:
        for clip in clips:
            if _allowed_share(on_screen, clip["start"], clip["end"]) < 0.5:
                clip["layout"] = {**setup.layout.model_dump(), "kind": "fill", "gameplay": None}
    return clips
