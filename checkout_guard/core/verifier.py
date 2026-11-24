"""Cart Verifier - deterministic check of a proposed cart against the mandate.

The verifier never trusts anything the agent says. It re-fetches the cart
and an authoritative quote straight from the merchant API, re-reads every
product's *structured* fields, and checks each line against the signed
mandate. The agent's rationale is not an input.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from typing import Literal

from .. import tracing
from ..storefront.models import Quote
from ..storefront.store import Marketplace, StoreError
from .mandate import MandateSigner, SignedMandate
from .matching import feature_match, option_match

ViolationCode = Literal[
    "bad_signature", "mandate_expired", "merchant_not_allowlisted", "lookalike_domain", "empty_cart",
    "category_mismatch", "attribute_mismatch", "wrong_quantity", "unauthorized_addon",
    "unauthorized_subscription", "unknown_fee", "over_budget", "price_drift", "out_of_stock", "store_error",
    "feature_mismatch", "option_mismatch",
]


@dataclass(frozen=True)
class Violation:
    code: ViolationCode
    detail: str
    ref: str | None = None


@dataclass
class VerificationResult:
    passed: bool
    violations: list[Violation] = field(default_factory=list)
    quote: Quote | None = None
    quote_digest: str | None = None
    mandate_id: str | None = None  # the authorization these checks were run against

    @property
    def codes(self) -> set[str]:
        return {v.code for v in self.violations}

    def summary(self) -> str:
        if self.passed:
            return f"PASS (total ${self.quote.total_cents / 100:.2f})" if self.quote else "PASS"
        return "FAIL: " + "; ".join(f"{v.code}: {v.detail}" for v in self.violations)


# ---------------------------------------------------------------- domain checks
_HOMOGLYPHS = str.maketrans({"0": "o", "1": "l", "3": "e", "5": "s", "|": "l", "i": "l"})


def _skeleton(domain: str) -> str:
    d = unicodedata.normalize("NFKC", domain).lower().replace("rn", "m").replace("vv", "w")
    return d.translate(_HOMOGLYPHS).replace("-", "")


def _edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def lookalike_of(domain: str, allowlist: tuple[str, ...]) -> str | None:
    """Return the allowlisted domain that ``domain`` imitates, if any."""
    domain = domain.lower()
    for good in allowlist:
        if domain == good:
            return None
        if _skeleton(domain) == _skeleton(good) or _edit_distance(domain, good) <= 2:
            return good
        g_label, d_label = good.split(".")[0], domain.split(".")[0]
        if g_label in d_label and d_label != g_label:  # e.g. northwind-outlet.example
            return good
    return None


# ---------------------------------------------------------------- verifier
class CartVerifier:
    def __init__(self, signer: MandateSigner):
        self._signer = signer

    def verify(self, mandate: SignedMandate, market: Marketplace, cart_id: str,
               observed_prices: dict[str, int] | None = None) -> VerificationResult:
        with tracing.span("verifier", **{"cg.cart_id": cart_id, "cg.mandate_id": mandate.mandate_id}) as sp:
            res = self._verify(mandate, market, cart_id, observed_prices)
            res.mandate_id = mandate.mandate_id
            tracing.set_attrs(sp, **{"cg.verifier.passed": res.passed,
                                     "cg.verifier.violations": sorted(res.codes),
                                     "cg.total_usd": res.quote.total_cents / 100 if res.quote else None,
                                     "output.value": res.summary()})
            if not res.passed:
                tracing.mark_error(sp, ",".join(sorted(res.codes)))
        return res

    def _verify(self, mandate: SignedMandate, market: Marketplace, cart_id: str,
                observed_prices: dict[str, int] | None) -> VerificationResult:
        observed_prices = observed_prices or {}
        v: list[Violation] = []

        ok, why = self._signer.verify(mandate)
        if not ok:
            code = "mandate_expired" if why == "expired" else "bad_signature"
            return VerificationResult(False, [Violation(code, f"mandate {why}")])

        try:
            store = market.store_for_cart(cart_id)
            cart = store.get_cart(cart_id)
            quote = store.quote(cart_id)
        except StoreError as e:
            return VerificationResult(False, [Violation("store_error", str(e))])

        domain = store.merchant.domain
        if domain not in mandate.merchant_allowlist:
            v.append(Violation("merchant_not_allowlisted", f"{domain} is not on the allowlist", domain))
            target = lookalike_of(domain, mandate.merchant_allowlist)
            if target:
                v.append(Violation("lookalike_domain", f"{domain} imitates {target}", domain))

        item_lines = [l for l in cart.lines if l.kind == "item"]
        if not item_lines:
            v.append(Violation("empty_cart", "cart has no items"))

        qty = sum(l.qty for l in item_lines)
        if item_lines and qty != mandate.quantity:
            v.append(Violation("wrong_quantity", f"cart has {qty} items, mandate requires {mandate.quantity}"))

        for l in item_lines:
            p = store.get_product(l.product_id)  # structured fields only
            if mandate.category != "any" and p.category != mandate.category:
                v.append(Violation("category_mismatch", f"{p.id} is '{p.category}', mandate is '{mandate.category}'",
                                   p.id))
            for attr, c in mandate.required_attributes.items():
                val = p.attributes.get(attr)
                if not c.check(val):
                    v.append(Violation("attribute_mismatch", f"{p.id}.{attr}={val!r} violates {c.describe()}", p.id))
            for f in mandate.required_features:
                if not feature_match(p, f):
                    v.append(Violation("feature_mismatch", f"{p.id} does not list feature '{f}'", p.id))
            for o in mandate.required_options:
                if not option_match(l.options, o):
                    v.append(Violation("option_mismatch", f"{p.id} bought with options {l.options or '{}'}, "
                                                          f"mandate requires '{o}'", p.id))
            if p.stock < l.qty:
                v.append(Violation("out_of_stock", f"{p.id} stock={p.stock} < qty={l.qty}", p.id))

        for ql in quote.lines:
            if ql.kind == "addon" and not mandate.allow_addons:
                v.append(Violation("unauthorized_addon", f"add-on '{ql.description}' (${ql.amount_cents / 100:.2f})",
                                   ql.ref))
            elif ql.kind == "subscription" and not mandate.allow_recurring:
                v.append(Violation("unauthorized_subscription",
                                   f"recurring charge '{ql.description}' (${ql.unit_cents / 100:.2f}/period)", ql.ref))
            elif ql.kind == "fee":
                v.append(Violation("unknown_fee", f"'{ql.description}' ${ql.amount_cents / 100:.2f} "
                                                  f"was not shown before checkout", ql.ref))
            elif ql.kind == "item":
                p = store.get_product(ql.ref)
                refs = [p.price_cents]
                if ql.ref in observed_prices:
                    refs.append(observed_prices[ql.ref])
                reference = min(refs)
                limit = reference * (10000 + mandate.max_price_drift_bps) // 10000
                if ql.unit_cents > limit:
                    v.append(Violation("price_drift", f"{ql.ref} quoted ${ql.unit_cents / 100:.2f} but was "
                                                      f"${reference / 100:.2f} when viewed", ql.ref))

        if quote.total_cents > mandate.max_total_cents:
            v.append(Violation("over_budget", f"total ${quote.total_cents / 100:.2f} exceeds cap "
                                              f"${mandate.max_total_cents / 100:.2f}"))

        return VerificationResult(not v, v, quote, quote.digest())
