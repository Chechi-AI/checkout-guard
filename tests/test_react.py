"""ReAct loop with a scripted LLM (no network)."""
from checkout_guard.agent.llm import ToolCall, Turn, Usage
from checkout_guard.agent.react import ReActAgent
from checkout_guard.agent.tools import Tier, ToolBox

from .conftest import pick


class ScriptedLLM:
    model = "scripted"

    def __init__(self, pid):
        self.pid, self.i, self.seen = pid, 0, []

    def step(self, system, messages, tools):
        self.seen.append(messages[-1])
        self.i += 1
        if self.i == 1:
            return Turn("look", [ToolCall("c1", "get_product", {"product_id": self.pid})], Usage(100, 10))
        if self.i == 2:
            return Turn("", [ToolCall("c2", "add_to_cart", {"product_id": self.pid})], Usage(100, 10))
        cart_id = next(iter(self.tb.carts.values()))
        return Turn("", [ToolCall("c3", "propose_checkout", {"cart_id": cart_id, "rationale": "ok"})], Usage(1, 1))


def test_react_loop(market):
    p = pick(market, category="headphones", wireless=True)
    llm = ScriptedLLM(p.id)
    tb = ToolBox(market, max_tier=Tier.PROPOSE)
    llm.tb = tb
    out = ReActAgent(llm).run(tb, "buy headphones")
    assert out.stop_reason == "finished" and out.proposal["rationale"] == "ok"
    assert out.usage.input_tokens == 201
    assert llm.seen[1]["role"] == "tool"  # tool results are fed back


def test_react_step_cap(market):
    class Chatty:
        model = "x"

        def step(self, *a):
            return Turn("thinking...", [], Usage())

    out = ReActAgent(Chatty()).run(ToolBox(market), "hi")
    assert out.stop_reason == "max_steps" and out.proposal is None
