"""Sonic movie fan edits, made from the movie files on this computer.

A finished edit, not a raw clip (the brief): a spoken line as the hook, then quick cuts of the same character or theme
from the same film, the film's own sound, optional on-screen text.

1. Read the film's dialogue (embedded English subtitles, or Whisper when there are none). Cached.
2. Look at frames across the film with a vision model and note which characters are on screen. Cached.
3. Per pillar: pick a spoken line with the character on screen as the hook, add cuts of that character, check every
   cut with the model (no studio logos / credits, right character), render.
"""
from __future__ import annotations

import base64
import json
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Optional

import cv2
import numpy as np

from .. import config, history, llm, media, store
from ..media import CancelToken
from ..pipeline import captions, facecam, render
from ..schemas import Setup
from . import specs, vision

CID = "sonic"
VIDEO_EXT = {".mkv", ".mp4", ".mov", ".m4v", ".avi", ".webm"}
FILMS = {1: "Sonic the Hedgehog (2020)", 2: "Sonic the Hedgehog 2 (2022)", 3: "Sonic the Hedgehog 3 (2024)"}
STEP = 8.0                       # seconds between the frames looked at
START_AT = 45.0                  # skip the studio logos at the start
CHARACTERS = ("sonic", "baby_sonic", "tails", "knuckles", "shadow", "super_sonic", "robotnik", "agent_stone", "tom", "maddie",
              "wade", "longclaw", "maria", "amy", "gun_soldier")
SUBTITLE_CODECS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
OUT_W, OUT_H, FPS = 1080, 1920, 30


# ------------------------------------------------------------------ the movie files

def movies_dir() -> Path:
    return Path(config.load_settings()["export_dir"]) / "Personalized" / "Sonic" / "Movies"


def film_number(name: str) -> Optional[int]:
    low = name.lower()
    for number, year in ((1, "2020"), (2, "2022"), (3, "2024")):
        if year in low:
            return number
    found = re.search(r"hedgehog[ ._-]*(\d)", low)
    return int(found.group(1)) if found and int(found.group(1)) in FILMS else None


def library() -> list[dict]:
    folder = movies_dir()
    files = sorted(p for p in folder.glob("*") if p.suffix.lower() in VIDEO_EXT) if folder.exists() else []
    return [{"path": str(p), "name": p.name, "film": film_number(p.name)} for p in files]


def streams(path: Path) -> dict:
    """Which English audio track and which text subtitle track to use (0-based among their own kind)."""
    import subprocess
    out = subprocess.run([media.ffprobe_bin(), "-v", "error", "-show_streams", "-of", "json", str(path)],
                         capture_output=True, text=True, creationflags=media.NO_WINDOW, check=True).stdout
    items = json.loads(out)["streams"]
    audio = [s for s in items if s.get("codec_type") == "audio"]
    subs = [s for s in items if s.get("codec_type") == "subtitle"]
    lang = lambda s: (s.get("tags") or {}).get("language", "und").lower()  # noqa: E731
    a = next((i for i, s in enumerate(audio) if lang(s) in ("eng", "en")), 0)
    english_sub = next((i for i, s in enumerate(subs) if s.get("codec_name") in SUBTITLE_CODECS and lang(s) in ("eng", "en", "und")), None)
    return {"audio": a, "audios": len(audio), "subtitle": english_sub}


def _poster(path: Path, duration: float) -> Optional[str]:
    frame = facecam.grab_frame(path, duration * 0.3, 320)
    if frame is None:
        return None
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode() if ok else None


def import_library() -> list[dict]:
    """One project per movie file, using the file where it is (never copied, never deleted). Safe to repeat."""
    known = {p.get("local_path"): p for p in store.list_projects() if p.get("local")}
    out = []
    for item in library():
        path = Path(item["path"])
        old = known.get(str(path))
        if old:
            out.append(old)
            continue
        try:
            info = media.probe(path)
        except Exception:  # noqa: BLE001 - not a readable video, leave it out
            continue
        film = item["film"]
        title = FILMS.get(film) or path.stem
        proj = store.new_project(str(path), {"title": title, "id": f"film{film or media.safe_name(path.stem, 20)}",
                                             "extractor_key": "Sonic", "duration": info["duration"]}, Setup(), False)

        def mut(p: dict) -> None:
            p.update(local=True, local_path=str(path), film=film, uploader="Local movie file", platform="Local file",
                     source={"path": str(path), **info}, setup_confirmed=True, status="downloaded", stage="setup", progress=1.0,
                     message="Movie file on this computer", thumbnail=_poster(path, info["duration"]))
        out.append(store.update(proj["id"], mut))
    return out


# ------------------------------------------------------------------ dialogue

def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>|\{[^}]*\}|\[[^\]]*\]|\([^)]*\)|[♪♫#]", " ", text)
    text = re.sub(r"^\s*[A-Z][A-Z .'-]{1,20}:\s*", "", text)
    return " ".join(text.replace("-", " ", 1).split()).strip(" -")


_TIME = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def parse_srt(raw: str) -> list[dict]:
    cues = []
    for block in re.split(r"\n\s*\n", raw.replace("\r", "")):
        lines = block.strip().split("\n")
        for i, line in enumerate(lines):
            m = _TIME.search(line)
            if not m:
                continue
            g = [int(x) for x in m.groups()]
            start, end = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000, g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
            text = _clean(" ".join(lines[i + 1:]))
            if len(re.findall(r"[A-Za-z]", text)) >= 2 and end > start:
                cues.append({"s": round(start, 2), "e": round(end, 2), "t": text})
            break
    return cues


def dialogue(proj: dict, cancel: CancelToken, log: Callable[[str], None]) -> list[dict]:
    """[{s, e, t}] spoken lines in film time."""
    cache = store.cache_dir(proj["cache_key"])
    f = cache / "dialogue.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    path = Path(proj["source"]["path"])
    pick = streams(path)
    cues: list[dict] = []
    if pick["subtitle"] is not None:
        srt = cache / "subtitles.srt"
        try:
            media.run([media.ffmpeg_bin(), "-y", "-v", "error", "-i", str(path), "-map", f"0:s:{pick['subtitle']}", "-c:s", "srt", str(srt)], cancel)
            cues = parse_srt(srt.read_text(encoding="utf-8", errors="replace"))
            log(f"Dialogue: {len(cues)} lines from the movie's English subtitles")
        except Exception as exc:  # noqa: BLE001
            log(f"The subtitles could not be read ({str(exc)[:80]}); listening to the audio instead")
    if not cues:
        from ..pipeline import transcribe
        log("No subtitles: listening to the film's English audio (once per movie, takes a few minutes)")
        wav = cache / "english_audio.wav"
        if not wav.exists():
            tmp = wav.with_suffix(".part.wav")
            media.run([media.ffmpeg_bin(), "-y", "-v", "error", "-i", str(path), "-map", f"0:a:{pick['audio']}", "-vn", "-ac", "1",
                       "-ar", "16000", "-c:a", "pcm_s16le", str(tmp)], cancel)
            tmp.replace(wav)
        s = config.load_settings()
        tr = transcribe.transcribe(wav, "en", s["whisper_model"], s["whisper_device"], None, cancel, log)
        cues = [{"s": round(x["start"], 2), "e": round(x["end"], 2), "t": " ".join(x["text"].split())} for x in tr["segments"]
                if len(re.findall(r"[A-Za-z]", x["text"])) >= 2]
        log(f"Dialogue: {len(cues)} lines heard")
    f.write_text(json.dumps(cues, ensure_ascii=False), encoding="utf-8")
    return cues


# ------------------------------------------------------------------ who is on screen

def _read_tiles(data: dict, n: int) -> dict[int, dict]:
    got: dict[int, dict] = {}
    for item in data.get("tiles", []) if isinstance(data, dict) else []:
        try:
            chars = {str(k).lower(): float(v) for k, v in (item.get("c") or {}).items() if str(k).lower() in CHARACTERS}
            got[int(item["n"])] = {"c": chars, "a": max(0, min(3, int(item.get("a") or 0))), "j": bool(item.get("j"))}
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return got


def _label_batch(frames: list[np.ndarray], size: tuple[int, int]) -> list[dict]:
    prompt = (
        f"The image is a grid of {len(frames)} numbered frames (left to right, top to bottom) from the live action movie "
        "Sonic the Hedgehog. For EACH tile list the characters clearly visible, each with its horizontal position (0 = left "
        "edge, 1 = right edge). Characters: sonic (blue hedgehog), baby_sonic (tiny young blue hedgehog), tails (small orange "
        "two-tailed fox), knuckles (big red echidna), shadow (black hedgehog with red stripes), super_sonic (golden glowing "
        "Sonic), robotnik (man with a big moustache; Jim Carrey; also his grandfather Gerald), agent_stone (bald man in a dark "
        "suit), tom (tall man, police officer), maddie (woman, his wife), wade (deputy in a police uniform), longclaw (owl "
        "warrior), maria (young girl), amy (pink hedgehog), gun_soldier (soldiers in G.U.N. military uniform).\n"
        "Count a character ONLY if it is clearly visible and recognisable (not a silhouette, a blur or a tiny background figure). "
        "Sonic is the BLUE hedgehog; shadow is the BLACK hedgehog with red stripes.\n"
        "a = action: 0 calm talking, 1 some movement, 2 chase or fight, 3 huge battle. j = true ONLY if the tile is a studio "
        "logo, title card, or rolling credits text.\n"
        'Return {"tiles":[{"n":1,"c":{"sonic":0.4},"a":2,"j":false}]}')
    got = _read_tiles(vision.ask([vision.sheet(frames, columns=3, size=size)], prompt, 2500), len(frames))
    return [got.get(n, {"c": {}, "a": 0, "j": False}) for n in range(1, len(frames) + 1)]


def characters(proj: dict, cancel: CancelToken, log: Callable[[str], None], progress: Callable[[float, str], None]) -> dict[float, dict]:
    cache = store.cache_dir(proj["cache_key"])
    f = cache / "characters.json"
    known: dict[float, dict] = {float(k): v for k, v in (json.loads(f.read_text()) if f.exists() else {}).items()}
    src = Path(proj["source"]["path"])
    duration = proj["source"]["duration"]
    times = [float(round(t, 1)) for t in np.arange(START_AT, duration - 3, STEP)]
    todo = [t for t in times if t not in known]
    if todo:
        w, h = proj["source"]["width"], proj["source"]["height"]
        size = (448, max(120, int(448 * h / w)))
        batches = [todo[i:i + 12] for i in range(0, len(todo), 12)]
        log(f"Looking at {len(todo)} frames in {len(batches)} batches (once per movie)")
        done, failed = 0, []

        def one(batch: list[float]) -> list[dict]:
            cancel.check()
            frames = [facecam.grab_frame(src, t, 448) for t in batch]
            frames = [fr if fr is not None else np.zeros((size[1], size[0], 3), np.uint8) for fr in frames]
            return _label_batch(frames, size)

        with ThreadPoolExecutor(max_workers=3) as ex:
            jobs = {ex.submit(one, b): b for b in batches}
            for job in as_completed(jobs):
                cancel.check()
                try:
                    for t, tile in zip(jobs[job], job.result()):
                        known[t] = tile
                except Exception as exc:  # noqa: BLE001
                    failed.append(str(exc))
                done += 1
                progress(0.12 + 0.4 * done / len(batches), f"Finding the characters · {done}/{len(batches)}")
                if done % 8 == 0:
                    f.write_text(json.dumps({str(k): v for k, v in known.items()}))
        f.write_text(json.dumps({str(k): v for k, v in known.items()}))
        if failed and len(failed) == len(batches):
            raise llm.LLMError(failed[0])
        if failed:
            log(f"{len(failed)} batches could not be read: {failed[0][:120]}")
    return {t: known[t] for t in times if t in known}


# ------------------------------------------------------------------ planning an edit

def _present(spec: dict, chars: dict) -> float:
    """How much of what this pillar wants is on screen in this tile (0 = none)."""
    wanted = spec["chars"]
    seen = [chars[c] for c in wanted if c in chars]
    if spec.get("all"):
        return 1.0 if len(seen) == len(wanted) else 0.0
    return 1.0 if seen else 0.0


def _focus(spec: dict, chars: dict) -> float:
    xs = [v for c, v in chars.items() if c in spec["chars"]]
    return float(np.clip(np.mean(xs), 0.2, 0.8)) if xs else 0.5


def _clusters(spec: dict, tiles: dict[float, dict]) -> list[dict]:
    hits = sorted(t for t, d in tiles.items() if not d["j"] and _present(spec, d["c"]))
    out: list[list[float]] = []
    for t in hits:
        if out and t - out[-1][-1] <= STEP * 2.6:
            out[-1].append(t)
        else:
            out.append([t])
    return [{"a": g[0], "b": g[-1], "tiles": g} for g in out]


def _usable(text: str) -> bool:
    words = text.split()
    return 3 <= len(words) <= 18 and not specs._BANNED.search(text.lower())


def hooks(spec: dict, tiles: dict[float, dict], cues: list[dict], used: list[float]) -> list[dict]:
    """Spoken lines said while the pillar's character is on screen, best first, at least a minute apart."""
    clusters = _clusters(spec, tiles)
    found = []
    for cue in cues:
        length = cue["e"] - cue["s"]
        if length < 1.0 or length > 6.5 or not _usable(cue["t"]):
            continue
        near = [t for c in clusters for t in c["tiles"] if abs(t + STEP / 2 - (cue["s"] + length / 2)) <= STEP * 0.75]
        if not near:
            continue
        action = np.mean([tiles[t]["a"] for t in near])
        score = min(12, len(cue["t"].split())) + (2 if cue["t"].rstrip().endswith(("!", "?")) else 0) + action + (1.5 if 1.8 <= length <= 4.5 else 0)
        found.append({"cue": cue, "score": float(score), "focus": _focus(spec, tiles[near[0]]["c"])})
    found.sort(key=lambda h: h["score"], reverse=True)
    picked: list[dict] = []
    for h in found:
        if all(abs(h["cue"]["s"] - x["cue"]["s"]) >= 60 for x in picked) and all(abs(h["cue"]["s"] - u) >= 45 for u in used):
            picked.append(h)
    return picked


def _snap(start: float, end: float, cues: list[dict], duration: float) -> tuple[float, float]:
    """Move a cut's edges so it doesn't begin or end in the middle of a spoken line."""
    for cue in cues:
        if cue["s"] + 0.35 < start < cue["e"] - 0.35:
            start = cue["s"] - 0.1 if start - cue["s"] <= 2.0 else cue["e"] + 0.1
        if cue["s"] + 0.35 < end < cue["e"] - 0.35:
            end = cue["e"] + 0.15 if cue["e"] - end <= 1.5 else cue["s"] - 0.05
    start = max(0.0, start)
    return round(start, 2), round(min(duration, max(end, start + 1.5)), 2)


def build_plan(spec: dict, hook: dict, tiles: dict[float, dict], cues: list[dict], length: float, duration: float,
               spent: list[tuple[float, float]]) -> list[dict]:
    """[{start, dur, focus, role}]: the dialogue hook, then cuts that build up to the most intense moment."""
    cue = hook["cue"]
    start = max(0.0, cue["s"] - 0.4)
    end = cue["e"] + 0.6
    for nxt in cues:                                      # a quick reply right after the line belongs to the hook
        if cue["e"] < nxt["s"] < end + 0.4 and nxt["e"] - start <= 6.5 and _usable(nxt["t"]):
            end = nxt["e"] + 0.5
    end = min(end, start + 6.5, duration)
    end = max(end, start + 2.2)
    plan = [{"start": round(start, 2), "dur": round(end - start, 2), "focus": hook["focus"], "role": "hook"}]
    taken = [(start - 1.0, end + 1.0)] + list(spent)
    cands = []
    for c in _clusters(spec, tiles):
        for t in c["tiles"]:
            for offset in (-1.0, 2.5):
                s = t + offset
                if s < START_AT - 5 or s + 2.5 > duration:
                    continue
                cands.append({"start": s, "action": tiles[t]["a"], "focus": _focus(spec, tiles[t]["c"]), "tile": t})
    cands.sort(key=lambda c: (-c["action"], abs(c["start"] - start)))     # strongest first, near the hook as a tie-break
    total = plan[0]["dur"]
    cuts = []
    for c in cands:
        if total >= length - 0.6 or len(cuts) >= 7:
            break
        dur = 3.2 if len(cuts) % 2 == 0 else 2.4
        dur = min(dur, length - total) if length - total >= 1.6 else length - total
        if dur < 1.5:
            break
        s, e = _snap(c["start"], c["start"] + dur, cues, duration)
        if any(s < b and e > a for a, b in taken):
            continue
        taken.append((s - 0.5, e + 0.5))
        cuts.append({"start": s, "dur": round(e - s, 2), "focus": c["focus"], "role": "cut", "action": c["action"]})
        total += e - s
    cuts.sort(key=lambda c: c["action"])                   # build up: the biggest moment lands last
    for c in cuts:
        c.pop("action", None)
    return plan + cuts


# ------------------------------------------------------------------ checking an edit

def _frame_times(plan: list[dict]) -> list[float]:
    return [seg["start"] + seg["dur"] * f for seg in plan for f in (0.3, 0.7)]


def check(proj: dict, spec: dict, plan: list[dict], ask_text: bool, cancel: CancelToken) -> dict:
    """Ask the model what is in each segment's 2 frames, and decide here whether it fits the pillar.
    {"ok": [bool per segment], "match", "text", "why"}; match/text/why only when ask_text."""
    src = Path(proj["source"]["path"])
    times = _frame_times(plan)
    with ThreadPoolExecutor(max_workers=6) as ex:
        frames = list(ex.map(lambda t: (cancel.check(), facecam.grab_frame(src, t, 800))[1], times))
    frames = [f if f is not None else np.zeros((270, 480, 3), np.uint8) for f in frames]
    w, h = proj["source"]["width"], proj["source"]["height"]
    prompt = (
        f"These are {len(frames)} numbered frames from a fan edit of the movie Sonic the Hedgehog (tiles 1-2 are segment 1, "
        "tiles 3-4 segment 2, and so on). The edit is about: " + spec["want"] + ".\n"
        "For EACH tile list in chars the characters you can CLEARLY see and recognise (large enough to see their face or body; "
        "not a silhouette, a tiny background figure or a guess). Use only these names: " + ", ".join(CHARACTERS) + ". "
        "Sonic is the BLUE hedgehog; shadow is the BLACK hedgehog with red stripes; knuckles is red; tails is orange. "
        "Set bad to a few words if the tile shows a studio logo, title card, credits text, a watermark or website name, or "
        "something scary, violent, romantic or not family friendly; otherwise leave it empty.\n"
        + ('Also return "match" 0-10 for how well tile 1-2 (the opening) show what the edit is about, "why" = one sentence about what '
           'happens, and "text" = on-screen text for the whole edit: at most 8 words, casual lowercase, only about what is visible '
           '(the character, the scene or the line), no quote of speech, nothing about other titles.\n' if ask_text else "")
        + 'Return {"tiles":[{"n":1,"chars":["sonic"],"bad":""}]' + (',"match":8,"why":"","text":""' if ask_text else "") + "}")
    data = vision.ask([vision.sheet(frames, columns=2, size=(512, max(140, int(512 * h / w))))], prompt, 2000)
    if isinstance(data, list):                       # some models answer with the bare list
        data = {"tiles": data}
    if not isinstance(data, dict):
        data = {}
    got: dict[int, tuple[set, str]] = {}
    for item in data.get("tiles", []) if isinstance(data.get("tiles"), list) else []:
        try:
            got[int(item["n"])] = ({str(c).lower() for c in item.get("chars") or []}, str(item.get("bad") or "").strip())
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    wanted = set(spec["chars"])

    def fits(chars: set) -> bool:
        return len(chars & wanted) >= (2 if spec.get("all") else 1)

    ok = []
    for k in range(len(plan)):
        tiles = [got.get(2 * k + 1), got.get(2 * k + 2)]
        ok.append(all(t is not None and not t[1] for t in tiles) and all(fits(t[0]) for t in tiles if t))
    out: dict = {"ok": ok}
    if ask_text:
        try:
            out["match"] = float(data.get("match", 0))
        except (TypeError, ValueError):
            out["match"] = 0.0
        out["why"] = str(data.get("why", ""))[:200]
        out["text"] = " ".join(str(data.get("text", "")).replace('"', "").split())[:60]
    return out


# ------------------------------------------------------------------ rendering

def render_setup(proj: dict, clip: dict) -> Setup:
    setup = Setup.model_validate(proj["setup"])
    setup.caption = setup.caption.model_copy(update={"enabled": False})
    setup.hook = setup.hook.model_copy(update={"enabled": True, "box": False, "uppercase": False, "size": 66, "pos_y": 0.1,
                                              "color": "#FFFFFF", "seconds": total_length(clip) + 1})
    return setup


def total_length(clip: dict) -> float:
    return round(sum(s["dur"] for s in clip["segments"]), 2)


def _graph(proj: dict, segments: list[dict], ass_name: Optional[str], total: float) -> str:
    sw, sh = proj["source"]["width"], proj["source"]["height"]
    cw = min(sw, int(sh * 4 / 3)) // 2 * 2                 # a 4:3 window of the movie frame, centred on the character
    parts, joined = [], ""
    for i, seg in enumerate(segments):
        cx = int(np.clip(seg["focus"] * sw - cw / 2, 0, sw - cw)) // 2 * 2
        d = seg["dur"]
        parts.append(
            f"[{i}:v:0]fps={FPS},split=2[b{i}][f{i}];"
            f"[b{i}]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,gblur=sigma=8,scale={OUT_W}:{OUT_H}:flags=bilinear,"
            f"eq=brightness=-0.15:saturation=1.1[bg{i}];"
            f"[f{i}]crop={cw}:{sh}:{cx}:0,scale={OUT_W}:-2:flags=lanczos[fg{i}];"
            f"[bg{i}][fg{i}]overlay=(W-w)/2:(H-h)/2:format=auto,setsar=1,format=yuv420p[v{i}]")
        parts.append(f"[{i}:a:{seg['audio']}]aformat=sample_rates=48000:channel_layouts=stereo,afade=t=in:st=0:d=0.04,"
                     f"afade=t=out:st={max(0.0, d - 0.08):.3f}:d=0.08[a{i}]")
        joined += f"[v{i}][a{i}]"
    parts.append(f"{joined}concat=n={len(segments)}:v=1:a=1[vc][ac]")
    video = f"[vc]fade=t=out:st={max(0.0, total - 0.3):.3f}:d=0.3"
    parts.append(video + (f",ass={ass_name}:fontsdir=fonts[vout]" if ass_name else "[vout]"))
    parts.append(f"[ac]loudnorm=I=-14:TP=-1.5:LRA=11,afade=t=out:st={max(0.0, total - 0.35):.3f}:d=0.35[aout]")
    return ";".join(parts)


def render_montage(proj: dict, clip: dict, out: Path, text: Optional[str], cancel: Optional[CancelToken] = None,
                   on_progress=None) -> None:
    """Cut the segments together into a 1080x1920 file. text=None draws no text (the live editor's clean copy)."""
    src = Path(proj["source"]["path"])
    pick = streams(src)
    segments = [{**s, "audio": pick["audio"]} for s in clip["segments"]]
    total = total_length(clip)
    setup = render_setup(proj, clip)
    name = None
    render.RENDER_DIR.mkdir(parents=True, exist_ok=True)
    if text:
        captions.stage_fonts(render.RENDER_DIR / "fonts")
        name = f"{clip['id']}_{uuid.uuid4().hex[:6]}.ass"
        (render.RENDER_DIR / name).write_text(captions.build_ass([], 0, total, setup.caption, text, setup.hook), encoding="utf-8")
    cmd = [media.ffmpeg_bin(), "-y", "-v", "error"]
    for s in segments:
        cmd += ["-ss", f"{s['start']:.3f}", "-t", f"{s['dur']:.3f}", "-i", str(src)]
    tmp = out.with_name(out.stem + ".part.mp4")
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd += ["-filter_complex", _graph(proj, segments, name, total), "-map", "[vout]", "-map", "[aout]", "-r", str(FPS),
            *media.video_encoder_args(config.load_settings()["encoder"]), "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart", "-f", "mp4", str(tmp)]
    try:
        media.run(cmd, cancel, cwd=render.RENDER_DIR, on_progress=on_progress, total=total)
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
        if name:
            (render.RENDER_DIR / name).unlink(missing_ok=True)


def clean_path(proj: dict, clip: dict) -> Path:
    import hashlib
    key = json.dumps([clip["segments"], proj["source"]["path"]], sort_keys=True)
    return store.cache_dir(proj["cache_key"]) / f"preview_{clip['id']}_{hashlib.sha1(key.encode()).hexdigest()[:8]}.mp4"


def render_clip(proj: dict, clip: dict, folder: Path, cancel: Optional[CancelToken], on_progress=None) -> dict:
    """(Re)render a finished edit with its current text; the older file goes to the history folder."""
    slug = media.safe_name(f"{clip['format']} {clip['text']}", 48).replace(" ", "_")
    out = folder / "clips" / f"{clip['rank']:02d}_{slug}.mp4"
    staging = out.with_name(out.stem + ".new.mp4")
    render_montage(proj, clip, staging, clip["text"], cancel, on_progress)
    if clip.get("file") and Path(clip["file"]).exists():
        history.archive(folder, [{**clip, "title": clip["text"]}], reason="re-render")
    out = history.place(staging, out)
    thumb = out.with_suffix(".jpg")
    try:
        render.thumbnail(out, thumb, 1.2)
    except Exception:  # noqa: BLE001
        thumb = None
    return {**clip, "file": str(out), "silent": None, "audio": "film", "song_start": None,
            "thumb": str(thumb) if thumb and thumb.exists() else None, "rendered_at": time.time()}


# ------------------------------------------------------------------ the run

def _first_text(fmt: str, clip_text: str, index: int, used: set[str]) -> str:
    bank = specs.CAMPAIGNS[CID]["text_bank"][fmt]
    for text in bank[index % len(bank):] + bank[: index % len(bank)] + ([clip_text] if clip_text else []):   # the pillar lines are always about the character; the AI line is a suggestion
        if text and text.lower() not in used and not specs.text_problem(CID, text):
            used.add(text.lower())
            return text
    return bank[index % len(bank)]


def run(proj: dict, campaign: str, formats: list[str], count: int, length: float, audio: str, cancel: CancelToken,
        log: Callable[[str], None], progress: Callable[[float, str], None]) -> dict:
    from . import run as campaign_run
    spec = specs.CAMPAIGNS[CID]
    film = proj.get("film")
    pillars = [f for f in formats if f in spec["formats"] and (film is None or film in spec["formats"][f]["films"])]
    skipped = [spec["formats"][f]["label"] for f in formats if f in spec["formats"] and f not in pillars]
    if skipped:
        log(f"Not in this movie, skipped: {', '.join(skipped)}")
    if not pillars:
        raise ValueError("None of the chosen pillars appear in this movie. Pick other pillars (for example Shadow and Amy are Sonic 3 only)")
    if not vision.configs():
        raise ValueError("Add an NVIDIA, Groq or OpenRouter key in Settings: this needs an AI that can see")
    if not Path(proj["source"]["path"]).exists():
        raise ValueError(f"The movie file is missing: {proj['source']['path']}")
    length = float(min(spec["max_len"], max(spec["min_len"], length)))
    duration = proj["source"]["duration"]

    progress(0.03, "Reading the movie's dialogue")
    cues = dialogue(proj, cancel, log)
    tiles = characters(proj, cancel, log, progress)
    seen: dict[str, int] = {}
    for d in tiles.values():
        for c in d["c"]:
            seen[c] = seen.get(c, 0) + 1
    log("Characters seen: " + ", ".join(f"{k} {v}" for k, v in sorted(seen.items(), key=lambda kv: -kv[1])[:8]))

    queues = {p: hooks(spec["formats"][p], tiles, cues, []) for p in pillars}
    for p in pillars:
        log(f"{spec['formats'][p]['label']}: {len(queues[p])} lines to open with")
    results: list[dict] = []
    taken_hooks: list[float] = []
    spent: dict[str, list[tuple[float, float]]] = {p: [] for p in pillars}
    tries = 0
    while len(results) < count and any(queues.values()) and tries < count * 4 + 4:
        for p in pillars:
            if len(results) >= count:
                break
            if not queues[p]:
                continue
            tries += 1
            cancel.check()
            hook = queues[p].pop(0)
            if any(abs(hook["cue"]["s"] - u) < 45 for u in taken_hooks):          # two edits must not open on the same line
                continue
            pspec = spec["formats"][p]
            progress(min(0.74, 0.56 + 0.03 * tries), f"Building a {pspec['label']} edit · {len(results)} ready")
            plan = build_plan(pspec, hook, tiles, cues, length, duration, spent[p])
            verdict = None
            try:
                verdict = check(proj, pspec, plan, True, cancel)
                for _ in range(2):                       # drop bad cuts, add others, check only what is new
                    if not verdict["ok"][0]:
                        break
                    keep = [s for s, ok in zip(plan, verdict["ok"]) if ok]
                    if sum(s["dur"] for s in keep) >= length - 1.5 or len(keep) == len(plan):
                        plan = keep
                        break
                    extra = [s for s in build_plan(pspec, hook, tiles, cues, length, duration, spent[p] + [(s["start"], s["start"] + s["dur"]) for s in plan])
                             if s["role"] == "cut"]
                    if not extra:
                        plan = keep
                        break
                    fresh = check(proj, pspec, extra, False, cancel)
                    plan = keep + [s for s, ok in zip(extra, fresh["ok"]) if ok]
                    verdict["ok"] = [True] * len(plan)
            except Exception as exc:  # noqa: BLE001
                log(f"{pspec['label']}: an edit could not be checked ({str(exc)[:100]})")
                continue
            span = sum(s["dur"] for s in plan)
            if not verdict["ok"][0] or verdict.get("match", 0) < 6 or span < spec["min_len"] or len(plan) < 3:
                log(f"{pspec['label']}: a line was set aside ({'hook not suitable' if not verdict['ok'][0] else 'not enough good cuts or a weak match'})")
                continue
            for s in plan:
                spent[p].append((s["start"] - 0.5, s["start"] + s["dur"] + 0.5))
            taken_hooks.append(hook["cue"]["s"])
            results.append({"pillar": p, "plan": plan, "hook": hook, "verdict": verdict, "span": span})
    if not results:
        previous = (proj.get("campaigns") or {}).get(CID, {})
        folder = campaign_run.folder_for(proj, CID)
        log("No edit passed the checks")
        return {**previous, "folder": previous.get("folder") or str(folder), "updated": time.time(),
                "note": "No edit passed the checks in this movie for the chosen pillars. Previous clips (if any) are unchanged."}

    folder = campaign_run.folder_for(proj, CID)
    previous = (proj.get("campaigns") or {}).get(CID, {})
    batches = list(previous.get("history", []))
    old = [{**c, "title": c["text"]} for c in previous.get("clips", [])]
    if old:
        batch = history.archive(folder, old, log)
        if batch:
            batches.insert(0, batch)

    used: set[str] = set()
    clips = []
    for i, r in enumerate(results):
        cancel.check()
        first = r["plan"][0]
        clip = {"id": uuid.uuid4().hex[:10], "rank": i + 1, "format": r["pillar"], "start": first["start"], "end": round(first["start"] + r["span"], 2),
                "segments": r["plan"], "score": round(r["verdict"]["match"] * 10 + r["hook"]["score"]), "why": r["verdict"]["why"],
                "ai_text": r["verdict"]["text"], "hook_line": r["hook"]["cue"]["t"], "track": {"name": "Film audio", "url": "", "file": None},
                "hashtags": specs.hashtags(CID, r["pillar"]), "audio": "film", "file": None}
        clip["text"] = _first_text(r["pillar"], clip["ai_text"], i, used)
        clip["caption"] = campaign_run.caption_for(CID, clip)
        progress(0.76 + 0.22 * i / len(results), f"Rendering {i + 1} of {len(results)}")
        clips.append(render_clip(proj, clip, folder, cancel, lambda f, i=i: progress(0.76 + 0.22 * (i + f) / len(results),
                                                                                   f"Rendering {i + 1} of {len(results)}")))
    campaign_run.write_kit(folder, proj, CID, clips)
    note = None if len(clips) >= count else f"Only {len(clips)} of {count} edits passed the checks."
    return {"folder": str(folder), "clips": clips, "history": batches, "updated": time.time(), "note": note, "formats": pillars,
            "length": length, "audio": "film"}
