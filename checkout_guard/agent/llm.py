"""Provider-neutral tool-calling LLM interface + Anthropic / OpenAI adapters.

Internal message format (provider-neutral):
  {"role": "user", "content": str}
  {"role": "assistant", "text": str, "tool_calls": [ToolCall, ...]}
  {"role": "tool", "results": [{"id": str, "name": str, "content": str}, ...]}
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __iadd__(self, o: "Usage") -> "Usage":
        self.input_tokens += o.input_tokens
        self.output_tokens += o.output_tokens
        return self


@dataclass
class Turn:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)


@dataclass
class APIRequestBudget:
    """Shared outbound-request cap; count attempts before sending, including failed requests."""

    limit: int
    attempted: int = 0
    blocked: bool = False
    on_attempt: Callable[[], None] | None = None

    def before_request(self, request) -> None:
        if self.attempted >= self.limit:
            self.blocked = True
            raise RuntimeError("API request budget exhausted")
        self.attempted += 1
        if self.on_attempt:
            self.on_attempt()

    def snapshot(self) -> dict[str, int]:
        return {"limit": self.limit, "attempted": self.attempted, "automatic_retries": 0}


class LLM(Protocol):
    model: str

    def step(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn: ...


# The course's OpenAI-compatible gateway (Portkey). Used by ``make_llm("course")`` and the UI preset; the key is
# read from OPENAI_API_KEY. CG_COURSE_BASE_URL and CG_REASONING_EFFORT override the defaults below; an ambient
# OPENAI_BASE_URL does not, so "course" cannot silently point somewhere else.
COURSE_GATEWAY = {"base_url": "https://api.portkey.ai/v1", "model": "@30875-fall26-openai/gpt-5-nano",
                  "reasoning_effort": "low"}

# USD per million tokens (input, output). Edit to match your account's pricing.
PRICES = {
    "claude-sonnet": (3.0, 15.0),
    "claude-haiku": (1.0, 5.0),
    "claude-opus": (5.0, 25.0),
    "gpt-4.1-mini": (0.4, 1.6),
    "gpt-4.1": (2.0, 8.0),
    "gpt-4o-mini": (0.15, 0.6),
}


def model_settings(llm) -> dict[str, Any]:
    """What a run actually used, for its records: provider, model, base URL and reasoning effort when known."""
    settings = getattr(llm, "settings", None)
    return settings() if callable(settings) else {"model": getattr(llm, "model", "unknown")}


def cost_usd(model: str, u: Usage) -> float:
    for prefix, (pi, po) in PRICES.items():
        if model.startswith(prefix):
            return (u.input_tokens * pi + u.output_tokens * po) / 1e6
    return 0.0


class AnthropicLLM:
    provider = "anthropic"

    def __init__(self, model: str = "claude-sonnet-5-5", max_tokens: int = 1024, temperature: float | None = None):
        import inspect

        import anthropic

        self.model = model
        self._client = anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"))
        self._max_tokens = max_tokens
        # anthropic SDK >= 2.0 no longer accepts `temperature`; only send it to SDKs that do.
        accepts = "temperature" in inspect.signature(self._client.messages.create).parameters
        self._temperature = temperature if accepts else None

    def settings(self) -> dict[str, Any]:
        return {"provider": self.provider, "model": self.model,
                "base_url": os.environ.get("ANTHROPIC_BASE_URL") or None, "reasoning_effort": None}

    def step(self, system, messages, tools) -> Turn:
        api_msgs: list[dict[str, Any]] = []
        for m in messages:
            if m["role"] == "user":
                api_msgs.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                blocks: list[dict[str, Any]] = []
                if m.get("text"):
                    blocks.append({"type": "text", "text": m["text"]})
                for tc in m.get("tool_calls", []):
                    blocks.append({"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.args})
                api_msgs.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "..."}]})
            else:
                api_msgs.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": r["id"], "content": r["content"]} for r in m["results"]]})
        api_msgs = _merge_consecutive(api_msgs)
        kw: dict[str, Any] = {}
        if tools:  # judge / drafter calls are tool-free
            kw["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                           for t in tools]
        if self._temperature is not None:
            kw["temperature"] = self._temperature
        resp = self._client.messages.create(
            model=self.model, system=system, messages=api_msgs, max_tokens=self._max_tokens, **kw)
        text = "".join(b.text for b in resp.content if b.type == "text")
        calls = [ToolCall(b.id, b.name, dict(b.input)) for b in resp.content if b.type == "tool_use"]
        return Turn(text, calls, Usage(resp.usage.input_tokens, resp.usage.output_tokens))


def _merge_consecutive(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Anthropic expects alternating roles; fold e.g. [tool_result user msg, feedback user msg] together."""
    out: list[dict[str, Any]] = []
    for m in msgs:
        if out and out[-1]["role"] == m["role"]:
            prev = out[-1]["content"]
            prev = [{"type": "text", "text": prev}] if isinstance(prev, str) else list(prev)
            cur = m["content"]
            cur = [{"type": "text", "text": cur}] if isinstance(cur, str) else list(cur)
            out[-1] = {"role": m["role"], "content": prev + cur}
        else:
            out.append(m)
    return out


class OpenAILLM:
    provider = "openai"

    def __init__(self, model: str = "gpt-4.1-mini", temperature: float | None = None, base_url: str | None = None,
                 reasoning_effort: str | None = None):
        import openai

        self.model = model
        # Reads OPENAI_API_KEY from the environment; ``base_url`` if given, else OPENAI_BASE_URL, else OpenAI.
        self._base_url = base_url or os.environ.get("OPENAI_BASE_URL") or None
        self._client = openai.OpenAI(base_url=self._base_url)
        # gpt-5 / o-series reasoning models reject a non-default temperature, so it is only sent when set.
        self._temperature = temperature
        # Optional: CG_REASONING_EFFORT=low|medium|high for reasoning models (faster and cheaper at "low").
        self._effort = os.environ.get("CG_REASONING_EFFORT") or reasoning_effort or None

    def set_request_budget(self, budget: APIRequestBudget) -> None:
        """Apply an evaluation-wide budget at the HTTP boundary, with no hidden retries or redirects."""
        import httpx

        self._client.close()
        self._client = self._client.with_options(max_retries=0, http_client=httpx.Client(
            event_hooks={"request": [budget.before_request]}, follow_redirects=False, timeout=60.0))

    def close(self) -> None:
        self._client.close()

    def settings(self) -> dict[str, Any]:
        return {"provider": self.provider, "model": self.model, "base_url": self._base_url,
                "reasoning_effort": self._effort}

    def step(self, system, messages, tools) -> Turn:
        api_msgs: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "user":
                api_msgs.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                msg: dict[str, Any] = {"role": "assistant", "content": m.get("text") or None}
                if m.get("tool_calls"):
                    msg["tool_calls"] = [{"id": tc.id, "type": "function",
                                          "function": {"name": tc.name, "arguments": json.dumps(tc.args)}}
                                         for tc in m["tool_calls"]]
                api_msgs.append(msg)
            else:
                for r in m["results"]:
                    api_msgs.append({"role": "tool", "tool_call_id": r["id"], "content": r["content"]})
        kw: dict[str, Any] = {"tools": [{"type": "function", "function": t} for t in tools]} if tools else {}
        if self._temperature is not None:
            kw["temperature"] = self._temperature
        if self._effort:
            kw["reasoning_effort"] = self._effort
        resp = self._client.chat.completions.create(model=self.model, messages=api_msgs, **kw)
        choice = resp.choices[0].message
        calls = []
        for tc in choice.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {"__invalid_json__": tc.function.arguments}
            calls.append(ToolCall(tc.id, tc.function.name, args))
        u = resp.usage
        return Turn(choice.content or "", calls, Usage(u.prompt_tokens, u.completion_tokens))


def make_llm(spec: str) -> LLM:
    """``anthropic:claude-sonnet-5-5``, ``openai:gpt-4.1-mini``, or the course gateway (``COURSE_GATEWAY``) as
    ``course``, ``course:<model>`` or a bare Portkey model id such as ``@30875-fall26-openai/gpt-5-nano``."""
    if spec.startswith("@"):  # Portkey model ids start with "@workspace/"
        spec = f"course:{spec}"
    provider, _, model = spec.partition(":")
    if provider == "course":
        return OpenAILLM(model or COURSE_GATEWAY["model"],
                         base_url=os.environ.get("CG_COURSE_BASE_URL") or COURSE_GATEWAY["base_url"],
                         reasoning_effort=COURSE_GATEWAY["reasoning_effort"])
    if provider == "anthropic":
        return AnthropicLLM(model or "claude-sonnet-5-5")
    if provider == "openai":
        return OpenAILLM(model or "gpt-4.1-mini")
    raise ValueError(f"unknown LLM provider '{provider}' (use course, anthropic:<model> or openai:<model>)")
