"""Speech-to-text with faster-whisper (GPU when available), word-level timestamps."""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

from .. import config
from ..media import CancelToken, Cancelled
from . import hinglish

_model = None
_model_key: Optional[tuple] = None
_model_lock = threading.Lock()

HINGLISH_PROMPT = ("Haan bhai, ye kya scene hai? Arre yaar, matlab kya kar raha hai tu. "
                   "Chalo dekhte hain, bahut mast game hai, let's go!")


def _add_cuda_dll_dirs() -> None:
    """pip-installed CUDA libs (nvidia-cublas-cu12, nvidia-cudnn-cu12) live in site-packages/nvidia/*/bin."""
    if sys.platform != "win32":
        return
    seen = set()
    for base in sys.path:
        nv = Path(base) / "nvidia"
        if not nv.is_dir() or str(nv) in seen:
            continue
        seen.add(str(nv))
        for sub in nv.iterdir():
            b = sub / "bin"
            if b.is_dir():
                try:
                    os.add_dll_directory(str(b))
                except (OSError, AttributeError):
                    pass
                os.environ["PATH"] = str(b) + os.pathsep + os.environ.get("PATH", "")


def device_info() -> dict:
    """What compute the transcriber can use."""
    _add_cuda_dll_dirs()
    info = {"cuda": False, "gpu": None, "vram_mb": None}
    try:
        import ctranslate2
        info["cuda"] = ctranslate2.get_cuda_device_count() > 0
    except Exception:
        pass
    try:
        import subprocess
        from ..media import NO_WINDOW
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW).stdout.strip()
        if out:
            name, mem = [x.strip() for x in out.splitlines()[0].split(",")]
            info["gpu"], info["vram_mb"] = name, int(mem)
    except Exception:
        pass
    return info


def _load(model_name: str, device_pref: str):
    global _model, _model_key
    _add_cuda_dll_dirs()
    from faster_whisper import WhisperModel

    cuda = device_info()["cuda"] and device_pref in ("auto", "cuda")
    attempts = [("cuda", "int8_float16"), ("cuda", "float16"), ("cpu", "int8")] if cuda else [("cpu", "int8")]
    last_err: Optional[Exception] = None
    for device, compute in attempts:
        key = (model_name, device, compute)
        if _model is not None and _model_key == key:
            return _model
        try:
            m = WhisperModel(model_name, device=device, compute_type=compute,
                             cpu_threads=max(4, (os.cpu_count() or 8) // 2))
            # force a tiny warm-up so a missing cuDNN/cuBLAS fails here, not mid-transcription
            if device == "cuda":
                import numpy as np
                list(m.transcribe(np.zeros(16000, dtype=np.float32), language="en", beam_size=1,
                                  without_timestamps=True)[0])
            _model, _model_key = m, key
            return m
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            _model, _model_key = None, None
    raise RuntimeError(f"Could not load Whisper model '{model_name}': {last_err}")


def _read_wav(path: Path):
    """16 kHz mono PCM wav -> float32 array (skips faster-whisper's own PyAV decoding)."""
    import wave
    import numpy as np
    with wave.open(str(path), "rb") as w:
        frames = w.readframes(w.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe_inprocess(audio: Path, language: str, model_name: str, device_pref: str,
                         on_progress: Optional[Callable[[float, str], None]] = None,
                         cancel: Optional[CancelToken] = None) -> dict:
    """Runs inside the worker process. Returns {language, duration, segments:[{id,start,end,text,words:[{w,start,end,p}]}]}."""
    with _model_lock:
        if on_progress:
            on_progress(0.0, "Loading speech model")
        model = _load(model_name, device_pref)
        lang = {"en": "en", "hinglish": "hi", "auto": None}[language]
        prompt = HINGLISH_PROMPT if language == "hinglish" else None
        segments_iter, info = model.transcribe(
            _read_wav(audio), language=lang, task="transcribe", beam_size=5, best_of=3,
            word_timestamps=True, vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 400, "speech_pad_ms": 200},
            condition_on_previous_text=False, initial_prompt=prompt,
            temperature=(0.0, 0.2, 0.4), no_speech_threshold=0.5, compression_ratio_threshold=2.4,
        )
        total = info.duration or 1.0
        segs = []
        for seg in segments_iter:
            if cancel:
                cancel.check()
            words = []
            for w in (seg.words or []):
                token = w.word.strip()
                if not token:
                    continue
                words.append({"w": token, "start": round(w.start, 3), "end": round(max(w.end, w.start + 0.04), 3),
                              "p": round(float(w.probability), 3)})
            if not words:
                continue
            segs.append({"id": len(segs), "start": round(seg.start, 3), "end": round(seg.end, 3),
                         "text": " ".join(x["w"] for x in words), "words": words})
            if on_progress:
                on_progress(min(0.99, seg.end / total), f"Transcribing · {int(seg.end // 60)}m of {int(total // 60)}m")

    out = {"language": info.language, "duration": info.duration, "requested": language, "segments": segs}
    clean_transcript(out)
    if language == "hinglish" or (language == "auto" and info.language == "hi"):
        romanise(out)
    segs[:] = _dedupe_hallucinations(segs)
    for i, s in enumerate(segs):
        s["id"] = i
    if on_progress:
        on_progress(1.0, "Transcript ready")
    return out


LOAD_TIMEOUT_S = 150      # model load + GPU warm-up normally takes 3-10 s
STALL_TIMEOUT_S = 240     # no progress line at all for this long = hung


def _run_worker(audio: Path, language: str, model_name: str, device: str,
                on_progress: Optional[Callable[[float, str], None]], cancel: Optional[CancelToken]) -> dict:
    """Transcribe in a child process, killing it if it hangs. Raises RuntimeError on failure/stall."""
    import queue
    import subprocess
    import sys
    import time

    from ..media import NO_WINDOW

    audio = audio.resolve()
    out = audio.with_name(f"{audio.stem}.{language}.{device}.whisper.json")
    out.unlink(missing_ok=True)
    backend_dir = Path(__file__).resolve().parents[2]
    env = {**os.environ, "PYTHONPATH": str(backend_dir) + os.pathsep + os.environ.get("PYTHONPATH", ""),
           "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1", "HF_HUB_ETAG_TIMEOUT": "10", "HF_HUB_DOWNLOAD_TIMEOUT": "60"}
    log_path = config.DATA / "whisper_worker.log"
    with open(log_path, "ab") as errlog:
        errlog.write(f"\n--- {time.ctime()} {device} {model_name} {language}\n".encode())
        proc = subprocess.Popen(
            [sys.executable, "-m", "sheeshify.pipeline.whisper_worker", str(audio), str(out), language, model_name, device],
            stdout=subprocess.PIPE, stderr=errlog, text=True, encoding="utf-8", errors="replace",
            cwd=str(backend_dir), env=env, creationflags=NO_WINDOW)
        if cancel:
            cancel._track(proc)
        lines: "queue.Queue[Optional[str]]" = queue.Queue()

        def pump() -> None:
            assert proc.stdout is not None
            for ln in proc.stdout:
                lines.put(ln.rstrip("\n"))
            lines.put(None)

        threading.Thread(target=pump, daemon=True).start()
        started = last = time.monotonic()
        loaded = False
        try:
            while True:
                if cancel and cancel.cancelled:
                    raise Cancelled()
                try:
                    ln = lines.get(timeout=1.0)
                except queue.Empty:
                    limit = STALL_TIMEOUT_S if loaded else LOAD_TIMEOUT_S
                    if time.monotonic() - (last if loaded else started) > limit:
                        proc.kill()
                        raise RuntimeError(
                            f"Speech model {'stalled' if loaded else 'did not finish loading'} on {device.upper()} "
                            f"(no response for {limit}s)")
                    continue
                if ln is None:
                    break
                last = time.monotonic()
                if ln == "LOADED":
                    loaded = True
                    if on_progress:
                        on_progress(0.01, f"Speech model ready ({device.upper()})")
                elif ln.startswith("PROGRESS ") and on_progress:
                    _, frac, *msg = ln.split(" ", 2)
                    on_progress(float(frac), msg[0] if msg else "")
            proc.wait(timeout=30)
        finally:
            if cancel:
                cancel._untrack(proc)
            if proc.poll() is None:
                proc.kill()
    if cancel and cancel.cancelled:
        raise Cancelled()
    if proc.returncode != 0 or not out.exists():
        tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-6:]
        raise RuntimeError(f"Speech worker failed on {device.upper()} (exit {proc.returncode}): " + " | ".join(tail)[-400:])
    result = json.loads(out.read_text(encoding="utf-8"))
    out.unlink(missing_ok=True)
    return result


def transcribe(audio: Path, language: str, model_name: str, device_pref: str,
               on_progress: Optional[Callable[[float, str], None]] = None,
               cancel: Optional[CancelToken] = None, log: Optional[Callable[[str], None]] = None) -> dict:
    """Transcribe with a watchdog: GPU first, automatic CPU fallback if the GPU path hangs or fails."""
    if on_progress:
        on_progress(0.0, "Loading speech model")
    use_gpu = device_pref in ("auto", "cuda") and device_info()["cuda"]
    devices = ["cuda", "cpu"] if use_gpu else ["cpu"]
    last_exc: Optional[Exception] = None
    for dev in devices:
        try:
            return _run_worker(audio, language, model_name, dev, on_progress, cancel)
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            msg = f"{exc}"
            if log:
                log(f"Transcription on {dev.upper()} failed: {msg[:240]}")
            if on_progress and dev != devices[-1]:
                on_progress(0.0, "GPU did not respond. Retrying on CPU")
    raise RuntimeError(str(last_exc))


def clean_transcript(tr: dict) -> dict:
    """Whisper sometimes emits half of a multi-byte (e.g. Devanagari) character, which decodes to U+FFFD.
    Remove those fragments (and words that were nothing else). Edits the segment list in place."""
    kept = []
    for seg in tr.get("segments", []):
        words = []
        for w in seg["words"]:
            token = w["w"].replace("\ufffd", "").strip()
            if token:
                words.append({**w, "w": token})
        if words:
            kept.append({**seg, "id": len(kept), "words": words, "text": " ".join(w["w"] for w in words)})
    tr.setdefault("segments", [])[:] = kept
    return tr


def romanise(tr: dict) -> None:
    for seg in tr["segments"]:
        for w in seg["words"]:
            w["w"] = hinglish.to_hinglish_word(w["w"])
        seg["text"] = " ".join(w["w"] for w in seg["words"])


def _dedupe_hallucinations(segs: list[dict]) -> list[dict]:
    """Drop runs of the same short line (classic Whisper loop on music / silence)."""
    out: list[dict] = []
    run = 0
    prev = ""
    for s in segs:
        norm = "".join(c for c in s["text"].lower() if c.isalnum())
        if norm and norm == prev:
            run += 1
        else:
            run = 0
        prev = norm
        if run >= 2 and len(norm) < 40:
            continue
        out.append(s)
    return out


def save(tr: dict, path: Path) -> None:
    path.write_text(json.dumps(tr, ensure_ascii=False), encoding="utf-8")


def load(path: Path) -> Optional[dict]:
    if path.exists():
        try:
            return clean_transcript(json.loads(path.read_text(encoding="utf-8")))
        except ValueError:
            return None
    return None
