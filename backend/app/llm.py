"""Model access. One model (Qwen3-VL on Ollama) for every agent, a different prompt each.

Structured output: Ollama's `format` setting with a JSON schema, then Pydantic validation.
Retry once on bad JSON. Only the Scout may be switched to a paid model by setting.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import time
from pathlib import Path
from typing import Callable, Optional, Type, TypeVar

import requests
from pydantic import BaseModel, ValidationError

from .budget import RunBudget
from .config import settings

log = logging.getLogger("llm")
M = TypeVar("M", bound=BaseModel)


class ModelError(Exception):
    pass


# Tests (or a dry run) can swap the transport: fn(agent, system, user, images, schema) -> (text, tokens)
_override: Optional[Callable] = None


def set_override(fn: Optional[Callable]) -> None:
    global _override
    _override = fn


def _b64(path_or_bytes) -> str:
    if isinstance(path_or_bytes, (bytes, bytearray)):
        return base64.b64encode(path_or_bytes).decode()
    return base64.b64encode(Path(path_or_bytes).read_bytes()).decode()


def _ollama(system: str, user: str, images: list, schema: dict) -> tuple[str, int]:
    msg = {"role": "user", "content": user}
    if images:
        msg["images"] = [_b64(i) for i in images]
    body = {
        "model": settings.OLLAMA_MODEL,
        "messages": [{"role": "system", "content": system}, msg],
        "format": schema,
        "stream": False,
        "options": {"temperature": 0.1},
    }
    think = os.getenv("OLLAMA_THINK")
    if think is not None:
        body["think"] = think.lower() in ("1", "true", "yes")
    try:
        r = requests.post(f"{settings.OLLAMA_URL}/api/chat", json=body, timeout=settings.OLLAMA_TIMEOUT)
    except requests.RequestException as e:
        raise ModelError(f"Ollama is not reachable at {settings.OLLAMA_URL}. Is `ollama serve` running? ({e})")
    if r.status_code != 200:
        raise ModelError(f"Ollama error {r.status_code}: {r.text[:300]}")
    data = r.json()
    tokens = int(data.get("prompt_eval_count", 0)) + int(data.get("eval_count", 0))
    return data["message"]["content"], tokens


def _anthropic(system: str, user: str, images: list, schema: dict) -> tuple[str, int]:
    """Paid fallback for the Scout only."""
    if not settings.ANTHROPIC_API_KEY or not settings.SCOUT_MODEL:
        raise ModelError("SCOUT_PROVIDER=anthropic needs ANTHROPIC_API_KEY and SCOUT_MODEL in .env")
    content = []
    for img in images:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _b64(img)}})
    content.append({"type": "text", "text": user + "\n\nReturn ONLY JSON matching this schema:\n" + json.dumps(schema)})
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=120, headers={
        "x-api-key": settings.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": settings.SCOUT_MODEL, "max_tokens": 4000, "system": system,
              "messages": [{"role": "user", "content": content}]})
    if r.status_code != 200:
        raise ModelError(f"Anthropic error {r.status_code}: {r.text[:300]}")
    data = r.json()
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    usage = data.get("usage", {})
    return text, int(usage.get("input_tokens", 0)) + int(usage.get("output_tokens", 0))


def _extract_json(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    s, e = text.find("{"), text.rfind("}")
    return text[s:e + 1] if s != -1 and e != -1 else text


def call(agent: str, system: str, user: str, model: Type[M], budget: RunBudget,
         images: Optional[list] = None) -> tuple[M, dict]:
    """Ask the model for JSON matching `model`. Retry once on bad JSON. Returns (parsed, meta)."""
    schema = model.model_json_schema()
    images = images or []
    provider = settings.MODEL_PROVIDER
    if agent == "scout" and settings.SCOUT_PROVIDER:
        provider = settings.SCOUT_PROVIDER

    last_err = None
    t0 = time.monotonic()
    tokens_total = 0
    for attempt in range(2):  # first try + one retry
        budget.check()
        prompt = user if attempt == 0 else (
            user + f"\n\nYour previous answer was not valid JSON for the schema ({last_err}). "
                   "Answer again with ONLY valid JSON.")
        if _override:
            text, tokens = _override(agent, system, prompt, images, schema)
        elif provider == "anthropic":
            text, tokens = _anthropic(system, prompt, images, schema)
        else:
            text, tokens = _ollama(system, prompt, images, schema)
        budget.add(tokens)
        tokens_total += tokens
        try:
            parsed = model.model_validate_json(_extract_json(text))
            return parsed, {"seconds": round(time.monotonic() - t0, 2), "tokens": tokens_total,
                            "attempts": attempt + 1, "provider": provider}
        except (ValidationError, ValueError) as e:
            last_err = str(e).splitlines()[0][:200]
            log.warning("%s returned bad JSON (attempt %s): %s", agent, attempt + 1, last_err)
    raise ModelError(f"{agent} returned invalid JSON twice: {last_err}")


def health() -> dict:
    try:
        r = requests.get(f"{settings.OLLAMA_URL}/api/tags", timeout=5)
        names = [m["name"] for m in r.json().get("models", [])]
        return {"ollama": True, "model": settings.OLLAMA_MODEL, "model_pulled": settings.OLLAMA_MODEL in names,
                "models": names}
    except Exception as e:  # noqa: BLE001
        return {"ollama": False, "error": str(e), "model": settings.OLLAMA_MODEL}
