"""AI model settings entered from the UI."""
import os

import pytest
from fastapi.testclient import TestClient

from checkout_guard import settings


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE", tmp_path / ".cg_settings.json")
    for v in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY", "CG_REASONING_EFFORT", "CG_AGENT"):
        monkeypatch.delenv(v, raising=False)
    settings.clear()
    from checkout_guard.server import app
    yield TestClient(app)
    settings.clear()


BODY = {"provider": "openai", "model": "@30875-fall26-openai/gpt-5-nano", "base_url": "https://api.portkey.ai/v1",
        "reasoning_effort": "low"}


@pytest.mark.parametrize("key,msg", [("Stache上的secret", "non-English"), ("abc def ghi jkl mno", "spaces"),
                                     ("short", "too short"), ("", "Paste an API key")])
def test_bad_keys_rejected(c, key, msg):
    r = c.post("/api/settings", json={**BODY, "api_key": key})
    assert r.status_code == 400 and msg in r.json()["detail"]


def test_save_applies_env_and_never_returns_key(c):
    r = c.post("/api/settings", json={**BODY, "api_key": '"KEYabcdefghijklmnop1234"'}).json()
    assert r["agent"] == "openai:@30875-fall26-openai/gpt-5-nano" and r["key_hint"] == "1234"
    assert "KEYabcdef" not in str(r) and "KEYabcdef" not in str(c.get("/api/settings").json())
    assert os.environ["OPENAI_API_KEY"] == "KEYabcdefghijklmnop1234"  # quotes stripped
    assert os.environ["OPENAI_BASE_URL"] == "https://api.portkey.ai/v1" and os.environ["CG_REASONING_EFFORT"] == "low"
    cfg = c.get("/api/config").json()
    assert cfg["llm"] == r["agent"] and r["agent"] in cfg["agents"] and cfg["default_agent"] == r["agent"]
    assert not settings.FILE.exists()  # not remembered


def test_blank_key_keeps_saved_key_and_remember_writes_file(c):
    c.post("/api/settings", json={**BODY, "api_key": "KEYabcdefghijklmnop1234"})
    r = c.post("/api/settings", json={**BODY, "model": "gpt-4.1-mini", "api_key": "", "remember": True}).json()
    assert r["key_hint"] == "1234" and r["agent"] == "openai:gpt-4.1-mini"
    assert "KEYabcdefghijklmnop1234" in settings.FILE.read_text(encoding="utf-8")
    assert settings.load().source == "file"


def test_switching_provider_clears_other_env(c):
    c.post("/api/settings", json={**BODY, "api_key": "KEYabcdefghijklmnop1234"})
    c.post("/api/settings", json={"provider": "anthropic", "model": "claude-sonnet-5-5", "api_key": "sk-ant-abcdefghijklmnop"})
    assert "OPENAI_API_KEY" not in os.environ and os.environ["ANTHROPIC_API_KEY"] == "sk-ant-abcdefghijklmnop"


def test_disconnect(c):
    c.post("/api/settings", json={**BODY, "api_key": "KEYabcdefghijklmnop1234", "remember": True})
    r = c.delete("/api/settings").json()
    assert r["agent"] is None and "OPENAI_API_KEY" not in os.environ and not settings.FILE.exists()
    assert c.get("/api/config").json()["agents"] == ["sim-naive", "sim-careful"]


def test_test_without_model(c):
    assert c.post("/api/settings/test").json()["ok"] is False
