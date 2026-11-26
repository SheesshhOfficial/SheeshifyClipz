"""Subprocess entry point: transcribe one wav file and write the result as JSON.

Run as:  python -m sheeshify.pipeline.whisper_worker WAV OUT_JSON LANGUAGE MODEL DEVICE

It talks to the parent through stdout lines:
    LOADED            model is loaded and warmed up
    PROGRESS <0..1> <message>
    DONE
Running Whisper in its own process means a hung GPU call can be killed (and retried on CPU) instead of
freezing the whole app, and Cancel works even in the middle of a model load.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    if len(argv) != 5:
        print("usage: whisper_worker WAV OUT LANGUAGE MODEL DEVICE", file=sys.stderr)
        return 2
    wav, out, language, model, device = Path(argv[0]), Path(argv[1]), argv[2], argv[3], argv[4]

    import os
    import time
    if os.environ.get("SHEESHIFY_TEST_HANG") == device:      # test hook: simulate a hung GPU
        time.sleep(3600)

    from sheeshify.pipeline import transcribe as T

    def progress(frac: float, msg: str = "") -> None:
        print(f"PROGRESS {frac:.4f} {msg}", flush=True)

    T._load(model, device)            # raises on failure; the parent reads stderr
    print("LOADED", flush=True)
    result = T.transcribe_inprocess(wav, language, model, device, progress, None)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    tmp.replace(out)
    print("DONE", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
