"""LLM connection settings that can be changed from the UI.

Settings are applied to this process's environment (OPENAI_* / ANTHROPIC_* /
CG_REASONING_EFFORT), which is what the LLM adapters already read, so the
rest of the code does not change. The key never leaves the server: the API
returns only whether a key is set and its last four characters.

If the user ticks "remember", settings are written to ``.cg_settings.json``
in the project folder (git-ignored). Otherwise they live in memory until the
server stops. Environment variables set before start-up still work and are
used when nothing has been saved.
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .agent.llm import COURSE_GATEWAY

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / ".cg_settings.json"

PRESETS = {
    "ut-portkey": {"label": "UT course gateway (Portkey)", "provider": "openai", **COURSE_GATEWAY},
    "openai": {"label": "OpenAI", "provider": "openai", "base_url": "", "model": "gpt-4.1-mini",
               "reasoning_effort": ""},
    "anthropic": {"label": "Anthropic", "provider": "anthropic", "base_url": "", "model": "claude-sonnet-5-5",
                  "reasoning_effort": ""},
}
EFFORTS = ("", "low", "medium", "high")


class SettingsError(ValueError):
    pass


@dataclass
class LLMSettings:
    provider: str = ""  # "" = no LLM, "openai", "anthropic"
    api_key: str = ""
    base_url: str = ""
    model: str = ""
    reasoning_effort: str = ""
    remember: bool = False
    source: str = "none"  # none | env | file | ui

    def spec(self) -> str | None:
        if self.provider in ("openai", "anthropic") and self.api_key and self.model:
            return f"{self.provider}:{self.model}"
        return None

    def public(self) -> dict[str, Any]:
        return {"provider": self.provider, "base_url": self.base_url, "model": self.model,
                "reasoning_effort": self.reasoning_effort, "remember": self.remember, "source": self.source,
                "has_key": bool(self.api_key), "key_hint": self.api_key[-4:] if len(self.api_key) >= 8 else "",
                "agent": self.spec(), "file": str(FILE), "presets": PRESETS}


_lock = threading.Lock()
_current = LLMSettings()


def _validate_key(key: str) -> str:
    key = key.strip().strip('"').strip("'")
    if not key:
        raise SettingsError("Paste an API key.")
    if not key.isascii():
        raise SettingsError("The API key contains non-English characters. Paste only the key itself.")
    if any(c.isspace() for c in key):
        raise SettingsError("The API key contains spaces or line breaks. Paste only the key itself.")
    if len(key) < 12:
        raise SettingsError("That key looks too short. Check you copied all of it.")
    return key


def _apply_env(s: LLMSettings) -> None:
    for var in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CG_REASONING_EFFORT"):
        os.environ.pop(var, None)
    if s.provider == "openai":
        os.environ["OPENAI_API_KEY"] = s.api_key
        if s.base_url:
            os.environ["OPENAI_BASE_URL"] = s.base_url
    elif s.provider == "anthropic":
        os.environ["ANTHROPIC_API_KEY"] = s.api_key
        if s.base_url:
            os.environ["ANTHROPIC_BASE_URL"] = s.base_url
    if s.reasoning_effort:
        os.environ["CG_REASONING_EFFORT"] = s.reasoning_effort


def load() -> LLMSettings:
    """Start-up: saved file first, else environment variables (CG_AGENT + provider key)."""
    global _current
    with _lock:
        if FILE.exists():
            try:
                d = json.loads(FILE.read_text(encoding="utf-8"))
                _current = LLMSettings(**{k: d.get(k, "") for k in ("provider", "api_key", "base_url", "model",
                                                                     "reasoning_effort")}, remember=True, source="file")
                _apply_env(_current)
                return _current
            except (OSError, json.JSONDecodeError, TypeError):
                pass
        spec = os.environ.get("CG_AGENT", "")
        if spec.startswith("@") or spec.startswith("course"):  # course gateway: bare Portkey id or course[:model]
            model = spec.partition(":")[2] if spec.startswith("course") else spec
            _current = LLMSettings("openai", os.environ.get("OPENAI_API_KEY", ""),
                                   os.environ.get("CG_COURSE_BASE_URL") or COURSE_GATEWAY["base_url"],
                                   model or COURSE_GATEWAY["model"],
                                   os.environ.get("CG_REASONING_EFFORT") or COURSE_GATEWAY["reasoning_effort"],
                                   False, "env")
            _apply_env(_current)  # so the UI's openai:<model> agent reaches the gateway
            return _current
        provider, _, model = spec.partition(":")
        key = os.environ.get("OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY", "")
        if provider in ("openai", "anthropic") and model:
            _current = LLMSettings(provider, key, os.environ.get(f"{provider.upper()}_BASE_URL", ""), model,
                                   os.environ.get("CG_REASONING_EFFORT", ""), False, "env")
        return _current


def get() -> LLMSettings:
    return _current


def update(provider: str, model: str, base_url: str = "", reasoning_effort: str = "", api_key: str | None = None,
           remember: bool = False) -> LLMSettings:
    """Validate and apply new settings. ``api_key=None`` or "" keeps the stored key."""
    global _current
    provider = provider.strip().lower()
    if provider not in ("openai", "anthropic"):
        raise SettingsError("Choose OpenAI-compatible or Anthropic.")
    model = model.strip()
    if not model or not model.isascii() or any(c.isspace() for c in model):
        raise SettingsError("Enter a model name without spaces, for example gpt-4.1-mini.")
    base_url = base_url.strip().rstrip("/")
    if base_url and not base_url.startswith(("http://", "https://")):
        raise SettingsError("The base URL must start with https:// (or http:// for a local server).")
    if reasoning_effort not in EFFORTS:
        raise SettingsError("Reasoning effort must be low, medium, high or empty.")
    with _lock:
        key = _validate_key(api_key) if api_key else _current.api_key
        if not key:
            raise SettingsError("Paste an API key.")
        _current = LLMSettings(provider, key, base_url, model, reasoning_effort, remember, "ui")
        _apply_env(_current)
        if remember:
            FILE.write_text(json.dumps({k: v for k, v in asdict(_current).items() if k not in ("remember", "source")},
                                       indent=2), encoding="utf-8")
            try:
                os.chmod(FILE, 0o600)
            except OSError:
                pass
        elif FILE.exists():
            FILE.unlink()
        return _current


def clear() -> LLMSettings:
    global _current
    with _lock:
        _current = LLMSettings()
        _apply_env(_current)
        if FILE.exists():
            FILE.unlink()
        return _current


def test_connection() -> dict[str, Any]:
    """One tiny request through the same adapter the agents use."""
    from .agent.llm import make_llm

    spec = _current.spec()
    if not spec:
        return {"ok": False, "error": "No model is set up yet."}
    t0 = time.monotonic()
    try:
        llm = make_llm(spec)
        turn = llm.step("Reply with the single word OK.", [{"role": "user", "content": "ping"}], [])
        return {"ok": True, "reply": (turn.text or "").strip()[:60], "seconds": round(time.monotonic() - t0, 1),
                "tokens": turn.usage.input_tokens + turn.usage.output_tokens}
    except Exception as e:  # noqa: BLE001 - surface any provider error to the UI
        msg = str(e)
        hint = ""
        low = msg.lower()
        if "401" in msg or "invalid" in low and "key" in low or "authentication" in low:
            hint = "The key was rejected. Check that it belongs to this provider or gateway."
        elif "404" in msg or "not found" in low:
            hint = "The model or base URL wasn't found. Check the model name and base URL."
        elif "temperature" in low or "unsupported" in low:
            hint = "The model rejected a parameter. Try another model or leave reasoning effort empty."
        elif "connect" in low or "timeout" in low:
            hint = "Couldn't reach the server. Check the base URL and your internet connection."
        return {"ok": False, "error": f"{type(e).__name__}: {msg[:300]}", "hint": hint,
                "seconds": round(time.monotonic() - t0, 1)}
