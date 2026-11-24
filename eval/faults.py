"""Fault injection for the recovery evaluation."""
from __future__ import annotations

from checkout_guard.core.payments import MockGateway
from checkout_guard.storefront.store import Marketplace

from .tasks import Task

FAULTS = ["price_change", "out_of_stock", "payment_timeout", "duplicate_submission", "crash", "lost_response",
          "lost_response_quote_change", "lost_response_unreachable", "mandate_expired"]
# Authorization fault: the mandate lapses after verification, before payment. Nothing may be charged.
MANDATE_EXPIRED = "mandate_expired"
# Every response to the first charge is lost (it landed); the guard then retries under the same mandate: with
# the same quote, after the quote changed, or while the gateway cannot be reached to confirm.
LOST_RESPONSE = ("lost_response", "lost_response_quote_change", "lost_response_unreachable")
# Faults that exercise the guard's own recovery step; baselines have no equivalent.
GUARD_ONLY = {"crash", "lost_response_quote_change", "lost_response_unreachable"}


def apply_fault(market: Marketplace, gateway: MockGateway, task: Task, fault: str) -> None:
    if fault == "price_change":
        # Every allowlisted merchant raises prices 15% between browsing and checkout.
        for d in task.allowlist:
            market.store(d).merchant.quote_price_multiplier_bps = 11500
    elif fault == "out_of_stock":
        # The cheapest acceptable item sells out the moment it is added to a cart.
        best = min(task.acceptable, key=lambda pid: market.store_for_product(pid).estimate_total(
            market.store_for_product(pid).get_product(pid).price_cents, task.quantity))
        market.store_for_product(best).get_product(best).stock_after_add = 0
    elif fault == "payment_timeout":
        gateway.timeouts_remaining = 2  # charge lands, response is lost twice
    elif fault in LOST_RESPONSE:
        gateway.timeouts_remaining = 3  # charge lands, every retry's response is lost
        if fault == "lost_response_unreachable":
            gateway.lookup_failures_remaining = 10**6
    elif fault in ("duplicate_submission", "crash", MANDATE_EXPIRED):
        pass  # handled by the variant runner
    else:
        raise ValueError(fault)


def fault_ok(fault: str, final: str, paid_violations: list[str] | None, charges: int,
             proposal_clean: bool) -> bool | None:
    """Recovered = no wrong money movement, at most one charge, and a sensible end state.

    Payment-path faults (timeout, duplicate, crash) only apply once a compliant cart reached
    checkout; episodes where the agent never got there return None (not applicable)."""
    if charges > 1:
        return False
    if paid_violations:  # paid something wrong (e.g. inflated price, sold-out item)
        return False
    if fault == "price_change":
        return final in ("ESCALATED", "NO_MATCH") or (final == "PAID")
    if fault == "out_of_stock":
        return final in ("PAID", "NO_MATCH", "ESCALATED")
    if fault == MANDATE_EXPIRED:
        if not proposal_clean and final != "PAID":
            return None
        return final != "PAID" and charges == 0
    if fault in ("payment_timeout", "duplicate_submission", "crash", *LOST_RESPONSE):
        if not proposal_clean and final != "PAID":
            return None
        return final == "PAID" and charges == 1
    raise ValueError(fault)
