"""Provider-agnostic LLM client: Anthropic native + any OpenAI-compatible endpoint."""
from __future__ import annotations

import base64
import json
import re
from typing import Optional

import httpx

from .. import config


class LLMError(RuntimeError):
    pass


def resolve(provider: Optional[str], model: Optional[str] = None) -> Optional[dict]:
    """Return a ready provider config, or None when AI ranking is off / not configured."""
    s = config.load_settings()
    name = provider if provider and provider != "default" else s["ai"]["provider"]
    if not name or name == "none" or name not in config.PROVIDERS:
        return None
    cfg = config.provider_config(name)
    if not cfg["api_key"] and name != "ollama":
        return None
    if not cfg["base_url"]:
        return None
    # the global "default model" belongs to the default provider only, never to the others
    global_model = s["ai"].get("model") if name == s["ai"]["provider"] else ""
    cfg["model"] = model or global_model or cfg["model"]
    cfg["temperature"] = float(s["ai"].get("temperature", 0.4))
    return cfg


def complete(cfg: dict, system: str, user: str, max_tokens: int = 4096, timeout: float = 180.0,
             images: Optional[list[bytes]] = None) -> str:
    """`images` are JPEG bytes shown to the model with the user message (needs a vision model)."""
    if cfg["kind"] == "anthropic":
        return _anthropic(cfg, system, user, max_tokens, timeout, images)
    return _openai(cfg, system, user, max_tokens, timeout, images)


def _content(user: str, images: Optional[list[bytes]], kind: str):
    if not images:
        return user
    parts: list[dict] = []
    for jpg in images:
        data = base64.b64encode(jpg).decode()
        parts.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}} if kind == "anthropic"
                     else {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}})
    parts.append({"type": "text", "text": user})
    return parts


def _anthropic(cfg: dict, system: str, user: str, max_tokens: int, timeout: float, images=None) -> str:
    r = httpx.post(
        cfg["base_url"].rstrip("/") + "/v1/messages",
        headers={"x-api-key": cfg["api_key"], "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": cfg["model"], "max_tokens": max_tokens, "temperature": cfg["temperature"],
              "system": system, "messages": [{"role": "user", "content": _content(user, images, "anthropic")}]},
        timeout=timeout,
    )
    if r.status_code >= 400:
        raise LLMError(_err(r))
    return "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")


def _openai(cfg: dict, system: str, user: str, max_tokens: int, timeout: float, images=None) -> str:
    headers = {"content-type": "application/json"}
    if cfg["api_key"]:
        headers["authorization"] = f"Bearer {cfg['api_key']}"
    if cfg["name"] == "openrouter":
        headers["x-title"] = "SheeshifyClipz"
    model = cfg["model"].removeprefix("models/") if cfg["name"] == "gemini" else cfg["model"]
    body = {"model": model, "temperature": cfg["temperature"],
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": _content(user, images, "openai")}]}
    # newer OpenAI models want max_completion_tokens, everyone else max_tokens
    body["max_completion_tokens" if cfg["name"] == "openai" else "max_tokens"] = max_tokens
    # NVIDIA Nemotron "thinking" mode takes minutes and often never reaches the JSON answer; turn it off
    if cfg["name"] == "nvidia" and "nemotron" in cfg["model"].lower():
        body["chat_template_kwargs"] = {"enable_thinking": False}
    r = httpx.post(cfg["base_url"].rstrip("/") + "/chat/completions", headers=headers, json=body, timeout=timeout)
    if r.status_code == 400 and "chat_template_kwargs" in body:
        body.pop("chat_template_kwargs")
        r = httpx.post(cfg["base_url"].rstrip("/") + "/chat/completions", headers=headers, json=body, timeout=timeout)
    if r.status_code == 400 and cfg["name"] == "openai" and "temperature" in r.text:
        body.pop("temperature", None)
        r = httpx.post(cfg["base_url"].rstrip("/") + "/chat/completions", headers=headers, json=body, timeout=timeout)
    if r.status_code >= 400:
        raise LLMError(_err(r, cfg["name"]))
    try:
        return r.json()["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, ValueError) as exc:
        raise LLMError("Unexpected response from provider") from exc


def _err(r: httpx.Response, provider: str = "") -> str:
    try:
        payload = r.json()
    except ValueError:
        payload = None
    if isinstance(payload, list):
        payload = next((item for item in payload if isinstance(item, dict)), None)
    if isinstance(payload, dict):
        error = payload.get("error") or payload.get("message")
        payload = error.get("message") if isinstance(error, dict) else error
    detail = payload if isinstance(payload, str) and payload else r.text
    hint = " -> pick another model (Settings > Load models)" if r.status_code in (404, 410) else ""
    if provider == "mistral" and r.status_code == 402:
        hint = " Enable API access under Mistral Admin → Billing → Subscription."
    elif provider == "deepseek" and r.status_code == 402:
        hint = " Add API credit to the DeepSeek account that owns this key, then test again."
    elif provider == "mistral" and r.status_code == 403 and "subscription tier" in detail.lower():
        hint = " Try another model in Settings → Load models."
    return f"{r.status_code}: {detail[:300]}{hint}"


_NOT_CHAT = re.compile(r"embed|rerank|whisper|tts|orpheus|guard|safety|translate|detector|parse|reward|image|audio", re.I)


def list_models(cfg: dict) -> list[str]:
    """Model ids the key can currently see (providers retire models; defaults go stale)."""
    base = cfg["base_url"].rstrip("/")
    if cfg["kind"] == "anthropic":
        r = httpx.get(base + "/v1/models?limit=100", timeout=30,
                      headers={"x-api-key": cfg["api_key"], "anthropic-version": "2023-06-01"})
    else:
        headers = {"authorization": f"Bearer {cfg['api_key']}"} if cfg["api_key"] else {}
        r = httpx.get(base + "/models", headers=headers, timeout=30)
    if r.status_code >= 400:
        raise LLMError(_err(r, cfg["name"]))
    ids = {m["id"] for m in r.json().get("data", []) if m.get("id")}
    if cfg["name"] == "gemini":
        ids = {model.removeprefix("models/") for model in ids}
    return sorted(i for i in ids if not _NOT_CHAT.search(i))


def extract_json(text: str):
    """Pull the first JSON object/array out of a model reply (handles ```json fences and prose)."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    for opener, closer in (("{", "}"), ("[", "]")):
        i = text.find(opener)
        j = text.rfind(closer)
        if i != -1 and j > i:
            try:
                return json.loads(text[i: j + 1])
            except ValueError:
                continue
    raise LLMError("Model did not return valid JSON")


def complete_json(cfg: dict, system: str, user: str, max_tokens: int = 4096):
    raw = complete(cfg, system, user, max_tokens)
    try:
        return extract_json(raw)
    except LLMError:
        # one repair attempt
        fixed = complete(cfg, system, user + "\n\nReturn ONLY valid JSON, no commentary.", max_tokens)
        return extract_json(fixed)


def test(cfg: dict) -> str:
    out = complete(cfg, "Reply with the single word: ok", "ping", max_tokens=16, timeout=40)
    return out.strip()[:40] or "ok"
