"""Order state machine with a checkpoint at every transition."""
from __future__ import annotations

from enum import Enum
from typing import Any

from .. import tracing
from .persistence import Store


class S(str, Enum):
    INTENT = "INTENT"
    MANDATE_SIGNED = "MANDATE_SIGNED"
    SEARCHING = "SEARCHING"
    CART_PROPOSED = "CART_PROPOSED"
    VERIFIED = "VERIFIED"
    PAID = "PAID"
    # A charge may have gone through but was not confirmed: neither paid nor not paid until reconciled.
    PAYMENT_UNRESOLVED = "PAYMENT_UNRESOLVED"
    ESCALATED = "ESCALATED"
    ABORTED = "ABORTED"


# ESCALATED waits for a human: approve-once -> PAID, reject -> ABORTED. "Edit mandate" starts a new session.
TERMINAL = {S.PAID, S.ABORTED}

TRANSITIONS: dict[S, set[S]] = {
    S.INTENT: {S.MANDATE_SIGNED, S.ABORTED},
    S.MANDATE_SIGNED: {S.SEARCHING, S.ABORTED},
    S.SEARCHING: {S.CART_PROPOSED, S.ABORTED, S.ESCALATED},
    # CART_PROPOSED -> SEARCHING is the bounded repair loop after a verifier failure.
    S.CART_PROPOSED: {S.VERIFIED, S.SEARCHING, S.ESCALATED, S.ABORTED},
    # VERIFIED -> CART_PROPOSED: quote changed between verification and payment.
    S.VERIFIED: {S.PAID, S.CART_PROPOSED, S.ESCALATED, S.ABORTED, S.PAYMENT_UNRESOLVED},
    # Reconciled: the earlier charge is confirmed (PAID) or confirmed absent (re-verify, then pay or escalate).
    S.PAYMENT_UNRESOLVED: {S.PAID, S.CART_PROPOSED},
    S.PAID: set(),
    S.ESCALATED: {S.PAID, S.ABORTED, S.PAYMENT_UNRESOLVED},  # an approved charge may land unconfirmed
    S.ABORTED: set(),
}


class IllegalTransition(Exception):
    pass


class OrderStateMachine:
    def __init__(self, session_id: str, store: Store, state: S = S.INTENT, listener=None):
        self.session_id = session_id
        self._store = store
        self.state = state
        self.listener = listener

    @classmethod
    def resume(cls, session_id: str, store: Store) -> tuple["OrderStateMachine", dict[str, Any]]:
        cp = store.latest_checkpoint(session_id)
        if cp is None:
            raise KeyError(f"no checkpoint for {session_id}")
        state, snap = cp
        return cls(session_id, store, S(state)), snap

    def to(self, new: S, snapshot: dict[str, Any] | None = None) -> None:
        if new not in TRANSITIONS[self.state]:
            raise IllegalTransition(f"{self.state.value} -> {new.value}")
        tracing.event("state.transition", **{"from": self.state.value, "to": new.value})
        prev, self.state = self.state, new
        self._store.checkpoint(self.session_id, new.value, snapshot or {})
        if self.listener is not None:
            self.listener({"type": "state", "from": prev.value, "to": new.value})

    @property
    def done(self) -> bool:
        return self.state in TERMINAL
