"""Paths and persistent app settings (API keys live in data/settings.json, git-ignored)."""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("SHEESHIFY_HOME") or Path(__file__).resolve().parents[2])
DATA = ROOT / "data"
PROJECTS = DATA / "projects"
CACHE = DATA / "cache"
WORK = DATA / "work"
MODELS = DATA / "models"
FONTS = ROOT / "assets" / "fonts"
SETTINGS_FILE = DATA / "settings.json"
DEFAULT_EXPORTS = ROOT / "Exports"

for _p in (DATA, PROJECTS, CACHE, WORK, MODELS):
    _p.mkdir(parents=True, exist_ok=True)

# name -> (label, base_url, default_model, env var, kind)
PROVIDERS: dict[str, dict[str, str]] = {
    "anthropic": {"label": "Anthropic Claude", "base_url": "https://api.anthropic.com", "model": "claude-sonnet-5-5", "env": "ANTHROPIC_API_KEY", "kind": "anthropic"},
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1", "model": "gpt-4.1-mini", "env": "OPENAI_API_KEY", "kind": "openai"},
    "gemini": {"label": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-3.5-flash-lite", "env": "GEMINI_API_KEY", "kind": "openai"},
    "openrouter": {"label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "model": "anthropic/claude-sonnet-5.5", "env": "OPENROUTER_API_KEY", "kind": "openai"},
    "nvidia": {"label": "NVIDIA NIM", "base_url": "https://integrate.api.nvidia.com/v1", "model": "nvidia/nemotron-3-ultra-550b-a55b", "env": "NVIDIA_API_KEY", "kind": "openai"},
    "groq": {"label": "Groq (groq.com)", "base_url": "https://api.groq.com/openai/v1", "model": "openai/gpt-oss-120b", "env": "GROQ_API_KEY", "kind": "openai"},
    "deepseek": {"label": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-flash", "env": "DEEPSEEK_API_KEY", "kind": "openai"},
    "xai": {"label": "Grok by xAI (x.ai)", "base_url": "https://api.x.ai/v1", "model": "grok-4", "env": "XAI_API_KEY", "kind": "openai"},
    "mistral": {"label": "Mistral", "base_url": "https://api.mistral.ai/v1", "model": "mistral-small-latest", "env": "MISTRAL_API_KEY", "kind": "openai"},
    "ollama": {"label": "Ollama (local)", "base_url": "http://localhost:11434/v1", "model": "llama3.1:8b", "env": "", "kind": "openai"},
    "custom": {"label": "Custom OpenAI-compatible", "base_url": "", "model": "", "env": "CUSTOM_LLM_API_KEY", "kind": "openai"},
}

DEFAULT_SETTINGS: dict[str, Any] = {
    "export_dir": str(DEFAULT_EXPORTS),
    "whisper_model": "large-v3-turbo",
    "whisper_device": "auto",
    "encoder": "auto",  # auto | nvenc | x264
    "max_download_height": 1080,
    "keep_source": True,
    "ai": {"provider": "none", "model": "", "temperature": 0.4},
    "setup_defaults": {},
    "providers": {k: {"api_key": "", "base_url": "", "model": ""} for k in PROVIDERS},
}

_lock = threading.RLock()


def _deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_settings() -> dict[str, Any]:
    with _lock:
        stored: dict = {}
        if SETTINGS_FILE.exists():
            try:
                stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                stored = {}
        return _deep_merge(DEFAULT_SETTINGS, stored)


def save_settings(patch: dict[str, Any]) -> dict[str, Any]:
    """Merge `patch` into the stored settings. An empty api_key string means "unchanged"
    only when the field is omitted; send "" explicitly to clear a key."""
    with _lock:
        merged = _deep_merge(load_settings(), patch)
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        tmp.replace(SETTINGS_FILE)
        return merged


def env_key(name: str) -> str:
    """API key from the environment for a provider, ignoring keys that clearly belong to someone else."""
    var = PROVIDERS[name]["env"]
    val = os.environ.get(var, "") if var else ""
    if name == "anthropic" and val.startswith("sk-or-"):
        return ""      # an OpenRouter key exported under the Anthropic variable would only fail there
    return val


def provider_config(name: str) -> dict[str, str]:
    """Resolved provider config: stored value, else env var, else default."""
    meta = PROVIDERS[name]
    stored = load_settings()["providers"].get(name, {})
    key = stored.get("api_key") or env_key(name)
    return {
        "name": name,
        "kind": meta["kind"],
        "api_key": key,
        "base_url": stored.get("base_url") or meta["base_url"],
        "model": stored.get("model") or meta["model"],
    }


def public_settings() -> dict[str, Any]:
    """Settings safe to send to the UI: API keys are masked."""
    s = load_settings()
    for name, cfg in s["providers"].items():
        key = cfg.get("api_key") or ""
        from_env = env_key(name)
        cfg["has_key"] = bool(key or from_env)
        cfg["key_source"] = "settings" if key else ("env" if from_env else "")
        cfg["api_key"] = ("•" * 8 + key[-4:]) if len(key) > 8 else ("•" * len(key))
    return s
