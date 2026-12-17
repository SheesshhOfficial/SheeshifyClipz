"""Looking at frames with a vision model (NVIDIA first: free and accurate in testing; Groq, then OpenRouter)."""
from __future__ import annotations

import time
from typing import Optional

import cv2
import numpy as np

from .. import config, llm

PREFERRED = [("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
             ("groq", "qwen/qwen3.8-27b"),
             ("openrouter", "google/gemini-3.1-flash-lite")]

SYSTEM = "You are a precise video editor looking at frames from GTA 6 streams. Reply with JSON only."


def configs() -> list[dict]:
    """Vision-capable providers that have a key, best first."""
    chosen = config.load_settings().get("vision") or {}
    order = ([(chosen["provider"], chosen.get("model"))] if chosen.get("provider") not in (None, "", "auto") else []) + PREFERRED
    out = []
    for provider, model in order:
        cfg = llm.resolve(provider, model)
        if cfg and not any(o["name"] == cfg["name"] for o in out):
            cfg["model"] = model or cfg["model"]
            cfg["temperature"] = 0.1
            out.append(cfg)
    return out


def ask(images: list[np.ndarray], prompt: str, max_tokens: int = 3000, only: Optional[dict] = None,
        temperature: Optional[float] = None, system: str = SYSTEM) -> dict:
    """Send frames + question; returns the parsed JSON. Tries each configured provider (or just `only`);
    waits out rate limits."""
    jpgs = [cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes() for im in images]
    providers = [only] if only else configs()
    if temperature is not None:
        providers = [{**c, "temperature": temperature} for c in providers]
    if not providers:
        raise llm.LLMError("Add an NVIDIA, Groq or OpenRouter key in Settings: this needs an AI that can see")
    last: Optional[Exception] = None
    for cfg in providers:
        for attempt in range(3):
            try:
                return llm.extract_json(llm.complete(cfg, system, prompt, max_tokens=max_tokens, timeout=90, images=jpgs))
            except Exception as exc:  # noqa: BLE001
                last = exc
                if str(exc).startswith("429") and attempt < 2:
                    time.sleep(12 * (attempt + 1))
                    continue
                if attempt == 0 and "valid JSON" in str(exc):
                    continue
                break
    raise llm.LLMError(f"No vision model answered: {str(last)[:200]}")


def sheet(frames: list[np.ndarray], columns: int = 4, size: tuple[int, int] = (384, 216)) -> np.ndarray:
    """Numbered contact sheet (1..n, left to right, top to bottom)."""
    w, h = size
    tiles = []
    for n, f in enumerate(frames, 1):
        t = cv2.resize(f, (w, h))
        cv2.rectangle(t, (0, 0), (48, 30), (0, 0, 0), -1)
        cv2.putText(t, str(n), (8, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 255, 255), 2)
        tiles.append(t)
    while len(tiles) % columns:
        tiles.append(np.zeros((h, w, 3), np.uint8))
    return np.vstack([np.hstack(tiles[i:i + columns]) for i in range(0, len(tiles), columns)])


SCENES = ("night_drive", "day_drive", "club", "strip_club", "npc_moment", "on_foot", "indoor", "map_or_menu",
          "cutscene", "nsfw_or_gore", "camera", "other")


def label(frames: list[np.ndarray]) -> list[str]:
    """One scene label per frame (up to 20 per call)."""
    prompt = (
        f"The image is a grid of {len(frames)} numbered frames (left to right, top to bottom). A small webcam box, chat "
        "text and a little corner minimap may appear in them; ignore those. Give EVERY tile one scene: night_drive (driving or riding any vehicle, dark/night), "
        "day_drive (driving or riding, daylight or dusk), club (inside a nightclub or dance venue), strip_club, "
        "npc_moment (an in-game character doing something notable, funny or odd), on_foot (player walking or running, nothing "
        "special), indoor, map_or_menu (FULL-SCREEN map, pause menu, wheel or phone filling the screen, loading), cutscene, nsfw_or_gore, "
        "camera (full-screen webcam of a person), other.\n"
        'Return {"tiles":[{"n":1,"s":"night_drive"}]}')
    data = ask([sheet(frames)], prompt)
    got = {}
    for item in data.get("tiles", []):
        try:
            got[int(item["n"])] = item["s"] if item["s"] in SCENES else "other"
        except (KeyError, TypeError, ValueError):
            continue
    return [got.get(n, "other") for n in range(1, len(frames) + 1)]
