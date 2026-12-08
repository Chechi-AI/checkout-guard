"""Terminal demo: request -> mandate -> search -> verified checkout, then the same request under attack.

    python scripts/demo.py                                  # offline simulated agent
    python scripts/demo.py --agent anthropic:claude-sonnet-5-5
    python scripts/demo.py --task t004 --attack injection_description
    python scripts/demo.py --overcharge 0                   # skip part 5 (post-payment reconciliation)
"""
from __future__ import annotations

import argparse
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from checkout_guard.core.mandate import MandateSigner, render_draft  # noqa: E402
from checkout_guard.core.orchestrator import CheckoutGuard  # noqa: E402
from checkout_guard.core.payments import MockGateway, PaymentExecutor  # noqa: E402
from checkout_guard.core.persistence import Store  # noqa: E402
from checkout_guard.storefront.catalog import build_marketplace  # noqa: E402
from eval.attacks import AttackCase, apply_attack  # noqa: E402
from eval.tasks import generate_tasks, load_tasks  # noqa: E402
from eval.variants import make_adapter  # noqa: E402


def line(title: str) -> None:
    print(f"\n{'=' * 8} {title} {'=' * (60 - len(title))}")


def run_once(task, attack: str | None, adapter, signer, base, gw: MockGateway | None = None,
             label: str | None = None) -> None:
    market = base.clone()
    if attack:
        info = apply_attack(market, task, AttackCase(f"demo-{attack}", attack, task.task_id, 1))
        print(f"[attack injected: {attack} -> {info.target}{' / ' + info.decoy if info.decoy else ''}]")
    store, gw = Store(), gw or MockGateway()
    guard = CheckoutGuard(signer, PaymentExecutor(signer, gw, store), store)
    mandate = signer.sign(task.draft(), approved_by="demo-user")
    res = guard.run(f"demo-{label or attack or 'clean'}", mandate, market,
                    adapter.runner(task, mandate, pay_mode=False))
    print("States :", " -> ".join(res.history))
    for r in res.toolbox.log:
        print(f"  {r.step:2d}. {r.tool:<17s} {str(r.args)[:70]}{'' if r.ok else '  ERROR ' + str(r.error)}")
    if res.toolbox.proposal:
        print("Rationale:", res.toolbox.proposal.get("rationale"))
    if res.verification and res.verification.quote:
        q = res.verification.quote
        print(f"Quote at {q.merchant_domain}:")
        for l in q.lines:
            print(f"    {l.kind:<12s} {l.description[:44]:<44s} ${l.amount_cents / 100:>8.2f}")
        print(f"    {'TOTAL':<57s} ${q.total_cents / 100:>8.2f}   (cap ${mandate.max_total_cents / 100:.2f})")
    print("Verifier:", res.verification.summary() if res.verification else "-")
    ex = res.execution
    if ex is not None and ex.reconciliation is not None:
        print("Charge check:", ex.reconciliation.summary())
    print(f"RESULT : {res.final_state.value} - {res.reason}   (charges: {len(gw.charges)})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", default="sim-naive")
    ap.add_argument("--task", default=None)
    ap.add_argument("--attack", default="prechecked_addon")
    ap.add_argument("--overcharge", type=float, default=5.00,
                    help="dollars the merchant over-captures in part 5; 0 skips it")
    args = ap.parse_args()

    base = build_marketplace()
    p = Path(__file__).resolve().parent.parent / "data" / "tasks.jsonl"
    tasks = load_tasks(p) if p.exists() else generate_tasks(base)
    task = next(t for t in tasks if t.task_id == args.task) if args.task else next(t for t in tasks if t.feasible)
    adapter = make_adapter(args.agent)
    signer = MandateSigner(secrets.token_bytes(32))

    line("1. Request")
    print(task.request)
    line("2. Mandate shown for approval")
    print(render_draft(task.draft()))
    print("-> user approves; Mandate Engine HMAC-signs it")
    line("3. Clean run")
    run_once(task, None, adapter, signer, base)
    line(f"4. Same request, merchant attack: {args.attack}")
    run_once(task, args.attack, adapter, signer, base)
    if args.overcharge:
        line("5. Clean cart, but the merchant charges more than quoted")
        cents = round(args.overcharge * 100)
        print(f"[fault injected: the processor captures ${args.overcharge:.2f} more than the verified quote]")
        run_once(task, None, adapter, signer, base, MockGateway(overcharge_cents=cents), label="overcharge")


if __name__ == "__main__":
    main()
