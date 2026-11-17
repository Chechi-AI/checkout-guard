import json

import pytest

from checkout_guard import tracing
from checkout_guard.agent.react import ReActAgent
from checkout_guard.agent.tools import ToolBox
from checkout_guard.core.orchestrator import CheckoutGuard

from .test_react import ScriptedLLM
from .conftest import pick


@pytest.fixture
def mem():
    tracing.setup("memory")
    yield
    tracing.reset()


def _run_session(signer, executor, store, mandate, market):
    p = pick(market, category="headphones", wireless=True)
    llm = ScriptedLLM(p.id)
    agent = ReActAgent(llm)

    def runner(tb: ToolBox, feedback):
        llm.tb = tb
        return agent.run(tb, feedback or "buy")
    return CheckoutGuard(signer, executor, store).run("trace-1", mandate, market, runner)


def test_span_tree(mem, signer, executor, store, mandate, market):
    res = _run_session(signer, executor, store, mandate, market)
    spans = tracing.memory_spans()
    by_name = {}
    for s in spans:
        by_name.setdefault(s.name, []).append(s)
    for n in ["checkout_session", "agent", "agent.react", "llm.call", "tool.get_product", "tool.add_to_cart",
              "tool.propose_checkout", "verifier"]:
        assert n in by_name, n
    root = by_name["checkout_session"][0]
    ids = {s.context.span_id: s for s in spans}

    def ancestors(s):
        out = []
        while s.parent is not None:
            s = ids[s.parent.span_id]
            out.append(s.name)
        return out

    assert ancestors(by_name["llm.call"][0])[:3] == ["agent.react", "agent", "checkout_session"]
    assert ancestors(by_name["tool.get_product"][0])[0] == "agent.react"
    assert ancestors(by_name["verifier"][0]) == ["checkout_session"]
    assert root.attributes["cg.final_state"] == res.final_state.value
    assert [e.attributes["to"] for e in root.events if e.name == "state.transition"] == res.history[1:]
    llm = by_name["llm.call"][0]
    assert llm.attributes["gen_ai.request.model"] == "scripted"
    assert llm.attributes["gen_ai.usage.input_tokens"] == 100
    assert json.loads(llm.attributes["output.value"])["tool_calls"][0]["name"] == "get_product"
    if res.final_state.value == "PAID":
        assert by_name["executor"][0].attributes["cg.executor.status"] == "paid"


def test_off_by_default_records_nothing(signer, executor, store, mandate, market):
    tracing.reset()
    _run_session(signer, executor, store, mandate, market)
    assert tracing.memory_spans() == []


def test_langfuse_mode_requires_keys(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    with pytest.raises(RuntimeError):
        tracing.setup("langfuse")


def test_replay_export(tmp_path):
    from eval.run import main
    from scripts.export_traces import replay

    main(["--agent", "sim-naive", "--limit", "4", "--suites", "clean", "--variants", "guard", "--out", str(tmp_path)])
    n = replay(str(tmp_path / "episodes.jsonl"), "memory", 2, ["variant=guard"], "t")
    assert n == 2
