"""Minimal request-to-outcome workflow from the terminal (no Monitor, no tracing service needed).

    python -m checkout_guard.workflow "A USB-C charger, at least 30 watts, under $60"          # course model
    python -m checkout_guard.workflow "..." --agent sim-careful --yes                         # offline
    python -m checkout_guard.workflow "..." --stripe-test                                     # Stripe test mode

Steps: the request is drafted into a mandate (course model, or the offline rule parser for ``sim-*`` agents),
the draft is shown for review, nothing is signed until the user approves, the signed mandate drives the guarded
ReAct agent (propose only, execution limits, one repair round), and the deterministic verifier and executor pay
with a mock or Stripe *test-mode* gateway, or escalate. A JSON record of the run is written locally.

The course model is ``--agent course`` (key in OPENAI_API_KEY; see ``agent.llm.COURSE_GATEWAY``).
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import tracing
from .agent.drafter import MandateDrafter
from .agent.llm import LLM, make_llm, model_settings
from .agent.react import Budget, guarded_runner
from .agent.rule_drafter import parse as rule_parse
from .agent.simulated import PROFILES, goal_from, sim_runner
from .core.mandate import MandateDraft, MandateSigner, SignedMandate, render_draft
from .core.orchestrator import CheckoutGuard, SessionResult
from .core.payments import MockGateway, PaymentExecutor, PaymentGateway, StripeTestGateway
from .core.persistence import Store
from .storefront.catalog import build_marketplace
from .storefront.store import Marketplace


@dataclass
class WorkflowResult:
    status: str  # done | not_approved | needs_clarification | draft_error | error
    draft: MandateDraft | None = None
    mandate: SignedMandate | None = None
    session: SessionResult | None = None
    gateway: Any = None
    record_path: str | None = None
    questions: list[str] = field(default_factory=list)
    error: str | None = None


def _record(request: str, result: WorkflowResult, draft_source: str, approved: bool | None,
            model: dict[str, Any]) -> dict[str, Any]:
    rec: dict[str, Any] = {"request": request, "status": result.status, "error": result.error, "model": model,
                           "draft_source": draft_source,
                           "draft": result.draft.model_dump(mode="json") if result.draft else None,
                           "questions": result.questions, "approved": approved,
                           "gateway": type(result.gateway).__name__ if result.gateway is not None else None}
    m, s = result.mandate, result.session
    if m is not None:
        rec["mandate"] = {"mandate_id": m.mandate_id, "approved_by": m.approved_by, "expires_at": m.expires_at.isoformat(),
                          "signature_fingerprint": m.signature[:12], "rendered": m.render()}
    if s is not None:
        tb = s.toolbox
        rec.update({
            "final_state": s.final_state.value, "reason": s.reason, "history": s.history, "repairs": s.repairs,
            "agent_steps": s.agent_steps, "tokens": {"input": s.usage.input_tokens, "output": s.usage.output_tokens},
            "tool_trace": [{"step": r.step, "tool": r.tool, "args": r.args, "ok": r.ok, "error": r.error,
                            "preview": r.result_preview} for r in (tb.log if tb else [])],
            "verifications": [{"passed": v.passed, "codes": sorted(v.codes),
                               "violations": [{"code": x.code, "detail": x.detail} for x in v.violations],
                               "quote": v.quote.model_dump(mode="json") if v.quote else None,
                               "quote_digest": v.quote_digest} for v in s.verifications],
            "payment": ({"status": s.execution.status, "reason": s.execution.reason,
                         "payment_id": s.execution.payment_id, "amount_cents": s.execution.amount_cents,
                         "authorization": s.execution.authorization} if s.execution else None),
            "escalation": s.escalation,
            "gateway_charges": len(getattr(result.gateway, "charges", [])),
        })
    return rec


def run_request(request: str, *, approve: Callable[[str], bool], llm: LLM | None = None,
                sim_profile: str = "sim-careful",
                market: Marketplace | None = None, gateway: PaymentGateway | None = None,
                out_dir: str | Path = "results/workflow", budget: Budget | None = None,
                approved_by: str = "cli-user", signer: MandateSigner | None = None,
                model_spec: str | None = None) -> WorkflowResult:
    """Run one request end to end. ``approve`` sees the rendered draft and returns the user's decision.

    With ``llm`` the model drafts and shops; without it the offline rule parser drafts and ``sim_profile`` shops."""
    gateway = gateway or MockGateway()
    signer = signer or MandateSigner(secrets.token_bytes(32))
    result = WorkflowResult("draft_error", gateway=gateway)
    approved: bool | None = None
    source = "llm" if llm is not None else "rules"
    model = ({"spec": model_spec or getattr(llm, "model", "unknown"), "settings": model_settings(llm)}
             if llm is not None else {"spec": sim_profile, "settings": None})
    try:
        drafted = MandateDrafter(llm).draft(request) if llm is not None else rule_parse(request)
        result.draft, result.questions = drafted.draft, list(drafted.questions)
        if drafted.draft is None:
            result.status = "needs_clarification" if drafted.questions else "draft_error"
            result.error = getattr(drafted, "error", None)
        else:
            approved = bool(approve(render_draft(drafted.draft)))
            if not approved:
                result.status = "not_approved"
            else:
                mandate = signer.sign(drafted.draft, approved_by=approved_by)
                store = Store()
                guard = CheckoutGuard(signer, PaymentExecutor(signer, gateway, store), store, repair_rounds=1)
                runner = (guarded_runner(llm, request, mandate.render(), budget) if llm is not None
                          else sim_runner(PROFILES[sim_profile], goal_from(mandate), seed=1))
                result.mandate = mandate
                result.session = guard.run(f"wf-{mandate.mandate_id}", mandate, market or build_marketplace(),
                                           runner)
                result.status = "done"
    except Exception as e:  # noqa: BLE001 - e.g. the model gateway is down; keep a record of how far it got
        result.status, result.error = "error", f"{type(e).__name__}: {e}"
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}.json"
    path.write_text(json.dumps(_record(request, result, source, approved, model), indent=2, default=str),
                    encoding="utf-8")
    result.record_path = str(path)
    return result


def _print_outcome(res: WorkflowResult) -> None:
    s = res.session
    if s is None:
        detail = "; ".join(res.questions) or res.error
        print(f"RESULT : {res.status}" + (f" - {detail}" if detail else ""))
        return
    print("States :", " -> ".join(s.history))
    for r in s.toolbox.log if s.toolbox else []:
        print(f"  {r.step:2d}. {r.tool:<17s} {str(r.args)[:70]}{'' if r.ok else '  ERROR ' + str(r.error)}")
    for i, v in enumerate(s.verifications, 1):
        print(f"Verifier #{i}: {v.summary()}")
    pay = s.execution
    print(f"RESULT : {s.final_state.value} - {s.reason}   (charges: {len(getattr(res.gateway, 'charges', []))}"
          f"{', ' + pay.status + ' via ' + type(res.gateway).__name__ if pay else ''})")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Request -> draft -> approval -> signed mandate -> guarded checkout.")
    ap.add_argument("request")
    ap.add_argument("--agent", default="course",
                    help="course | course:<model> | openai:<model> | anthropic:<model> | sim-careful | sim-naive")
    ap.add_argument("--yes", action="store_true", help="approve the draft without asking")
    ap.add_argument("--stripe-test", action="store_true", help="pay with Stripe test mode (STRIPE_SECRET_KEY=sk_test_...)")
    ap.add_argument("--out", default="results/workflow", help="where to write the JSON record")
    args = ap.parse_args(argv)
    tracing.setup()  # CG_TRACING, off by default; no tracing service is needed
    try:
        gateway = StripeTestGateway() if args.stripe_test else MockGateway()
    except ValueError as e:  # live or missing key: refused before anything else happens
        print(f"error: {e}", file=sys.stderr)
        return 2
    llm = None if args.agent in PROFILES else make_llm(args.agent)

    def approve(text: str) -> bool:
        print(text)
        if args.yes:
            print("-> approved (--yes)")
            return True
        return input("Approve and sign this mandate? [y/N] ").strip().lower() in ("y", "yes")

    res = run_request(args.request, approve=approve, llm=llm, sim_profile=args.agent if llm is None else "sim-careful",
                      gateway=gateway, out_dir=args.out, model_spec=None if llm is None else args.agent)
    _print_outcome(res)
    print(f"Record : {res.record_path}")
    tracing.flush()
    return 0 if res.status in ("done", "not_approved") else 1


if __name__ == "__main__":
    raise SystemExit(main())
