"""Job engine: runs the pipeline stages for each project in independent download / live / processing lanes."""
from __future__ import annotations

import json
import re
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Optional

from . import config, history, links, media, publish, store
from .campaigns import run as campaign_run
from .campaigns import suggest
from .media import CancelToken, Cancelled
from . import llm
from .pipeline import download, facecam, gameplay, highlights, overlays, render, signals, transcribe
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


# Work that must not wait for each other. Each lane runs one project at a time; a project is in one lane at a time.
LANES = ("download",   # fetch a source video + preview frames (network bound)
         "live",       # record a live stream: time critical, so it never waits behind a download
         "process")    # transcribe, find clips, render (GPU bound)
ACTIVE_STATUSES = ("queued", "downloading", "preparing", "transcribing", "ranking", "rendering", "packaging")


class Engine:
    def __init__(self, start: bool = True) -> None:
        self._cv = threading.Condition()
        self.pending: dict[str, list[tuple[str, str, dict]]] = {lane: [] for lane in LANES}
        self.running: dict[str, str] = {}           # project id -> lane
        self.cancels: dict[str, CancelToken] = {}
        self._last_write: dict[str, float] = {}
        if start:
            for lane in LANES:
                threading.Thread(target=self._loop, args=(lane,), name=f"engine-{lane}", daemon=True).start()

    # ---------------------------------------------------------------- public
    @staticmethod
    def lane_for(proj: dict) -> str:
        source = proj.get("source")
        if source and Path(source["path"]).exists():
            return "process"
        return "live" if proj.get("live_status") == "is_live" else "download"

    def submit(self, pid: str, action: str = "run", **kw: Any) -> None:
        def mut(p: dict) -> None:
            p["job"] = {"action": action, "kw": kw}      # remembered so a restart resumes the same thing
            if action == "campaign" and not kw.get("clip_id"):
                p.setdefault("campaigns", {}).setdefault(kw["campaign"], {}).update(status="queued", message="Waiting in queue",
                                                                                     error=None)
            if pid not in self.running:
                p["status"], p["error"], p["message"] = "queued", None, "Waiting in queue"
        with self._cv:
            proj = store.update(pid, mut)
            self._enqueue(self.lane_for(proj), (pid, action, kw))

    def cancel(self, pid: str) -> None:
        with self._cv:
            dropped = []
            for lane, jobs in self.pending.items():
                dropped += [j for j in jobs if j[0] == pid]
                self.pending[lane] = [j for j in jobs if j[0] != pid]
            tok = self.cancels.get(pid)
        if tok:
            tok.cancel()
        elif dropped:                                    # it was only waiting: nothing to interrupt
            _, action, kw = dropped[0]
            if action == "campaign":                     # a side job: the project itself stays as it was
                def mut(p: dict) -> None:
                    p.setdefault("campaigns", {}).setdefault(kw["campaign"], {}).update(status="cancelled", message="Cancelled")
                store.update(pid, mut)
                self._finish(pid, **self._resting(pid, kw))
            else:
                self._finish(pid, status="cancelled", message="Cancelled", error=None)

    def is_busy(self, pid: str) -> bool:
        with self._cv:
            return pid in self.running or any(j[0] == pid for jobs in self.pending.values() for j in jobs)

    def delete_project(self, pid: str, delete_cache: bool = False) -> bool:
        with self._cv:
            self.cancel(pid)
            if not self._cv.wait_for(lambda: not self.is_busy(pid), timeout=10):
                raise TimeoutError("The job is still stopping. Try deleting the project again in a moment.")
            return store.delete(pid, delete_cache=delete_cache)

    def queue_info(self, pid: str) -> Optional[dict]:
        """For a waiting project: which queue, its place in it, and what happens next."""
        with self._cv:
            found = next(((lane, i, action) for lane in LANES for i, (p, action, _) in enumerate(self.pending[lane])
                          if p == pid), None)
        if not found:
            return None
        lane, index, action = found
        if lane == "download":
            nxt = "download"
        elif lane == "live":
            nxt = "record"
        elif action == "render":
            nxt = "render"
        elif action == "campaign":
            nxt = "make campaign clips"
        elif action == "rerank" or (store.project_dir(pid) / "transcript.json").exists():
            nxt = "find clips"
        else:
            nxt = "transcribe"
        return {"lane": lane, "position": index + 1, "next": nxt}

    def resume_pending(self) -> None:
        """After an app restart: re-queue projects that were mid-flight, what was in progress first."""
        for p in store.list_projects():
            self._unstick_campaigns(p)
        waiting = [p for p in store.list_projects() if p["status"] in ACTIVE_STATUSES]
        waiting.sort(key=lambda p: (p["status"] == "queued", p.get("created_at", 0)))
        for p in waiting:
            job = p.get("job") or {"action": "render" if p.get("clips") else "run", "kw": {}}
            self.submit(p["id"], job["action"], **job["kw"])

    def _unstick_campaigns(self, p: dict) -> None:
        """Campaign runs shown as waiting that no job will ever pick up (left by an older version's Stop)."""
        job = p.get("job") or {}
        stuck = [cid for cid, c in (p.get("campaigns") or {}).items() if c.get("status") in ("queued", "working")
                 and not (job.get("action") == "campaign" and job.get("kw", {}).get("campaign") == cid)]
        if not stuck:
            return

        def mut(x: dict) -> None:
            for cid in stuck:
                x["campaigns"][cid].update(status="cancelled", message="Cancelled")
            if x["status"] == "cancelled" and x.get("clips") and not x.get("job"):
                x.update(status="done", stage="done", progress=1.0, message="All clips ready", error=None)
        store.update(p["id"], mut)

    # ---------------------------------------------------------------- lanes
    def _enqueue(self, lane: str, job: tuple[str, str, dict]) -> None:
        with self._cv:
            if job not in self.pending[lane]:
                self.pending[lane].append(job)
            self._cv.notify_all()

    def _take(self, lane: str) -> tuple[str, str, dict]:
        with self._cv:
            while True:
                for i, job in enumerate(self.pending[lane]):
                    if job[0] not in self.running:
                        del self.pending[lane][i]
                        self.running[job[0]] = lane
                        self.cancels[job[0]] = CancelToken()
                        return job
                self._cv.wait()

    def _loop(self, lane: str) -> None:
        while True:
            self._run_one(lane, self._take(lane))

    def _run_one(self, lane: str, job: tuple[str, str, dict]) -> None:
        pid, action, kw = job
        tok = self.cancels[pid]
        hand_over = False
        try:
            if store.load(pid) is None:
                return
            if lane == "process":
                self._execute(pid, action, kw, tok)
            else:
                self._fetch(pid, tok)
                tok.check()
                if action == "fetch":                     # just (re)download: leave the project as it was
                    self._finish(pid, **self._resting(pid, kw))
                else:
                    hand_over = True
        except Cancelled:
            self._finish(pid, status="cancelled", message="Cancelled", error=None)
        except Exception as exc:  # noqa: BLE001
            (config.DATA / "last_error.log").write_text(traceback.format_exc(), encoding="utf-8")
            msg = str(exc) or exc.__class__.__name__
            self._log(pid, f"ERROR: {msg}")
            self._finish(pid, status="error", error=msg[:800], message="Failed")
        finally:
            with self._cv:
                if hand_over and tok.cancelled:
                    self._finish(pid, status="cancelled", message="Cancelled", error=None)
                elif hand_over:                           # queue the next lane before letting go of the project
                    try:
                        store.update(pid, lambda p: p.update(status="queued", message="Downloaded. Waiting to process"))
                        self._enqueue("process", job)
                    except KeyError:
                        pass
                self.running.pop(pid, None)
                self.cancels.pop(pid, None)
                self._cv.notify_all()

    def _finish(self, pid: str, **fields: Any) -> None:
        try:
            store.update(pid, lambda p: p.update(job=None, **fields))
        except KeyError:
            pass                                          # the project was deleted meanwhile

    @staticmethod
    def _resting(pid: str, kw: dict) -> dict:
        """The state a project returns to after a side job (download only, campaign clips)."""
        proj = store.load(pid) or {}
        status = kw.get("restore") or ("done" if proj.get("clips") else "downloaded")
        message = {"done": "All clips ready", "awaiting_setup": "Transcript ready. Confirm your setup to find clips",
                   "downloaded": "Downloaded. Open Setup to make clips"}.get(status, "")
        progress = {"done": 1.0, "awaiting_setup": RANGES["transcribe"][1], "downloaded": RANGES["prepare"][1]}.get(status, 1.0)
        return {"status": status, "stage": "setup" if status != "done" else "done", "progress": progress,
                "message": message, "error": None}

    def _campaign(self, pid: str, kw: dict, tok: CancelToken) -> None:
        """Personalized campaign clips. They never change the project's own clips, and a failure is
        reported on the campaign, not as a broken project."""
        cid = kw["campaign"]

        def state(**fields: Any) -> None:
            def mut(p: dict) -> None:
                p.setdefault("campaigns", {}).setdefault(cid, {}).update(fields)
            store.update(pid, mut)

        def progress(frac: float, msg: str) -> None:
            now = time.time()
            if now - self._last_write.get(pid, 0) < 0.4:
                return
            self._last_write[pid] = now
            state(status="working", progress=round(frac, 3), message=msg)
            store.update(pid, lambda p: p.update(status="ranking", stage="rank", progress=round(frac, 3), message=msg))

        state(status="working", progress=0.0, message="Starting", note=None, error=None)
        store.update(pid, lambda p: p.update(status="ranking", stage="rank", progress=0.0, message="Starting campaign clips"))
        try:
            proj = store.load(pid)
            self._ensure_source(pid, proj, config.load_settings(), store.cache_dir(proj["cache_key"]), tok)
            proj = store.load(pid)
            if kw.get("clip_id"):
                campaign = proj["campaigns"][cid]
                clip = next(c for c in campaign["clips"] if c["id"] == kw["clip_id"])
                new = campaign_run.render_clip(proj, cid, clip, Path(campaign["folder"]), clip.get("audio", "mute"), tok,
                                               lambda f: progress(f, "Re-rendering"))
                clips = [new if c["id"] == new["id"] else c for c in campaign["clips"]]
                campaign_run.write_kit(Path(campaign["folder"]), proj, cid, clips)
                state(clips=clips, status="done", progress=1.0, message="Ready")
            else:
                result = campaign_run.run(proj, cid, kw.get("formats") or [], int(kw.get("count") or 3),
                                          float(kw.get("length") or 12), kw.get("audio") or "", tok,
                                          lambda m: self._log(pid, f"[{cid}] {m}"), progress)
                if kw.get("suggest"):
                    for i, clip in enumerate(result.get("clips", [])):
                        if clip.get("suggestions"):
                            continue
                        tok.check()
                        progress(0.99, f"Writing text ideas for clip {i + 1}")
                        try:
                            clip["suggestions"] = suggest.suggest(proj, cid, clip)
                        except Exception as exc:  # noqa: BLE001 - the clip is fine without ideas
                            self._log(pid, f"[{cid}] No text ideas for clip {i + 1}: {str(exc)[:150]}")
                state(**result, status="done", progress=1.0, message="Ready")
        except Cancelled:
            state(status="cancelled", message="Cancelled")
            self._finish(pid, **self._resting(pid, kw))
            return
        except Exception as exc:  # noqa: BLE001
            (config.DATA / "last_error.log").write_text(traceback.format_exc(), encoding="utf-8")
            self._log(pid, f"[{cid}] ERROR: {str(exc)[:300]}")
            state(status="error", error=str(exc)[:500], message="Failed")
        self._finish(pid, **self._resting(pid, kw))

    def _manual(self, pid: str, kw: dict, tok: CancelToken) -> None:
        """One clip the user cut by hand: words for exactly that range, AI-written details, rendered with the project's Setup.
        Other hand-cut clips wait their turn in the queue, so you can keep selecting while this one renders."""
        clip_id = kw["clip_id"]

        def patch(**fields: Any) -> None:
            def mut(p: dict) -> None:
                for x in p["clips"]:
                    if x["id"] == clip_id:
                        x.update(fields)
            store.update(pid, mut)

        def rest() -> None:
            fresh = store.load(pid) or {}
            more = any(j[0] == pid for jobs in self.pending.values() for j in jobs)
            restore = fresh.get("manual_restore") or kw.get("restore")
            if not more:
                store.update(pid, lambda p: p.pop("manual_restore", None))
            self._finish(pid, **self._resting(pid, {**kw, "restore": restore}))

        try:
            proj = store.load(pid)
            if not proj or not any(c["id"] == clip_id for c in proj["clips"]):
                rest()
                return
            settings = config.load_settings()
            setup = Setup.model_validate(proj["setup"])
            cache = store.cache_dir(proj["cache_key"])
            self._set(pid, "transcribe", 0.0, "Manual clip: getting the video ready", force=True)
            src = self._ensure_source(pid, proj, settings, cache, tok)
            proj = store.load(pid)
            clip = next(c for c in proj["clips"] if c["id"] == clip_id)
            words = self._manual_words(pid, proj, setup, src, cache, clip, tok)
            patch(words=words)
            lines = []
            for w in words:                                   # the spoken words, grouped into short lines with their times
                if lines and w["start"] - lines[-1][2] < 1.2 and len(lines[-1][1]) < 220:
                    lines[-1][1] += " " + w["w"]
                    lines[-1][2] = w["end"]
                else:
                    lines.append([w["start"], w["w"], w["end"]])
            self._set(pid, "rank", 0.5, "Manual clip: writing the title and description", force=True)
            cfg = llm.resolve(setup.ai.provider, setup.ai.model or None)
            meta = None
            if not lines:                                     # nobody speaks: look at the picture instead
                span = clip["end"] - clip["start"]
                shots = campaign_run._grab(src, [clip["start"] + span * (i + 0.5) / 4 for i in range(4)], 512, tok)
                meta = highlights.manual_meta_from_frames([f for f in shots if f is not None], proj, setup, clip["start"], clip["end"])
            meta = meta or highlights.manual_meta(cfg, [(a, b) for a, b, _ in lines], proj, setup, clip["start"], clip["end"])
            patch(**meta, generating=False)
            tok.check()
            proj = store.load(pid)
            self._render_pending(pid, proj, tok, [clip_id], force=True)
            self._package(pid, store.load(pid))
        except Cancelled:
            patch(status="pending", generating=False)
        except Exception as exc:  # noqa: BLE001 - a failed hand-cut clip is reported on the clip
            (config.DATA / "last_error.log").write_text(traceback.format_exc(), encoding="utf-8")
            self._log(pid, f"Manual clip failed: {str(exc)[:300]}")
            patch(status="error", error=str(exc)[:400], generating=False)
        rest()

    def _manual_words(self, pid: str, proj: dict, setup: Setup, src: Path, cache: Path, clip: dict, tok: CancelToken) -> list[dict]:
        """Words spoken inside the clip's range, in source time. Uses the video's transcript when there is one,
        otherwise transcribes only the selected part."""
        start, end = clip["start"], clip["end"]
        full = transcribe.load(store.project_dir(pid) / "transcript.json")
        if full:
            return [{"w": w["w"], "start": w["start"], "end": w["end"]} for w in render.clip_words(full, start, end)]
        settings = config.load_settings()
        lead = max(0.0, start - 0.5)
        wav = cache / f"manual_{clip['id']}.wav"
        self._set(pid, "transcribe", 0.2, "Manual clip: transcribing the selected part", force=True)
        try:
            media.run([media.ffmpeg_bin(), "-y", "-v", "error", "-ss", f"{lead:.3f}", "-t", f"{end - lead + 0.5:.3f}", "-i", str(src),
                       "-vn", "-af", media.TIMELINE_AUDIO_FILTER, "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)], tok)
            tr = transcribe.transcribe(wav, setup.language, settings["whisper_model"], settings["whisper_device"],
                                       self._stage_cb(pid, "transcribe"), tok, lambda m: self._log(pid, m))
        finally:
            wav.unlink(missing_ok=True)
        words = []
        for seg in tr.get("segments", []):
            for w in seg.get("words", []):
                a, b = w["start"] + lead, w["end"] + lead
                if b > start and a < end:
                    words.append({"w": w["w"], "start": round(a, 3), "end": round(b, 3)})
        return words

    def _fetch(self, pid: str, tok: CancelToken) -> None:
        """Download lane: source video, then preview frames and facecam so Setup can be used right away."""
        proj = store.load(pid)
        setup = Setup.model_validate(proj["setup"])
        cache = store.cache_dir(proj["cache_key"])
        src = self._ensure_source(pid, proj, config.load_settings(), cache, tok)
        self._prepare(pid, store.load(pid), setup, src, cache, tok)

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
        if action == "campaign":
            self._campaign(pid, kw, tok)
            return
        if action == "fetch":
            self._finish(pid, **self._resting(pid, kw))
            return
        if action == "manual":
            self._manual(pid, kw, tok)
            return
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
                self._finish(pid, status="awaiting_setup", stage="setup", progress=RANGES["transcribe"][1],
                             message="Transcript ready. Confirm your setup to find clips")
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
        self._finish(pid, status="done", stage="done", progress=1.0, message="All clips ready")

    # ---- stage 1: source
    def _ensure_source(self, pid: str, proj: dict, settings: dict, cache: Path, tok: CancelToken) -> Path:
        info = proj.get("source")
        if proj.get("local") and not (info and Path(info["path"]).exists()):
            raise ValueError(f"The movie file is missing: {info['path'] if info else proj.get('local_path')}")
        if info and Path(info["path"]).exists():
            old = Path(info["path"])
            if not media.needs_index(old):
                return old
            path = self._index_source(pid, old, info["duration"], tok)
            pi = media.probe(path)

            def fixed(p: dict) -> None:
                p["source"] = {"path": str(path), **pi}
                p["duration"] = pi["duration"]
                p["prepared"] = False           # preview frames / facecam were read from the unindexed file
            store.update(pid, fixed)
            return path
        self._set(pid, "download", 0.0, "Starting download", force=True)
        live_secs = None
        if proj.get("live_status") == "is_live":
            live_secs = int(proj.get("live_minutes") or 10) * 60
            self._log(pid, f"Live stream detected: recording {live_secs // 60} minutes")
        path = download.download(proj["url"], cache, settings["max_download_height"],
                                 self._stage_cb(pid, "download"), tok, live_seconds=live_secs)
        path = self._index_source(pid, path, proj.get("duration") or 0, tok)
        pi = media.probe(path)
        self._log(pid, f"Source: {pi['width']}x{pi['height']} @ {pi['fps']:g}fps, {media.fmt_ts(pi['duration'])}, {pi['vcodec']}")

        def mut(p: dict) -> None:
            p["source"] = {"path": str(path), **pi}
            p["duration"] = pi["duration"]
        store.update(pid, mut)
        return path

    def _index_source(self, pid: str, path: Path, duration: float, tok: CancelToken) -> Path:
        """Some recordings (e.g. Twitch VODs) arrive without a seek index: every jump would read the file from
        the start, so clips, previews and facecam detection crawl. Rewrite once, without re-encoding."""
        if not media.needs_index(path):
            return path
        self._log(pid, "This recording has no seek index. Preparing it once (no re-encoding, no quality loss)")
        self._set(pid, "prepare", 0.0, "Preparing video for fast seeking", force=True)
        return media.make_seekable(
            path, tok, lambda f: self._set(pid, "prepare", f, f"Preparing video for fast seeking · {int(f * 100)}%"), duration)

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
        # The previous audio, loudness and transcript caches could omit gaps in the source timeline.
        wav = media.extract_audio(src, cache / media.AUDIO_CACHE_NAME, tok)

        audio_f, motion_f = cache / "signals_audio_timeline.json", cache / "signals_motion.json"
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

        tr_file = cache / f"transcript_timeline_{setup.language}_{settings['whisper_model']}.json"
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
        scenes = self._scenes(pid, proj, setup, tok)
        self._set(pid, "rank", 0.5, "Finding the best moments", force=True)
        clips = highlights.pick(tr, audio, motion, proj["source"]["duration"], setup, proj,
                                lambda m: self._log(pid, m), self._stage_cb(pid, "rank"), scenes)
        tok.check()
        fresh = store.load(pid)
        hand = [c for c in fresh.get("clips", []) if c.get("manual")]      # clips you cut yourself stay
        old = [c for c in fresh.get("clips", []) if not c.get("manual")]
        if not clips:
            self._log(pid, "No strong moments found. Try more clips, shorter min length, or a different AI provider")
            if old:
                self._log(pid, "Your current clips were kept")
            return
        # only now that new clips exist, move the old ones to clipshistory/ (nothing is deleted)
        batch = history.archive(self._export_root(fresh), old, lambda m: self._log(pid, m)) if old else None

        def mut(p: dict) -> None:
            p["clips"] = clips + hand
            if batch:
                p.setdefault("history", []).insert(0, batch)
        store.update(pid, mut)
        if batch:
            self._log(pid, f"Moved {len(batch['clips'])} previous clips to history")

    def _scenes(self, pid: str, proj: dict, setup: Setup, tok: CancelToken) -> Optional[dict]:
        """Where in the video the game is on screen (cached per facecam box)."""
        source = proj.get("source") or {}
        if not source.get("path") or not Path(source["path"]).exists():
            return None
        uses_cam = setup.layout.kind in ("facecam_top", "facecam_bottom", "pip") and setup.layout.facecam
        box = setup.layout.facecam.model_dump() if setup.layout.facecam and uses_cam else None
        self._set(pid, "rank", 0.0, "Looking for the gameplay parts", force=True)
        try:
            info = gameplay.cached_scan(store.cache_dir(proj["cache_key"]), source, box, tok,
                                        lambda f: self._set(pid, "rank", 0.45 * f, f"Looking for the gameplay parts · {int(f * 100)}%"))
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - never lose the clips because this extra check failed
            self._log(pid, f"Couldn't check for gameplay ({str(exc)[:120]}); using the whole video")
            return None
        if info.get("method") == "unknown":
            self._log(pid, "Couldn't tell gameplay from chatting in this video; using all of it")
        else:
            minutes = info["share"] * source["duration"] / 60
            self._log(pid, f"Gameplay is on screen for about {minutes:.0f} of {source['duration'] / 60:.0f} minutes")
        return info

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
        links.record(proj.get("url", ""), proj.get("video_id"), proj.get("title", ""), proj["id"], str(root))
        return root

    def _clip_paths(self, root: Path, clip: dict) -> tuple[Path, Path]:
        slug = media.safe_name(clip["title"], 48).replace(" ", "_") or "clip"
        stem = f"{'M' if clip.get('manual') else ''}{clip['rank']:02d}_{slug}"
        return root / "clips" / f"{stem}.mp4", root / "clips" / f"{stem}.jpg"

    def _keep_old_version(self, pid: str, root: Path, clip: dict, batch_id: Optional[str]) -> Optional[str]:
        """Move a clip's current files to history before its re-render replaces them. One batch per render job."""
        batch = next((b for b in store.load(pid).get("history", []) if b["id"] == batch_id), None)
        entry = history.archive(root, [clip], lambda m: self._log(pid, m), into=batch, reason="re-render")
        if entry is None:
            return batch_id

        def mut(p: dict) -> None:
            batches = p.setdefault("history", [])
            for i, b in enumerate(batches):
                if b["id"] == entry["id"]:
                    batches[i] = entry
                    return
            batches.insert(0, entry)
        store.update(pid, mut)
        return entry["id"]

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
        lost = overlays.missing(setup.overlays)
        if lost and todo:
            self._log(pid, f"Overlay file missing, skipped: {', '.join(lost)}. Add it again in Setup")
        batch_id: Optional[str] = None
        for n, clip in enumerate(todo):
            tok.check()
            out, thumb = self._clip_paths(root, clip)
            # render next to the final name: the current version is only touched once the new one exists
            staging = out.with_name(out.stem + ".new.mp4")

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
                    render.render_clip(src, proj["source"], cur, setup, tr, staging, settings["encoder"], prog, tok)
                except RuntimeError as exc:
                    if settings["encoder"] == "auto" and media.has_nvenc():
                        self._log(pid, f"GPU encode failed, retrying on CPU: {str(exc)[:160]}")
                        media._encoders["nvenc"] = False
                        render.render_clip(src, proj["source"], cur, setup, tr, staging, "x264", prog, tok)
                    else:
                        raise
                batch_id = self._keep_old_version(pid, root, cur, batch_id)
                out = history.place(staging, out)
                thumb = out.with_suffix(".jpg")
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
            def done(p: dict, c=clip, out=out, thumb=thumb, made=history.snapshot(cur)) -> None:
                for x in p["clips"]:
                    if x["id"] == c["id"]:
                        x["status"], x["error"], x["file"] = "done", None, str(out)
                        x["rendered_at"] = time.time()
                        x["rendered_as"] = made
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
        for c in done:
            out = Path(c["file"]) if c.get("file") else self._clip_paths(root, c)[0]
            words = render.clip_words(tr, c["start"], c["end"], c.get("words"))
            srt = captions.build_srt(words, c["start"], c["end"])
            (root / "subtitles" / (out.stem + ".srt")).write_text(srt, encoding="utf-8")
        publish.write_kit(root, proj)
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
