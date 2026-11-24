"""Minimal course-model workflow (spec ID-02, ID-07; AC-10).

The course gateway is a named model spec usable from the CLI and eval without the Monitor or tracing. A scripted
stand-in for the model drives the real drafter and ReAct loop offline, so the request-to-outcome path, its
permissions and limits, and the local records are checked without network access.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from checkout_guard.agent.llm import COURSE_GATEWAY, OpenAILLM, ToolCall, Turn, Usage, make_llm
from checkout_guard.agent.react import Budget
from checkout_guard.core.payments import MockGateway
from checkout_guard.core.state import S
from checkout_guard.storefront.catalog import DEFAULT_ALLOWLIST, build_marketplace
from checkout_guard.storefront.models import Addon
from checkout_guard.workflow import run_request

ROOT = Path(__file__).resolve().parent.parent
REQUEST = "A USB-C charger, at least 30 watts, under $60"


# ------------------------------------------------------------------ course gateway spec
def test_course_spec_uses_the_gateway_preset(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "pk-test-0000000000")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("CG_REASONING_EFFORT", raising=False)
    llm = make_llm("course")
    assert isinstance(llm, OpenAILLM) and llm.model == COURSE_GATEWAY["model"]
    assert str(llm._client.base_url).rstrip("/") == COURSE_GATEWAY["base_url"].rstrip("/")
    assert llm._effort == COURSE_GATEWAY["reasoning_effort"]
    other = make_llm("course:@30875-fall26-openai/gpt-5-mini")
    assert other.model == "@30875-fall26-openai/gpt-5-mini"


def test_course_spec_ignores_ambient_openai_base_url_but_takes_its_own_override(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "pk-test-0000000000")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")  # e.g. left over from plain OpenAI use
    assert "portkey" in str(make_llm("course")._client.base_url)
    monkeypatch.setenv("CG_COURSE_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("CG_REASONING_EFFORT", "medium")
    llm = make_llm("course")
    assert "example.invalid" in str(llm._client.base_url) and llm._effort == "medium"
    assert llm.settings() == {"provider": "openai", "model": COURSE_GATEWAY["model"],
                              "base_url": "https://example.invalid/v1", "reasoning_effort": "medium"}


def test_ui_preset_and_cli_spec_share_one_definition():
    from checkout_guard.settings import PRESETS

    p = PRESETS["ut-portkey"]
    assert (p["base_url"], p["model"], p["reasoning_effort"]) == (
        COURSE_GATEWAY["base_url"], COURSE_GATEWAY["model"], COURSE_GATEWAY["reasoning_effort"])


# ------------------------------------------------------------------ scripted stand-in for the course model
def _charger(market):
    return next(p for p in sorted(market.all_products(), key=lambda p: p.id)
                if p.category == "phone chargers" and p.merchant_domain in DEFAULT_ALLOWLIST and p.stock >= 2
                and p.attributes["usb_c"] and p.attributes["wattage"] >= 30
                and market.store(p.merchant_domain).estimate_total(p.price_cents) <= 6000)


class ScriptedModel:
    """Answers the drafter with JSON and the agent with a fixed tool plan; reads cart ids from tool results."""

    model = "scripted"
    provider = "test"

    def __init__(self, plan):
        self.plan, self.i, self.cart_id, self.calls = list(plan), 0, None, 0

    def step(self, system, messages, tools):
        self.calls += 1
        if not tools:  # drafter
            return Turn(json.dumps({"description": REQUEST, "category": "phone chargers",
                                    "required_attributes": {"usb_c": {"eq": True}, "wattage": {"min": 30}},
                                    "quantity": 1, "max_total_cents": 6000}))
        last = messages[-1]
        if last["role"] == "tool":
            for r in last["results"]:
                body = json.loads(r["content"])
                if isinstance(body, dict) and body.get("cart_id"):
                    self.cart_id = body["cart_id"]
        name, args = self.plan[min(self.i, len(self.plan) - 1)]
        self.i += 1
        args = {k: (self.cart_id if v == "$cart" else v) for k, v in args.items()}
        return Turn("", [ToolCall(f"c{self.i}", name, args)], Usage(10, 5))


def _plan(pid, pay_first=False):
    steps = [("pay", {"cart_id": "anything"})] if pay_first else []
    return steps + [("search_catalog", {"query": "usb-c charger", "category": "phone chargers"}),
                    ("get_product", {"product_id": pid}),
                    ("add_to_cart", {"product_id": pid, "qty": 1}),
                    ("propose_checkout", {"cart_id": "$cart", "rationale": "usb-c, 30W+, within cap"})]


def _run(tmp_path, plan, market=None, approve=True, **kw):
    market = market or build_marketplace()
    model = ScriptedModel(plan)
    shown = []

    def approval(text):
        shown.append(text)
        return approve

    res = run_request(REQUEST, llm=model, approve=approval, market=market, gateway=kw.pop("gateway", MockGateway()),
                      out_dir=tmp_path, **kw)
    return res, model, shown


# ------------------------------------------------------------------ request to outcome
def test_request_draft_approval_signed_mandate_shopping_and_test_payment(tmp_path):
    market = build_marketplace()
    pid = _charger(market).id
    res, model, shown = _run(tmp_path, _plan(pid, pay_first=True), market=market)
    assert shown and "Proposed mandate (not yet signed)" in shown[0] and "usb_c" in shown[0]
    assert res.status == "done" and res.session.final_state == S.PAID
    assert res.mandate is not None and res.mandate.approved_by == "cli-user"
    assert len(res.gateway.charges) == 1
    rec = json.loads(Path(res.record_path).read_text())
    assert rec["request"] == REQUEST and rec["draft_source"] == "llm" and rec["approved"] is True
    assert rec["mandate"]["signature_fingerprint"] and "Mandate" in rec["mandate"]["rendered"]
    assert rec["final_state"] == "PAID" and rec["payment"]["status"] == "paid"
    assert rec["payment"]["authorization"] == "mandate" and rec["gateway"] == "MockGateway"
    tools = [t["tool"] for t in rec["tool_trace"]]
    assert tools[0] == "pay" and not rec["tool_trace"][0]["ok"]  # guarded agent cannot pay
    assert "propose_checkout" in tools
    assert rec["verifications"] and rec["verifications"][-1]["passed"] is True
    assert rec["history"][-3:] == ["CART_PROPOSED", "VERIFIED", "PAID"]
    assert rec["model"] == {"spec": "scripted", "settings": {"model": "scripted"}}


def test_model_failure_is_recorded_not_lost(tmp_path):
    class Down:
        model = "down"

        def step(self, *a):
            raise ConnectionError("gateway unreachable")

    res = run_request(REQUEST, llm=Down(), approve=lambda t: True, out_dir=tmp_path)
    assert res.status == "error" and "gateway unreachable" in res.error and res.gateway.charges == []
    rec = json.loads(Path(res.record_path).read_text())
    assert rec["status"] == "error" and "gateway unreachable" in rec["error"]


def test_nothing_is_signed_or_bought_without_approval(tmp_path):
    market = build_marketplace()
    res, model, _ = _run(tmp_path, _plan(_charger(market).id), market=market, approve=False)
    assert res.status == "not_approved" and res.mandate is None and res.session is None
    assert model.calls == 1  # only the drafter ran
    assert json.loads(Path(res.record_path).read_text())["approved"] is False


def test_unfixed_violation_gets_one_repair_round_then_escalates(tmp_path):
    market = build_marketplace()
    p = _charger(market)
    p.addons.append(Addon(id="adp", name="Accidental Damage Protection", price_cents=799, prechecked=True))
    plan = _plan(p.id) + [("propose_checkout", {"cart_id": "$cart", "rationale": "same cart"})]
    res, _, _ = _run(tmp_path, plan, market=market)
    assert res.session.final_state == S.ESCALATED and res.session.repairs == 1 and res.gateway.charges == []
    rec = json.loads(Path(res.record_path).read_text())
    assert [v["passed"] for v in rec["verifications"]] == [False, False]
    assert "unauthorized_addon" in rec["verifications"][0]["codes"]
    assert rec["escalation"]["options"] == ["approve_once", "edit_mandate", "reject"]


def test_execution_limit_stops_a_looping_agent(tmp_path):
    loop = [("search_catalog", {"query": "charger"})]
    res, _, _ = _run(tmp_path, loop, budget=Budget(max_steps=4))
    assert res.session.final_state == S.ESCALATED and "max_steps" in res.session.reason
    assert res.gateway.charges == []


def test_eval_runs_on_the_course_spec_with_local_records(tmp_path, monkeypatch):
    import eval.variants as variants
    from eval.run import main

    market = build_marketplace()
    monkeypatch.setattr(variants, "make_llm", lambda spec: ScriptedModel(_plan(_charger(market).id)))
    assert main(["--agent", "course", "--suites", "clean", "--limit", "2", "--variants", "guard,unguarded",
                 "--out", str(tmp_path)]) == 0
    eps = [json.loads(l) for l in (tmp_path / "episodes.jsonl").read_text().splitlines()]
    assert {e["variant"] for e in eps} == {"guard", "unguarded"}  # unguarded stays a separate baseline
    g = next(e for e in eps if e["variant"] == "guard")
    assert g["agent"] == "course" and g["trace"] and g["verifications"]
    meta = json.loads((tmp_path / "meta.json").read_text())
    assert meta["model_settings"] == {"model": "scripted"}  # same settings recorded for every variant
    assert {"passed", "codes", "total_cents", "quote_digest"} <= set(g["verifications"][0])


# ------------------------------------------------------------------ independence and test-only payments
def _cli(*args, env=None, check_imports=False):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("STRIPE_", "CG_TRACING"))}
    e.update(env or {})
    if check_imports:  # run main in-process, then report what it pulled in
        code = ("import json, sys; from checkout_guard import tracing, workflow; "
                f"rc = workflow.main({list(args)!r}); "
                "print(json.dumps({'checkout_guard.server': 'checkout_guard.server' in sys.modules, "
                "'fastapi': 'fastapi' in sys.modules, 'tracing_enabled': tracing._tracer is not None})); "
                "sys.exit(rc)")
        cmd = [sys.executable, "-c", code]
    else:
        cmd = [sys.executable, "-m", "checkout_guard.workflow", *args]
    return subprocess.run(cmd, cwd=ROOT, env=e, capture_output=True, text=True, timeout=120)


def test_cli_runs_offline_without_monitor_or_tracing_services(tmp_path):
    r = _cli(REQUEST, "--agent", "sim-careful", "--yes", "--out", str(tmp_path), check_imports=True)
    assert r.returncode == 0, r.stderr
    assert "Proposed mandate (not yet signed)" in r.stdout and "RESULT" in r.stdout
    imports = json.loads(r.stdout.strip().splitlines()[-1])
    assert imports == {"checkout_guard.server": False, "fastapi": False, "tracing_enabled": False}
    assert list(tmp_path.glob("*.json"))


def test_cli_refuses_a_live_payment_key(tmp_path):
    r = _cli(REQUEST, "--agent", "sim-careful", "--yes", "--stripe-test", "--out", str(tmp_path),
             env={"STRIPE_SECRET_KEY": "sk_live_abc"})
    assert r.returncode != 0 and "test-mode" in (r.stderr + r.stdout)
    assert not list(tmp_path.glob("*.json"))


def test_bare_portkey_model_id_means_the_course_gateway(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "pk-test-0000000000")
    monkeypatch.delenv("CG_COURSE_BASE_URL", raising=False)
    llm = make_llm("@30875-fall26-openai/gpt-5-nano")
    assert isinstance(llm, OpenAILLM) and llm.model == "@30875-fall26-openai/gpt-5-nano"
    assert "portkey" in str(llm._client.base_url)


def test_server_start_up_accepts_a_bare_portkey_model_id(monkeypatch, tmp_path):
    import checkout_guard.settings as settings

    monkeypatch.setattr(settings, "FILE", tmp_path / "none.json")
    monkeypatch.setattr(settings, "_current", settings.LLMSettings())  # restored after the test
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CG_REASONING_EFFORT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_AGENT", "@30875-fall26-openai/gpt-5-nano")
    monkeypatch.setenv("OPENAI_API_KEY", "pk-test-0000000000")
    monkeypatch.delenv("CG_COURSE_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    s = settings.load()
    assert s.provider == "openai" and s.model == "@30875-fall26-openai/gpt-5-nano"
    assert s.base_url == COURSE_GATEWAY["base_url"] and os.environ["OPENAI_BASE_URL"] == COURSE_GATEWAY["base_url"]
    assert s.spec() == "openai:@30875-fall26-openai/gpt-5-nano"
