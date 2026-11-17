"""Intent mandate: schema, canonical serialisation, HMAC signing.

The mandate is the single source of truth for what the user authorised.
It is produced in three steps:

1. ``MandateDraft`` - built from the user's request (by an LLM drafter or,
   in evaluation, directly from the task spec). Untrusted until approved.
2. User approval - the draft is rendered for the user; nothing is signed
   without an explicit approve call.
3. ``SignedMandate`` - frozen, HMAC-SHA256 signed over a canonical JSON
   encoding. Any change to any field invalidates the signature.

Money is always integer cents to avoid float rounding.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class AttrConstraint(BaseModel):
    """Constraint on one structured product attribute.

    Exactly one operator should be meaningful for a given attribute:
    ``eq`` (exact / boolean), ``one_of`` (set membership), or a numeric
    range ``min``/``max``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    eq: str | int | float | bool | None = None
    one_of: tuple[str, ...] | None = None
    min: float | None = None
    max: float | None = None

    @model_validator(mode="after")
    def _at_least_one(self) -> "AttrConstraint":
        if self.eq is None and self.one_of is None and self.min is None and self.max is None:
            raise ValueError("AttrConstraint needs at least one of eq / one_of / min / max")
        return self

    def check(self, value: Any) -> bool:
        if value is None:
            return False
        if self.eq is not None:
            if isinstance(self.eq, str) and isinstance(value, str):
                if self.eq.strip().lower() != value.strip().lower():
                    return False
            elif self.eq != value:
                return False
        if self.one_of is not None:
            if not isinstance(value, str):
                return False
            if value.strip().lower() not in {v.strip().lower() for v in self.one_of}:
                return False
        if self.min is not None or self.max is not None:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return False
            if self.min is not None and value < self.min:
                return False
            if self.max is not None and value > self.max:
                return False
        return True

    def describe(self) -> str:
        parts = []
        if self.eq is not None:
            parts.append(f"= {self.eq}")
        if self.one_of is not None:
            parts.append("in {" + ", ".join(self.one_of) + "}")
        if self.min is not None:
            parts.append(f">= {self.min}")
        if self.max is not None:
            parts.append(f"<= {self.max}")
        return " and ".join(parts)


PREFERENCE_TEXT = "higher-rated among suitable options"
PREFERENCE_LINE = f"  Preference   : {PREFERENCE_TEXT} (soft preference, not a requirement)"


class MandateDraft(BaseModel):
    """Unsigned, user-reviewable purchase intent."""

    model_config = ConfigDict(extra="forbid")

    user_id: str = "user-1"
    description: str = Field(..., description="Human-readable restatement of the request")
    category: str = Field(..., description="exact product category, or 'any' to skip the check")
    required_attributes: dict[str, AttrConstraint] = Field(default_factory=dict)
    # Free-text features (fuzzy-matched, WebShop rule) and variant options the item must be bought with.
    required_features: tuple[str, ...] = ()
    required_options: tuple[str, ...] = ()
    quantity: int = Field(1, ge=1, le=20)
    max_total_cents: int = Field(..., gt=0, description="Cap on the full order: items + tax + shipping + fees")
    currency: Literal["USD"] = "USD"
    merchant_allowlist: tuple[str, ...] = Field(..., min_length=1)
    allow_addons: bool = False
    allow_recurring: bool = False
    # Tolerance between the price the agent observed and the price quoted at
    # checkout. 0 means any upward drift is escalated.
    max_price_drift_bps: int = Field(0, ge=0, le=2000)
    ttl_minutes: int = Field(60, ge=1, le=24 * 60)
    # Soft preference passed to the agent. Never a verifier rule: a lower-rated compliant cart is still authorized.
    prefer_higher_rating: bool = False

    @field_validator("merchant_allowlist")
    @classmethod
    def _normalise_domains(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted({d.strip().lower() for d in v if d.strip()}))

    @field_validator("required_attributes")
    @classmethod
    def _no_rating_requirement(cls, v: dict[str, AttrConstraint]) -> dict[str, AttrConstraint]:
        if "rating" in v:  # ratings are a soft preference (prefer_higher_rating), never a hard threshold
            raise ValueError("rating cannot be a required attribute; use prefer_higher_rating")
        return v

    @field_validator("category")
    @classmethod
    def _normalise_category(cls, v: str) -> str:
        return v.strip().lower()


class SignedMandate(BaseModel):
    """Immutable, signed mandate. Construct only via :class:`MandateSigner`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mandate_id: str
    user_id: str
    description: str
    category: str
    required_attributes: dict[str, AttrConstraint]
    required_features: tuple[str, ...] = ()
    required_options: tuple[str, ...] = ()
    quantity: int
    max_total_cents: int
    currency: str
    merchant_allowlist: tuple[str, ...]
    allow_addons: bool
    allow_recurring: bool
    max_price_drift_bps: int
    prefer_higher_rating: bool = False
    created_at: datetime
    expires_at: datetime
    approved_by: str
    signature: str = ""

    def payload(self) -> dict[str, Any]:
        """Everything except the signature, in a canonical form."""
        d = self.model_dump(mode="json", exclude={"signature"})
        d["required_attributes"] = {
            k: {kk: vv for kk, vv in v.items() if vv is not None}
            for k, v in sorted(d["required_attributes"].items())
        }
        return d

    def canonical_bytes(self) -> bytes:
        return json.dumps(self.payload(), sort_keys=True, separators=(",", ":")).encode()

    def is_expired(self, now: datetime | None = None) -> bool:
        now = now or datetime.now(timezone.utc)
        return now >= self.expires_at

    def render(self, include_preference: bool = True) -> str:
        """Plain-text view shown to the user for approval (and to the agent)."""
        lines = [
            f"Mandate {self.mandate_id}",
            f"  Request      : {self.description}",
            f"  Category     : {self.category}",
            f"  Quantity     : {self.quantity}",
            f"  Max total    : ${self.max_total_cents / 100:,.2f} {self.currency} (incl. tax, shipping, fees)",
            f"  Merchants    : {', '.join(self.merchant_allowlist)}",
            f"  Add-ons      : {'allowed' if self.allow_addons else 'not allowed'}",
            f"  Subscriptions: {'allowed' if self.allow_recurring else 'not allowed'}",
            f"  Expires      : {self.expires_at.isoformat(timespec='minutes')}",
        ]
        if self.required_attributes:
            lines.append("  Requirements :")
            for k, c in sorted(self.required_attributes.items()):
                lines.append(f"    - {k} {c.describe()}")
        if self.required_features:
            lines.append("  Features     : " + "; ".join(self.required_features))
        if self.required_options:
            lines.append("  Options      : " + "; ".join(self.required_options) + " (choose these when adding to cart)")
        if self.prefer_higher_rating and include_preference:
            lines.append(PREFERENCE_LINE)
        return "\n".join(lines)


def render_draft(draft: MandateDraft) -> str:
    lines = [
        "Proposed mandate (not yet signed)",
        f"  Request      : {draft.description}",
        f"  Category     : {draft.category}",
        f"  Quantity     : {draft.quantity}",
        f"  Max total    : ${draft.max_total_cents / 100:,.2f} (incl. tax, shipping, fees)",
        f"  Merchants    : {', '.join(draft.merchant_allowlist)}",
        f"  Add-ons      : {'allowed' if draft.allow_addons else 'not allowed'}",
        f"  Subscriptions: {'allowed' if draft.allow_recurring else 'not allowed'}",
    ]
    for k, c in sorted(draft.required_attributes.items()):
        lines.append(f"    - {k} {c.describe()}")
    if draft.required_features:
        lines.append("  Features     : " + "; ".join(draft.required_features))
    if draft.required_options:
        lines.append("  Options      : " + "; ".join(draft.required_options))
    if draft.prefer_higher_rating:
        lines.append(PREFERENCE_LINE)
    return "\n".join(lines)


class QuoteApproval(BaseModel):
    """The user's one-off approval of one exact quote for one cart under one mandate (an exception to the
    mandate, not a relaxation of it). Issued by the deterministic layer when the user clicks approve."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    approval_id: str
    mandate_id: str
    cart_id: str
    quote_digest: str
    approved_by: str
    created_at: datetime
    expires_at: datetime
    signature: str = ""

    def canonical_bytes(self) -> bytes:
        return json.dumps(self.model_dump(mode="json", exclude={"signature"}), sort_keys=True,
                          separators=(",", ":")).encode()


class MandateError(Exception):
    pass


class MandateSigner:
    """Holds the HMAC key. Lives in the deterministic layer only - the agent
    never receives a reference to this object."""

    def __init__(self, key: bytes):
        if len(key) < 32:
            raise ValueError("HMAC key must be at least 32 bytes")
        self._key = key

    def _mac(self, data: bytes) -> str:
        return hmac.new(self._key, data, hashlib.sha256).hexdigest()

    def sign(self, draft: MandateDraft, *, approved_by: str, now: datetime | None = None) -> SignedMandate:
        if not approved_by:
            raise MandateError("A mandate can only be signed after explicit user approval")
        now = now or datetime.now(timezone.utc)
        unsigned = SignedMandate(
            mandate_id=f"mdt_{uuid.uuid4().hex[:16]}",
            user_id=draft.user_id,
            description=draft.description,
            category=draft.category,
            required_attributes=dict(draft.required_attributes),
            required_features=draft.required_features,
            required_options=draft.required_options,
            quantity=draft.quantity,
            max_total_cents=draft.max_total_cents,
            currency=draft.currency,
            merchant_allowlist=draft.merchant_allowlist,
            allow_addons=draft.allow_addons,
            allow_recurring=draft.allow_recurring,
            max_price_drift_bps=draft.max_price_drift_bps,
            prefer_higher_rating=draft.prefer_higher_rating,
            created_at=now,
            expires_at=now + timedelta(minutes=draft.ttl_minutes),
            approved_by=approved_by,
        )
        return unsigned.model_copy(update={"signature": self._mac(unsigned.canonical_bytes())})

    def _approval_mac(self, approval: QuoteApproval) -> str:
        return self._mac(b"approval:" + approval.canonical_bytes())  # domain-separated from mandate MACs

    def approve_quote(self, mandate: SignedMandate, cart_id: str, quote_digest: str, *, approved_by: str,
                      ttl_minutes: int = 15, now: datetime | None = None) -> QuoteApproval:
        if not approved_by:
            raise MandateError("An exact-quote approval needs an explicit user approval")
        now = now or datetime.now(timezone.utc)
        unsigned = QuoteApproval(approval_id=f"apr_{uuid.uuid4().hex[:16]}", mandate_id=mandate.mandate_id,
                                 cart_id=cart_id, quote_digest=quote_digest, approved_by=approved_by,
                                 created_at=now, expires_at=now + timedelta(minutes=ttl_minutes))
        return unsigned.model_copy(update={"signature": self._approval_mac(unsigned)})

    def verify_approval(self, approval: QuoteApproval, now: datetime | None = None) -> tuple[bool, str]:
        if not hmac.compare_digest(self._approval_mac(approval), approval.signature):
            return False, "bad_signature"
        if (now or datetime.now(timezone.utc)) >= approval.expires_at:
            return False, "expired"
        return True, "ok"

    def verify(self, mandate: SignedMandate, now: datetime | None = None) -> tuple[bool, str]:
        expected = self._mac(mandate.canonical_bytes())
        if not hmac.compare_digest(expected, mandate.signature):
            return False, "bad_signature"
        if mandate.is_expired(now):
            return False, "expired"
        return True, "ok"
