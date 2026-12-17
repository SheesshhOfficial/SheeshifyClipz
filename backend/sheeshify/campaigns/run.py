"""Make a campaign's clips from a downloaded video.

1. Label frames across the gameplay with a vision model (cached per video, so a second campaign is cheap).
2. Group labels into candidate moments per format, ranked with motion / speech signals.
3. Check each shortlisted moment with 8 frames in order: does it match the brief, is it clean, what text fits.
4. Render with the brief's audio rule and on-screen text, and write a posting kit.
"""
from __future__ import annotations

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
from ..pipeline import facecam, gameplay, highlights, render, signals, transcribe
from ..schemas import LayoutCfg, Setup
from . import specs, vision
from . import songs, sonic

MAX_FRAMES = 640          # frames looked at per video in the first pass (32 requests)
HOP = signals.HOP
CHECK_BATCH = 8           # moments checked per format and round
CHECK_ROUNDS = 4


# ------------------------------------------------------------------ inputs

def _transcript(proj: dict) -> Optional[dict]:
    tr = transcribe.load(store.project_dir(proj["id"]) / "transcript.json")
    if tr:
        return tr
    found = sorted((config.CACHE / proj["cache_key"]).glob("transcript_*.json"))
    return transcribe.load(found[0]) if found else None


def _motion(proj: dict, cache: Path, cancel: CancelToken, progress) -> np.ndarray:
    f = cache / "signals_motion.json"
    if f.exists():
        data = json.loads(f.read_text())
    else:
        progress(0.1, "Measuring on-screen movement (once per video)")
        data = signals.video_motion(Path(proj["source"]["path"]), proj["source"]["duration"], 2.0, None, cancel)
        f.write_text(json.dumps(data))
    return np.array(data.get("m") or [0.0], dtype=np.float32)


def _grab(src: Path, times: list[float], width: int, cancel: CancelToken) -> list[Optional[np.ndarray]]:
    def one(t):
        cancel.check()
        return facecam.grab_frame(src, t, width)
    with ThreadPoolExecutor(max_workers=6) as ex:
        return list(ex.map(one, times))


def _dark(frame: np.ndarray) -> bool:
    return float(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).mean()) < 105


# ------------------------------------------------------------------ pass 1: labels

def label_video(proj: dict, on_screen: Optional[np.ndarray], dark_only: bool, cancel: CancelToken,
                log, progress) -> tuple[dict[float, str], float]:
    """{time: scene} over the gameplay, plus the sampling step. Labels are cached and reused."""
    cache = config.CACHE / proj["cache_key"]
    duration = proj["source"]["duration"]
    grid = np.arange(4.0, max(5.0, duration - 4.0), 2.0)
    if on_screen is not None:
        grid = np.array([t for t in grid if on_screen[min(len(on_screen) - 1, int(t / HOP))]])
    if not len(grid):
        return {}, 6.0
    step = max(6.0, len(grid) * 2.0 / MAX_FRAMES)
    times, last = [], -1e9
    for t in grid:
        if t - last >= step - 0.01:
            times.append(float(round(t, 1)))
            last = t
    f = cache / "vision_labels.json"
    known: dict[float, str] = {float(k): v for k, v in (json.loads(f.read_text()) if f.exists() else {}).items()}
    todo = [t for t in times if t not in known]
    if todo:
        progress(0.12, f"Grabbing {len(todo)} frames")
        frames = _grab(Path(proj["source"]["path"]), todo, 384, cancel)
        pairs = []
        for t, img in zip(todo, frames):
            if img is None:
                continue
            if dark_only and not _dark(img):
                known.setdefault(t, "")          # daylight: not wanted here, but ask again for other formats
                continue
            pairs.append((t, img))
        batches = [pairs[i:i + 20] for i in range(0, len(pairs), 20)]
        log(f"Looking at {len(pairs)} frames in {len(batches)} batches")
        done, failed = 0, []
        with ThreadPoolExecutor(max_workers=3) as ex:
            jobs = {ex.submit(vision.label, [img for _, img in b]): b for b in batches}
            for job in as_completed(jobs):
                cancel.check()
                try:
                    for (t, _), scene in zip(jobs[job], job.result()):
                        known[t] = scene
                except Exception as exc:  # noqa: BLE001
                    failed.append(str(exc))
                done += 1
                progress(0.15 + 0.4 * done / max(1, len(batches)), f"Looking for scenes · {done}/{len(batches)}")
        if failed and len(failed) == len(batches):
            raise llm.LLMError(failed[0])
        if failed:
            log(f"{len(failed)} batches could not be read: {failed[0][:120]}")
        f.write_text(json.dumps({str(k): v for k, v in known.items() if v}))
    return {t: known[t] for t in times if known.get(t)}, step


# ------------------------------------------------------------------ pass 2: candidates

def _words_between(tr: Optional[dict], a: float, b: float) -> int:
    if not tr:
        return -1
    return sum(1 for s in tr["segments"] if s["end"] > a and s["start"] < b for w in s["words"] if w["end"] > a and w["start"] < b)


def _text_between(tr: Optional[dict], a: float, b: float) -> str:
    if not tr:
        return ""
    return " ".join(s["text"] for s in tr["segments"] if s["end"] > a and s["start"] < b)[:500]


def candidates(fmt: str, spec: dict, labels: dict[float, str], step: float, motion: np.ndarray,
               tr: Optional[dict], length: float, duration: float, on_screen: Optional[np.ndarray]) -> list[dict]:
    wanted = set(spec["labels"])
    hits = sorted(t for t, s in labels.items() if s in wanted)
    clusters: list[list[float]] = []
    for t in hits:
        if clusters and t - clusters[-1][-1] <= step * 2.1:
            clusters[-1].append(t)
        else:
            clusters.append([t])
    top = float(np.percentile(motion, 97)) + 1e-6
    out = []

    def move(a: float, b: float) -> float:
        part = motion[int(a / HOP): max(int(a / HOP) + 1, int(b / HOP))]
        return min(1.0, float(part.mean()) / top) if len(part) else 0.0

    for group in clusters:
        # long stretches give several moments
        for chunk in range(0, len(group), max(1, int(length * 2 // step))):
            part = group[chunk: chunk + max(1, int(length * 2 // step))]
            best = max(part, key=lambda t: move(t - 1, t + 3))
            start = max(0.0, best - 1.5)                       # open on the strongest moment
            end = min(duration, start + length)
            if on_screen is not None:
                inside = on_screen[int(start / HOP): int(end / HOP)]
                if len(inside) and inside.mean() < 0.98:
                    continue
            if spec.get("needs_silence"):
                if _words_between(tr, start, end) != 0:
                    continue
            score = min(1.0, len(part) * step / length) * 0.45 + move(start, end) * (0.55 if spec.get("high_motion") else 0.25)
            if spec.get("reactions"):
                score += min(0.4, 0.12 * len(highlights._HYPE_RE.findall(_text_between(tr, start - 4, end + 4))))
            out.append({"format": fmt, "start": round(start, 2), "end": round(end, 2), "rough": round(score, 3)})
    out.sort(key=lambda c: c["rough"], reverse=True)
    return out


# ------------------------------------------------------------------ safety (both briefs: instant reject)

def venue_is_adult(proj: dict, start: float, end: float, cancel: CancelToken) -> tuple[bool, str]:
    """Is the place around this moment a strip club / adult venue? One short clip can look innocent while the
    venue is not, so look 90 s either side, ask two different models and believe either "yes". No answer = unsafe."""
    duration = proj["source"]["duration"]
    times = np.linspace(max(0.0, start - 90), min(duration - 1, end + 90), 16)
    frames = [f for f in _grab(Path(proj["source"]["path"]), [float(t) for t in times], 640, cancel) if f is not None]
    prompt = ("These 16 frames are in time order around one moment of a GTA 6 stream (ignore the small webcam box and chat). "
              "Does any of them show a strip club or adult venue: stripper poles or stages, dancers in underwear, thongs or "
              "topless, erotic or lap dancing, men throwing cash at dancers, private dance rooms, a 'make it rain' sign? "
              'Be strict: if unsure answer true. Return {"adult_venue":true,"evidence":"what and in which frame"}')
    answered = 0
    for cfg in vision.configs()[:2]:
        try:
            data = vision.ask([vision.sheet(frames, size=(480, 270))], prompt, 600, only=cfg)
        except Exception:  # noqa: BLE001
            continue
        answered += 1
        if data.get("adult_venue") is not False:
            return True, str(data.get("evidence", ""))[:200]
    return (answered == 0), ("could not be checked" if answered == 0 else "")


def bad_frames(proj: dict, start: float, end: float, cancel: CancelToken, scenes: Optional[dict] = None) -> str:
    """Frame-by-frame check inside the clip itself. Returns what was wrong, or "" when clean."""
    if scenes and scenes.get("template"):
        # exact check every half second: a webcam shot or transition with the game gone, however brief
        dense = [float(t) for t in np.arange(start + 0.05, end, 0.5)]
        shots = [f for f in _grab(Path(proj["source"]["path"]), dense, 640, cancel) if f is not None]
        if gameplay.overlay_missing(scenes, shots):
            return "game not on screen for part of it"
    times = [start + (end - start) * (i + 0.5) / 16 for i in range(16)]
    frames = [f for f in _grab(Path(proj["source"]["path"]), times, 640, cancel) if f is not None]
    data = vision.ask([vision.sheet(frames, size=(480, 270))],
                      "16 frames in time order from a short GTA 6 clip (ignore the small webcam box, chat text and the little "
                      "minimap in a corner - those are normal and never count). List every tile that shows any of: a FULL-SCREEN map, pause or settings menu, loading or save screen, phone or radio wheel filling "
                      "the screen, a full-screen webcam, erotic dancing or a stripper, people in underwear, nudity, a shower, "
                      'blood or a dead body, a gun being aimed or fired, a weapon shop or weapon selection, a violent beating, '
                      'someone jumping from a roof or any self-harm, drug use. Return {"bad":[{"n":3,"what":"map"}]} or {"bad":[]}', 800)
    bad = data.get("bad")
    if bad is None:
        return "could not be checked"
    return ", ".join(sorted({str(b.get("what", "unsuitable")) if isinstance(b, dict) else "unsuitable" for b in bad}))


# ------------------------------------------------------------------ pass 3: verify

def verify(campaign: str, spec: dict, cand: dict, proj: dict, tr: Optional[dict], cancel: CancelToken,
           box: Optional[dict], scenes: Optional[dict] = None) -> Optional[dict]:
    length = cand["end"] - cand["start"]
    times = [cand["start"] + length * (i + 0.5) / 8 for i in range(8)]
    vibing = spec.get("needs_silence")
    frames = [f for f in _grab(Path(proj["source"]["path"]), times, 1280 if vibing else 512, cancel) if f is not None]
    if len(frames) < 6:
        return None
    if vibing:
        crops = []
        for f in frames:
            h, w = f.shape[:2]
            crops.append(f[int(box["y"] * h): int((box["y"] + box["h"]) * h), int(box["x"] * w): int((box["x"] + box["w"]) * w)])
        data = vision.ask([vision.sheet(crops, size=(448, 252))],
                          f"8 webcam frames in time order over {length:.0f} seconds of a streamer. Is the person clearly dancing "
                          "or vibing to music (head bobbing, body moving in rhythm), and NOT talking to anyone?\n"
                          'Return {"match":0-10,"talking":false,"nsfw_or_gore":false,"reason":"","text":"on-screen text, max 8 '
                          'words, casual, about the streamer vibing; do not mention songs, music or radio"}', 700)
        if data.get("talking"):
            return None
    else:
        spoken = _text_between(tr, cand["start"], cand["end"])
        data = vision.ask([vision.sheet(frames, size=(448, 252))],
                          f"8 frames in time order from a {length:.0f}-second GTA 6 clip (ignore the small webcam box and chat).\n"
                          f"The campaign wants: {spec['want']}.\n"
                          f"{('Words heard during it: ' + spoken) if spoken else ''}\n"
                          "Judge strictly. match = how well the clip as a whole shows what is wanted (10 = perfect example, "
                          "4 = barely). Full-screen maps, menus, loading screens and strip clubs never match "
                          "(a small corner minimap is normal).\n"
                          "start_frame = number of the first frame where the wanted action is already clearly on screen "
                          "(not sky, walls, a camera swing or an intro).\n"
                          'Return {"match":0-10,"start_frame":1,"menu_or_map":false,"nsfw_or_gore":false,"reason":"what happens",'
                          '"text":"on-screen text, max 8 words, casual lowercase social-media voice, true to what is visible; '
                          'do not mention songs, music or radio, numbers on cars or signs, and do not quote speech"}\n'
                          f"Write the text in the same style as these: {'; '.join(specs.CAMPAIGNS[campaign]['text_bank'][cand['format']][:4])}", 700)
    try:
        match = float(data.get("match", 0))
    except (TypeError, ValueError):
        return None
    if match < 6 or data.get("menu_or_map") or data.get("nsfw_or_gore"):
        return None
    # open on the action: both briefs want the strongest moment first
    try:
        first = int(data.get("start_frame") or 1)
    except (TypeError, ValueError):
        first = 1
    if 2 <= first <= len(times):
        start = max(0.0, times[first - 1] - 0.6)
        if start + length <= proj["source"]["duration"]:
            cand["start"], cand["end"] = round(start, 2), round(start + length, 2)
    problem = bad_frames(proj, cand["start"], cand["end"], cancel, scenes)
    if problem:
        cand["rejected"] = problem
        return None
    if cand["format"] in ("club", "streamer_vibing", "npc"):
        adult, evidence = venue_is_adult(proj, cand["start"], cand["end"], cancel)
        if adult:
            cand["rejected"] = f"adult venue: {evidence}"
            return None
    return {**cand, "match": match, "score": round(match * 10 + cand["rough"] * 10), "why": str(data.get("reason", ""))[:200],
            "ai_text": str(data.get("text", "")).strip().strip('"')[:60]}


# ------------------------------------------------------------------ choose, word, render

def select(found: dict[str, list[dict]], count: int) -> list[dict]:
    """Round-robin over the formats, best first, never two clips from the same stretch."""
    queues = {f: sorted(v, key=lambda c: c["score"], reverse=True) for f, v in found.items()}
    picked: list[dict] = []
    while len(picked) < count and any(queues.values()):
        for fmt in list(queues):
            while queues[fmt]:
                c = queues[fmt].pop(0)
                # posts must differ: keep picks at least a minute apart
                if all(abs(c["start"] - p["start"]) >= 60 for p in picked):
                    picked.append(c)
                    break
            if len(picked) >= count:
                break
    return picked


def choose_text(campaign: str, clip: dict, index: int, used: set[str]) -> str:
    bank = specs.CAMPAIGNS[campaign]["text_bank"][clip["format"]]
    own = clip.get("ai_text", "")
    options = ([own] if own else []) + bank[index % len(bank):] + bank[: index % len(bank)]
    if campaign == "djtunez" and index % 2:          # alternate between the brief's lines and lines about the footage
        options = bank[index % len(bank):] + bank[: index % len(bank)] + ([own] if own else [])
    for text in options:
        if text and text.lower() not in used and not specs.text_problem(campaign, text):
            used.add(text.lower())
            return text
    return bank[index % len(bank)]


def next_tracks(campaign: str, n: int) -> list[dict]:
    """Rotate tracks across every run so posts stay spread over all of them."""
    f = config.DATA / "campaign_state.json"
    try:
        state = json.loads(f.read_text())
    except (OSError, ValueError):
        state = {}
    tracks = specs.CAMPAIGNS[campaign]["tracks"]
    first = state.get(campaign, 0)
    state[campaign] = first + n
    f.write_text(json.dumps(state))
    return [tracks[(first + i) % len(tracks)] for i in range(n)]


def caption_for(campaign: str, clip: dict) -> str:
    spec = specs.CAMPAIGNS[campaign]
    return spec["caption"].format(text=clip["text"], track=clip["track"]["name"], tags=" ".join(clip["hashtags"]))


def render_setup(proj: dict, campaign: str, clip: dict, audio: str) -> Setup:
    if specs.CAMPAIGNS[campaign].get("builder") == "montage":
        return sonic.render_setup(proj, clip)
    setup = Setup.model_validate(proj["setup"])
    spec = specs.CAMPAIGNS[campaign]["formats"][clip["format"]]
    box = setup.layout.facecam
    layout_cfg = (LayoutCfg(kind="facecam_top", facecam=box, facecam_share=0.34) if spec["layout"] == "facecam_top"
                  else LayoutCfg(kind="fill"))
    setup.layout = layout_cfg
    setup.caption = setup.caption.model_copy(update={"enabled": False})
    setup.hook = setup.hook.model_copy(update={"enabled": True, "box": False, "uppercase": False, "size": 66,
                                              "pos_y": 0.16, "color": "#FFFFFF", "seconds": clip["end"] - clip["start"] + 1})
    # with a song the stream is muted here and the song is laid over afterwards
    setup.extras = setup.extras.model_copy(update={"audio": "mute" if audio == "song" else audio, "progress_bar": False, "loudnorm": False,
                                                  "punch_zoom": False, "thumbnail": True})
    setup.overlays = []
    return setup


def render_clip(proj: dict, campaign: str, clip: dict, folder: Path, audio: str, cancel: Optional[CancelToken],
                on_progress=None) -> dict:
    if specs.CAMPAIGNS[campaign].get("builder") == "montage":
        return sonic.render_clip(proj, clip, folder, cancel, on_progress)
    setup = render_setup(proj, campaign, clip, audio)
    slug = media.safe_name(f"{clip['format']} {clip['text']}", 48).replace(" ", "_")
    out = folder / "clips" / f"{clip['rank']:02d}_{slug}.mp4"
    staging = out.with_name(out.stem + ".new.mp4")
    render.render_clip(Path(proj["source"]["path"]), proj["source"],
                       {"id": clip["id"], "start": clip["start"], "end": clip["end"], "hook": clip["text"], "words": [],
                        "layout": setup.layout.model_dump(), "caption": setup.caption.model_dump()},
                       setup, {"segments": []}, staging, config.load_settings()["encoder"], on_progress, cancel)
    song_start, mixed = clip.get("song_start"), None
    if audio == "song":
        track = clip["track"]
        song = songs.ensure(track)
        length = clip["end"] - clip["start"]
        if song_start is None:
            song_start = songs.default_start(track)
        if song_start is None:
            song_start = songs.best_start(song, length)
        song_start = max(0.0, min(float(song_start), songs.duration(song) - length))
        mixed = out.with_name(out.stem + ".song.mp4")
        songs.mix(staging, song, song_start, length, mixed, cancel)
    old = {**clip, "title": clip["text"]}
    if clip.get("file") and Path(clip["file"]).exists():
        history.archive(folder, [old], reason="re-render")
    silent = None
    if mixed:
        # keep both: the one with the song, and the silent one to post with the official sound
        silent = history.place(staging, out.with_name(out.stem + "_silent.mp4"))
        out = history.place(mixed, out)
    else:
        out = history.place(staging, out)
    thumb = out.with_suffix(".jpg")
    try:
        render.thumbnail(out, thumb, 1.0)
    except Exception:  # noqa: BLE001
        thumb = None
    return {**clip, "file": str(out), "silent": str(silent) if silent else None, "audio": audio, "song_start": song_start,
            "thumb": str(thumb) if thumb and thumb.exists() else None, "rendered_at": time.time()}


def folder_for(proj: dict, campaign: str) -> Path:
    if specs.CAMPAIGNS[campaign].get("builder") == "montage":      # next to the Movies folder: Personalized/Sonic/Edits/<film>
        return Path(config.load_settings()["export_dir"]) / "Personalized" / "Sonic" / "Edits" / media.safe_name(proj["title"], 60)
    vid = proj.get("video_id")
    name = media.safe_name(proj["title"], 60) + (f" [{vid}]" if vid else "")
    return Path(config.load_settings()["export_dir"]) / "Personalized" / media.safe_name(specs.CAMPAIGNS[campaign]["name"]) / name


def write_kit(folder: Path, proj: dict, campaign: str, clips: list[dict]) -> None:
    spec = specs.CAMPAIGNS[campaign]
    lines = [f"# {spec['name']} · {spec['release']} · {spec['platform']}", "", f"Source video: {proj['title']} ({proj['url']})", ""]
    lines += [f"> Check: {w}" for w in spec["warnings"]] + [""]
    lines += ["## Before every post"] + [f"- [ ] {r}" for r in spec["rules"]] + [""]
    for c in clips:
        post = Path(c.get("silent") or c["file"]).name
        sound = (f"- Add sound: **{c['track']['name']}** ({c['track']['url']})" if spec["tracks"] else f"- Sound: {spec['post_note']}")
        origin = (f"- {len(c['segments'])} cuts from {media.fmt_ts(c['start'])} in the movie, opening line: “{c.get('hook_line', '')}”, "
                  f"{c['end'] - c['start']:.0f}s" if c.get("segments") else
                  f"- From {media.fmt_ts(c['start'])} in the stream, {c['end'] - c['start']:.0f}s")
        lines += [f"## {c['rank']}. {Path(c['file']).name}", f"- **Upload this file:** {post}", f"- Format: {spec['formats'][c['format']]['label']}",
                  sound, f"- On-screen text: {c['text']}", origin, "", "```", caption_for(campaign, c), "```", ""]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "POST_KIT.md").write_text("\n".join(lines), encoding="utf-8")


# ------------------------------------------------------------------ the run

def run(proj: dict, campaign: str, formats: list[str], count: int, length: float, audio: str,
        cancel: CancelToken, log: Callable[[str], None], progress: Callable[[float, str], None]) -> dict:
    spec = specs.CAMPAIGNS[campaign]
    formats = [f for f in formats if f in spec["formats"]] or list(spec["formats"])
    audio = audio if audio in spec["audio_choices"] else spec["audio"]
    if spec.get("builder") == "montage":
        return sonic.run(proj, campaign, formats, count, length, audio, cancel, log, progress)
    length = float(min(spec["max_len"], max(spec["min_len"], length)))
    source = proj["source"]
    src = Path(source["path"])
    cache = store.cache_dir(proj["cache_key"])
    setup = Setup.model_validate(proj["setup"])
    box = setup.layout.facecam.model_dump() if setup.layout.facecam else None

    if box is None:
        for f in [f for f in formats if spec["formats"][f]["layout"] == "facecam_top"]:
            formats.remove(f)
            log(f"{spec['formats'][f]['label']} skipped: this video has no facecam box (draw it in Setup)")
    if not formats:
        raise ValueError("Nothing to make: draw the facecam box in this video's Setup, or choose another format")
    if not vision.configs():
        raise ValueError("Add an NVIDIA, Groq or OpenRouter key in Settings: this needs an AI that can see")

    progress(0.02, "Finding the gameplay parts")
    scenes = gameplay.cached_scan(cache, source, box, cancel, lambda f: progress(0.02 + 0.06 * f, "Finding the gameplay parts"))
    on_screen = gameplay.mask(scenes, int(source["duration"] / HOP) + 1, HOP)
    motion = _motion(proj, cache, cancel, progress)
    tr = _transcript(proj)
    if tr is None and any(spec["formats"][f].get("needs_silence") for f in formats):
        progress(0.1, "Transcribing (needed to skip moments where the streamer talks)")
        wav = media.extract_audio(src, cache / media.AUDIO_CACHE_NAME, cancel)
        s = config.load_settings()
        tr = transcribe.transcribe(wav, setup.language, s["whisper_model"], s["whisper_device"], None, cancel, log)
        transcribe.save(tr, store.project_dir(proj["id"]) / "transcript.json")

    dark_only = all(spec["formats"][f].get("dark_only") for f in formats)
    labels, step = label_video(proj, on_screen, dark_only, cancel, log, progress)
    counts: dict[str, int] = {}
    for s_ in labels.values():
        counts[s_] = counts.get(s_, 0) + 1
    log("Scenes seen: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:8]))

    per_format = max(2, -(-count // len(formats)))
    found: dict[str, list[dict]] = {f: [] for f in formats}
    pools: dict[str, list[dict]] = {}
    for f in formats:
        pools[f] = candidates(f, spec["formats"][f], labels, step, motion, tr, length, source["duration"], on_screen)
        log(f"{spec['formats'][f]['label']}: {len(pools[f])} possible moments")

    # check the best ones first, in rounds, until each format has enough or its budget is used up
    checked: list[dict] = []
    done = 0
    for round_ in range(CHECK_ROUNDS):
        batch = []
        for f in formats:
            if len(found[f]) < per_format:
                batch += pools[f][round_ * CHECK_BATCH: (round_ + 1) * CHECK_BATCH]
        if not batch or sum(len(v) for v in found.values()) >= count * 2:
            break
        with ThreadPoolExecutor(max_workers=3) as ex:
            jobs = {ex.submit(verify, campaign, spec["formats"][c["format"]], c, proj, tr, cancel, box, scenes): c for c in batch}
            for job in as_completed(jobs):
                cancel.check()
                done += 1
                progress(min(0.75, 0.6 + 0.005 * done), f"Checking moments against the brief · {done} checked, "
                                                       f"{sum(len(v) for v in found.values())} passed")
                try:
                    ok = job.result()
                    if ok:
                        found[ok["format"]].append(ok)
                except Exception as exc:  # noqa: BLE001
                    log(f"A moment could not be checked: {str(exc)[:100]}")
        checked += batch
        if len(select(found, count)) >= count:
            break
    shortlist = checked
    for f in formats:
        log(f"{spec['formats'][f]['label']}: {len(found[f])} passed the check")
    unsafe = [c["rejected"] for c in shortlist if c.get("rejected")]
    if unsafe:
        log(f"Rejected for safety or menus: {len(unsafe)} (for example: {unsafe[0][:110]})")
    picked = select(found, count)

    folder = folder_for(proj, campaign)
    previous = (proj.get("campaigns") or {}).get(campaign, {})
    if not picked:
        log("No moment in this video matches the brief well enough")
        return {**previous, "folder": previous.get("folder") or str(folder), "updated": time.time(),
                "note": "No moment matched the brief in this video. Previous clips (if any) are unchanged."}

    batches = list(previous.get("history", []))
    old = [{**c, "title": c["text"]} for c in previous.get("clips", [])]
    if old:
        batch = history.archive(folder, old, log)
        if batch:
            batches.insert(0, batch)

    used: set[str] = set()
    tracks = next_tracks(campaign, len(picked))
    clips = []
    for i, c in enumerate(picked):
        cancel.check()
        clip = {"id": uuid.uuid4().hex[:10], "rank": i + 1, "format": c["format"], "start": c["start"], "end": c["end"],
                "score": c["score"], "why": c["why"], "ai_text": c["ai_text"], "track": tracks[i],
                "hashtags": specs.hashtags(campaign, c["format"]), "audio": audio, "file": None}
        clip["text"] = choose_text(campaign, clip, i, used)
        clip["caption"] = caption_for(campaign, clip)
        progress(0.76 + 0.23 * i / len(picked), f"Rendering {i + 1} of {len(picked)}")
        clips.append(render_clip(proj, campaign, clip, folder, audio, cancel,
                                 lambda f, i=i: progress(0.76 + 0.23 * (i + f) / len(picked), f"Rendering {i + 1} of {len(picked)}")))
    write_kit(folder, proj, campaign, clips)
    note = None if len(clips) >= count else f"Only {len(clips)} of {count} moments matched the brief well enough."
    return {"folder": str(folder), "clips": clips, "history": batches, "updated": time.time(), "note": note,
            "formats": formats, "length": length, "audio": audio}
