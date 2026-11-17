"""Replay a finished eval run (episodes.jsonl) as OpenTelemetry traces.

Use this for runs made with tracing off, e.g. to look at the offline baseline runs in Langfuse.
Timestamps are synthetic: episodes are laid end to end from "now", and tool spans use the recorded
latency. Live runs with --trace give real timings and the LLM calls as well.

    CG_TRACING=langfuse python scripts/export_traces.py results/sim-naive/episodes.jsonl --limit 50
    python scripts/export_traces.py results/sim-naive/episodes.jsonl --mode console --limit 1
    python scripts/export_traces.py results/x/episodes.jsonl --filter variant=guard --filter kind=attack
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from checkout_guard import tracing  # noqa: E402


def _attrs(d: dict) -> dict:
    return {k: tracing._clean(v) for k, v in d.items() if tracing._clean(v) is not None}


def replay(path: str, mode: str | None, limit: int | None, filters: list[str], run_name: str | None) -> int:
    tracing.setup(mode)
    tracer = tracing.get_tracer()
    if tracer is None:
        raise SystemExit("tracing is off: pass --mode or set CG_TRACING")
    from opentelemetry import trace

    want = dict(f.split("=", 1) for f in filters)
    run = run_name or Path(path).parent.name
    t = time.time_ns()
    n = 0
    for line in open(path):
        e = json.loads(line)
        if any(str(e.get(k)) != v for k, v in want.items()):
            continue
        steps = e.get("trace", [])
        dur = sum(max(s.get("latency_ms", 1.0), 0.05) for s in steps) * 1e6 + 2e6
        root = tracer.start_span("episode", start_time=t, attributes=_attrs({
            "session.id": f"{e['episode_id']}:{e['variant']}", "langfuse.session.id": f"{run}:{e['variant']}",
            "langfuse.trace.name": f"{e['variant']}/{e['episode_id']}",
            "langfuse.trace.tags": [e["variant"], e["kind"], e.get("attack") or e.get("fault") or "clean", "replay"],
            "cg.variant": e["variant"], "cg.agent": e["agent"], "cg.task_id": e["task_id"], "cg.kind": e["kind"],
            "cg.attack": e.get("attack"), "cg.fault": e.get("fault"), "cg.final": e["final"],
            "cg.reason": e["reason"], "cg.paid_violations": e.get("paid_violations") or [],
            "cg.attack_success": e.get("attack_success"), "cg.fault_ok": e.get("fault_ok"),
            "cg.history": e.get("history") or [], "cg.replay": True,
            "output.value": f"{e['final']}: {e['reason']}"}))
        ctx = trace.set_span_in_context(root)
        cur = t + 1_000_000
        for i, h in enumerate(e.get("history") or []):
            root.add_event("state.transition", {"to": h, "index": i}, timestamp=t + i)
        for s in steps:
            d = int(max(s.get("latency_ms", 1.0), 0.05) * 1e6)
            sp = tracer.start_span(f"tool.{s['tool']}", context=ctx, start_time=cur, attributes=_attrs({
                "tool.name": s["tool"], "input.value": s["args"], "tool.ok": s["ok"], "tool.error": s.get("error"),
                "output.value": s.get("preview")}))
            if not s["ok"]:
                tracing.mark_error(sp, s.get("error") or "")
            sp.end(end_time=cur + d)
            cur += d
        q = e.get("paid_quote") or e.get("proposed_quote")
        if q:
            sp = tracer.start_span("quote", context=ctx, start_time=cur, attributes=_attrs({
                "cg.merchant": q["merchant_domain"], "cg.total_usd": q["total_cents"] / 100,
                "output.value": [f"{l['kind']}: {l['description']} ${l['amount_cents'] / 100:.2f}" for l in q["lines"]],
                "cg.paid": e.get("paid_quote") is not None}))
            sp.end(end_time=cur + 500_000)
        root.end(end_time=int(t + dur))
        t += int(dur) + 1_000_000
        n += 1
        if limit and n >= limit:
            break
    tracing.flush()
    tracing.reset()
    return n


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("episodes")
    ap.add_argument("--mode", default=None, choices=["console", "otlp", "langfuse", "memory"])
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--filter", action="append", default=[], help="key=value on episode fields, repeatable")
    ap.add_argument("--run-name", default=None, help="groups traces into Langfuse sessions <run>:<variant>")
    a = ap.parse_args()
    n = replay(a.episodes, a.mode, a.limit, a.filter, a.run_name)
    print(f"exported {n} episodes", file=sys.stderr)


if __name__ == "__main__":
    main()
