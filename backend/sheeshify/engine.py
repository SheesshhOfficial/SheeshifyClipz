"""Job engine: runs the pipeline stages for each project on one worker thread (the GPU is shared)."""
from __future__ import annotations

import json
import queue
import re
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Optional

from . import config, media, store
from .media import CancelToken, Cancelled
from .pipeline import download, facecam, highlights, render, signals, transcribe
from .schemas import Setup

# overall progress ranges per stage
RANGES = {
    "download": (0.00, 0.30), "prepare": (0.30, 0.34), "transcribe": (0.34, 0.62),
    "rank": (0.62, 0.70), "render": (0.70, 0.97), "package": (0.97, 1.0),
}
STATUS_LABEL = {
    "download": "downloading", "prepare": "preparing", "transcribe": "transcribing",
    "rank": "ranking", "render": "rendering", "package": "packaging",
}


def _taken_by_other(root: Path, pid: str) -> bool:
    """True when `root` already holds another project's export (or any unknown, non-empty folder)."""
    if not root.exists():
        return False
    marker = root / ".sheeshify_project"
    if marker.exists():
        return marker.read_text(encoding="utf-8", errors="ignore").strip() != pid
    return any(root.iterdir())


class Engine:
    def __init__(self) -> None:
        self.q: "queue.Queue[tuple[str, str, dict]]" = queue.Queue()
        self.cancels: dict[str, CancelToken] = {}
        self.active: Optional[str] = None
        self._last_write: dict[str, float] = {}
        self.thread = threading.Thread(target=self._loop, name="engine", daemon=True)
        self.thread.start()

    # ---------------------------------------------------------------- public
    def submit(self, pid: str, action: str = "run", **kw: Any) -> None:
        def mut(p: dict) -> None:
            if p["status"] in ("error", "cancelled", "done", "awaiting_setup"):
                p["status"], p["error"] = "queued", None
            p["message"] = "Waiting in queue"
        store.update(pid, mut)
        self.q.put((pid, action, kw))

    def cancel(self, pid: str) -> None:
        tok = self.cancels.get(pid)
        if tok:
            tok.cancel()

    def is_busy(self, pid: str) -> bool:
        return self.active == pid or any(item[0] == pid for item in list(self.q.queue))

    def resume_pending(self) -> None:
        """After an app restart: re-queue projects that were mid-flight."""
        for p in store.list_projects():
            if p["status"] in ("queued", "downloading", "preparing", "transcribing", "ranking", "rendering", "packaging"):
                self.submit(p["id"], "run")

    # ---------------------------------------------------------------- loop
    def _loop(self) -> None:
        while True:
            pid, action, kw = self.q.get()
            tok = CancelToken()
            self.cancels[pid] = tok
            self.active = pid
            try:
                if store.load(pid) is None:
                    continue
                self._execute(pid, action, kw, tok)
            except Cancelled:
                store.update(pid, lambda p: p.update(status="cancelled", message="Cancelled", error=None))
            except Exception as exc:  # noqa: BLE001
                tb = traceback.format_exc()
                (config.DATA / "last_error.log").write_text(tb, encoding="utf-8")
                msg = str(exc) or exc.__class__.__name__
                self._log(pid, f"ERROR: {msg}")
                store.update(pid, lambda p: p.update(status="error", error=msg[:800], message="Failed"))
            finally:
                self.active = None
                self.cancels.pop(pid, None)

    # ---------------------------------------------------------------- helpers
    def _log(self, pid: str, msg: str) -> None:
        def mut(p: dict) -> None:
            p["log"].append({"t": time.time(), "msg": msg})
            del p["log"][:-150]
        try:
            store.update(pid, mut)
        except KeyError:
            pass

    def _set(self, pid: str, stage: str, frac: float, msg: str, force: bool = False) -> None:
        lo, hi = RANGES[stage]
        now = time.time()
        if not force and now - self._last_write.get(pid, 0) < 0.4:
            return
        self._last_write[pid] = now

        def mut(p: dict) -> None:
            p["status"], p["stage"] = STATUS_LABEL[stage], stage
            p["progress"] = round(lo + (hi - lo) * max(0.0, min(1.0, frac)), 4)
            p["message"] = msg
        store.update(pid, mut)

    def _stage_cb(self, pid: str, stage: str):
        return lambda frac, msg="": self._set(pid, stage, frac, msg)

    # ---------------------------------------------------------------- run
    def _execute(self, pid: str, action: str, kw: dict, tok: CancelToken) -> None:
        proj = store.load(pid)
        assert proj
        settings = config.load_settings()
        setup = Setup.model_validate(proj["setup"])
        cache = store.cache_dir(proj["cache_key"])

        if action == "run":
            src = self._ensure_source(pid, proj, settings, cache, tok)
            proj = store.load(pid)
            self._prepare(pid, proj, setup, src, cache, tok)
            proj = store.load(pid)
            setup = Setup.model_validate(proj["setup"])
            tr, audio, motion = self._analyse(pid, proj, setup, src, cache, tok)
            proj = store.load(pid)
            setup = Setup.model_validate(proj["setup"])
            if setup.review_setup and not proj["setup_confirmed"]:
                store.update(pid, lambda p: p.update(
                    status="awaiting_setup", stage="setup", progress=RANGES["transcribe"][1],
                    message="Transcript ready. Confirm your setup to find clips"))
                return
            self._rank(pid, proj, setup, tr, audio, motion, tok)
        elif action == "rerank":
            src = self._ensure_source(pid, proj, settings, cache, tok)
            proj = store.load(pid)
            tr, audio, motion = self._analyse(pid, proj, setup, src, cache, tok)
            proj = store.load(pid)
            setup = Setup.model_validate(proj["setup"])
            self._rank(pid, proj, setup, tr, audio, motion, tok)
        elif action == "render":
            self._ensure_source(pid, proj, settings, cache, tok)
        proj = store.load(pid)
        self._render_pending(pid, proj, tok, kw.get("clip_ids"), force=bool(kw.get("force")))
        proj = store.load(pid)
        self._package(pid, proj)
        store.update(pid, lambda p: p.update(status="done", stage="done", progress=1.0, message="All clips ready"))

    # ---- stage 1: source
    def _ensure_source(self, pid: str, proj: dict, settings: dict, cache: Path, tok: CancelToken) -> Path:
        info = proj.get("source")
        if info and Path(info["path"]).exists():
            return Path(info["path"])
        self._set(pid, "download", 0.0, "Starting download", force=True)
        live_secs = None
        if proj.get("live_status") == "is_live":
            live_secs = int(proj.get("live_minutes") or 10) * 60
            self._log(pid, f"Live stream detected: recording {live_secs // 60} minutes")
        path = download.download(proj["url"], cache, settings["max_download_height"],
                                 self._stage_cb(pid, "download"), tok, live_seconds=live_secs)
        pi = media.probe(path)
        self._log(pid, f"Source: {pi['width']}x{pi['height']} @ {pi['fps']:g}fps, {media.fmt_ts(pi['duration'])}, {pi['vcodec']}")

        def mut(p: dict) -> None:
            p["source"] = {"path": str(path), **pi}
            p["duration"] = pi["duration"]
        store.update(pid, mut)
        return path

    # ---- stage 2: preview frames + facecam
    def _prepare(self, pid: str, proj: dict, setup: Setup, src: Path, cache: Path, tok: CancelToken) -> None:
        frames_dir = cache / "frames"
        if frames_dir.exists() and any(frames_dir.glob("frame_*.jpg")) and proj.get("prepared"):
            return
        self._set(pid, "prepare", 0.1, "Grabbing preview frames", force=True)
        duration = proj["source"]["duration"]
        facecam.save_preview_frames(src, duration, frames_dir)
        det = None
        if setup.auto_detect_facecam and setup.layout.facecam is None:
            self._set(pid, "prepare", 0.5, "Looking for your facecam", force=True)
            try:
                det = facecam.detect(src, duration)
            except Exception as exc:  # noqa: BLE001
                self._log(pid, f"Facecam detection skipped: {exc}")
        tok.check()

        def mut(p: dict) -> None:
            p["prepared"] = True
            p["facecam_detection"] = det
            if det and det.get("found"):
                p["setup"]["layout"]["facecam"] = det["region"]
        store.update(pid, mut)
        if det and det.get("found"):
            self._log(pid, f"Facecam found ({det['method']}, confidence {det['confidence']:.0%})")
        else:
            self._log(pid, "No facecam detected - draw it in Setup if the stream has one")

    # ---- stage 3: audio, transcript, signals
    def _analyse(self, pid: str, proj: dict, setup: Setup, src: Path, cache: Path, tok: CancelToken):
        settings = config.load_settings()
        duration = proj["source"]["duration"]
        self._set(pid, "transcribe", 0.0, "Extracting audio", force=True)
        wav = media.extract_audio(src, cache / "audio.wav", tok)

        audio_f, motion_f = cache / "signals_audio.json", cache / "signals_motion.json"
        results: dict[str, Any] = {}
        err: list[BaseException] = []

        def signals_job() -> None:
            try:
                if audio_f.exists():
                    results["audio"] = json.loads(audio_f.read_text())
                else:
                    results["audio"] = signals.audio_energy(wav, duration, tok)
                    audio_f.write_text(json.dumps(results["audio"]))
                if setup.ai.use_visual:
                    if motion_f.exists():
                        results["motion"] = json.loads(motion_f.read_text())
                    else:
                        results["motion"] = signals.video_motion(src, duration, 2.0, None, tok)
                        motion_f.write_text(json.dumps(results["motion"]))
            except BaseException as exc:  # noqa: BLE001
                err.append(exc)

        th = threading.Thread(target=signals_job, daemon=True)
        th.start()

        tr_file = cache / f"transcript_{setup.language}_{settings['whisper_model']}.json"
        tr = transcribe.load(tr_file)
        if tr is None:
            self._log(pid, f"Transcribing ({setup.language}) with {settings['whisper_model']}")
            tr = transcribe.transcribe(wav, setup.language, settings["whisper_model"], settings["whisper_device"],
                                       self._stage_cb(pid, "transcribe"), tok, lambda m: self._log(pid, m))
            transcribe.save(tr, tr_file)
            self._log(pid, f"Transcript: {sum(len(s['words']) for s in tr['segments'])} words")
        else:
            self._log(pid, "Using cached transcript")
        self._set(pid, "transcribe", 0.97, "Analysing audio and motion", force=True)
        th.join()
        if err:
            if isinstance(err[0], Cancelled):
                raise err[0]
            self._log(pid, f"Signal analysis partly failed: {err[0]}")
        tok.check()
        (store.project_dir(pid) / "transcript.json").write_text(json.dumps(tr, ensure_ascii=False), encoding="utf-8")
        return tr, results.get("audio"), results.get("motion")

    # ---- stage 4: rank
    def _rank(self, pid: str, proj: dict, setup: Setup, tr: dict, audio, motion, tok: CancelToken) -> None:
        self._set(pid, "rank", 0.0, "Finding the best moments", force=True)
        # remove files of previous clips
        for c in proj.get("clips", []):
            for k in ("file", "thumb"):
                if c.get(k):
                    Path(c[k]).unlink(missing_ok=True)
        clips = highlights.pick(tr, audio, motion, proj["source"]["duration"], setup, proj,
                                lambda m: self._log(pid, m), self._stage_cb(pid, "rank"))
        tok.check()
        store.update(pid, lambda p: p.update(clips=clips))
        if not clips:
            self._log(pid, "No strong moments found. Try more clips, shorter min length, or a different AI provider")

    # ---- stage 5: render
    def _export_root(self, proj: dict) -> Path:
        settings = config.load_settings()
        if proj.get("export_folder"):
            return Path(proj["export_folder"])
        base = Path(settings["export_dir"])
        name = media.safe_name(proj["title"], 70)
        vid = proj.get("video_id")
        stem = f"{name} [{vid}]" if vid else name
        root, n = base / stem, 1
        # never mix two projects (e.g. the same link imported twice) in one folder
        while _taken_by_other(root, proj["id"]):
            n += 1
            root = base / f"{stem} ({n})"
        root.mkdir(parents=True, exist_ok=True)
        (root / ".sheeshify_project").write_text(proj["id"], encoding="utf-8")
        store.update(proj["id"], lambda p: p.update(export_folder=str(root)))
        return root

    def _clip_paths(self, root: Path, clip: dict) -> tuple[Path, Path]:
        slug = media.safe_name(clip["title"], 48).replace(" ", "_") or "clip"
        stem = f"{clip['rank']:02d}_{slug}"
        return root / "clips" / f"{stem}.mp4", root / "clips" / f"{stem}.jpg"

    def _render_pending(self, pid: str, proj: dict, tok: CancelToken, ids: Optional[list[str]], force: bool) -> None:
        setup = Setup.model_validate(proj["setup"])
        settings = config.load_settings()
        src = Path(proj["source"]["path"])
        tr = transcribe.load(store.project_dir(pid) / "transcript.json") or {"segments": []}
        root = self._export_root(proj)
        todo = [c for c in proj["clips"] if c.get("keep", True)
                and (c["status"] != "done" or force or (ids and c["id"] in ids))
                and (not ids or c["id"] in ids)]
        total = max(1, len(todo))
        for n, clip in enumerate(todo):
            tok.check()
            out, thumb = self._clip_paths(root, clip)
            old = [clip.get("file"), clip.get("thumb")]

            def set_status(st: str, err: Optional[str] = None, c=clip) -> None:
                def mut(p: dict) -> None:
                    for x in p["clips"]:
                        if x["id"] == c["id"]:
                            x["status"], x["error"] = st, err
                store.update(pid, mut)
            set_status("rendering")
            self._set(pid, "render", n / total, f"Rendering clip {n + 1} of {total} · {clip['title'][:40]}", force=True)

            def prog(f: float, n=n) -> None:
                self._set(pid, "render", (n + f) / total, f"Rendering clip {n + 1} of {total} · {int(f * 100)}%")
            fresh = store.load(pid)
            cur = next(c for c in fresh["clips"] if c["id"] == clip["id"])
            try:
                try:
                    render.render_clip(src, proj["source"], cur, setup, tr, out, settings["encoder"], prog, tok)
                except RuntimeError as exc:
                    if settings["encoder"] == "auto" and media.has_nvenc():
                        self._log(pid, f"GPU encode failed, retrying on CPU: {str(exc)[:160]}")
                        media._encoders["nvenc"] = False
                        render.render_clip(src, proj["source"], cur, setup, tr, out, "x264", prog, tok)
                    else:
                        raise
                if setup.extras.thumbnail:
                    try:
                        render.thumbnail(out, thumb, min(1.2, (cur["end"] - cur["start"]) / 3))
                    except Exception:  # noqa: BLE001
                        pass
            except Cancelled:
                set_status("pending")
                raise
            except Exception as exc:  # noqa: BLE001
                self._log(pid, f"Clip {cur['rank']} failed: {str(exc)[:300]}")
                set_status("error", str(exc)[:400])
                continue
            for f in old:
                if f and Path(f) != out and Path(f) != thumb:
                    Path(f).unlink(missing_ok=True)

            def done(p: dict, c=clip, out=out, thumb=thumb) -> None:
                for x in p["clips"]:
                    if x["id"] == c["id"]:
                        x["status"], x["error"], x["file"] = "done", None, str(out)
                        x["rendered_at"] = time.time()
                        x["thumb"] = str(thumb) if thumb.exists() else None
            store.update(pid, done)

    # ---- stage 6: tidy export folder
    def _package(self, pid: str, proj: dict) -> None:
        self._set(pid, "package", 0.5, "Writing publish kit", force=True)
        root = Path(proj["export_folder"]) if proj.get("export_folder") else self._export_root(proj)
        root.mkdir(parents=True, exist_ok=True)
        (root / "source_link.url").write_text(f"[InternetShortcut]\nURL={proj['url']}\n", encoding="utf-8")
        tr = transcribe.load(store.project_dir(pid) / "transcript.json") or {"segments": []}
        setup = Setup.model_validate(proj["setup"])
        from .pipeline import captions

        done = [c for c in proj["clips"] if c.get("status") == "done" and c.get("keep", True)]
        (root / "subtitles").mkdir(exist_ok=True)
        lines = [f"# {proj['title']}", "", f"- Source: {proj['url']}",
                 f"- Channel: {proj.get('uploader') or 'unknown'}", f"- Clips: {len(done)}",
                 f"- Created with SheeshifyClipz", ""]
        kit = []
        for c in done:
            out, _ = self._clip_paths(root, c)
            words = render.clip_words(tr, c["start"], c["end"], c.get("words"))
            srt = captions.build_srt(words, c["start"], c["end"])
            (root / "subtitles" / (out.stem + ".srt")).write_text(srt, encoding="utf-8")
            tags = " ".join(c["hashtags"])
            lines += [f"## {c['rank']}. {c['title']}", "",
                      f"- File: `clips/{out.name}`",
                      f"- Source time: {media.fmt_ts(c['start'])} - {media.fmt_ts(c['end'])} ({c['end'] - c['start']:.0f}s)",
                      f"- Score: {c['score']}/100", f"- Hook text: {c['hook']}",
                      f"- Why: {c['reason']}", "", "**Description**", "", f"{c['description']}", "", f"**Tags**: {tags}", ""]
            kit.append({"file": f"clips/{out.name}", "title": c["title"], "hook": c["hook"], "description": c["description"],
                        "hashtags": c["hashtags"], "score": c["score"], "start": c["start"], "end": c["end"]})
        (root / "PUBLISH_KIT.md").write_text("\n".join(lines), encoding="utf-8")
        (root / "publish_kit.json").write_text(json.dumps(kit, indent=2, ensure_ascii=False), encoding="utf-8")
        (root / "transcript.json").write_text(json.dumps(tr, ensure_ascii=False), encoding="utf-8")
        txt = "\n".join(f"[{media.fmt_ts(s['start'])}] {s['text']}" for s in tr.get("segments", []))
        (root / "transcript.txt").write_text(txt, encoding="utf-8")
        (root / "setup.json").write_text(json.dumps(setup.model_dump(), indent=2), encoding="utf-8")


engine: Optional[Engine] = None


def get_engine() -> Engine:
    global engine
    if engine is None:
        engine = Engine()
    return engine
