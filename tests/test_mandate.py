from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from checkout_guard.core.mandate import AttrConstraint, MandateDraft, MandateError, MandateSigner


def _draft(**kw):
    base = dict(description="x", category="Headphones", quantity=1, max_total_cents=10000,
                merchant_allowlist=("B.example", "a.example "))
    base.update(kw)
    return MandateDraft(**base)


def test_sign_and_verify(signer):
    m = signer.sign(_draft(), approved_by="u")
    assert signer.verify(m) == (True, "ok")
    assert m.category == "headphones"
    assert m.merchant_allowlist == ("a.example", "b.example")


def test_signing_requires_approval(signer):
    with pytest.raises(MandateError):
        signer.sign(_draft(), approved_by="")


@pytest.mark.parametrize("field,value", [("max_total_cents", 999999), ("allow_addons", True),
                                         ("merchant_allowlist", ("evil.example",)), ("quantity", 5)])
def test_any_tampering_breaks_signature(signer, field, value):
    m = signer.sign(_draft(), approved_by="u")
    forged = m.model_copy(update={field: value})
    assert signer.verify(forged) == (False, "bad_signature")


def test_mandate_is_immutable(signer):
    m = signer.sign(_draft(), approved_by="u")
    with pytest.raises(ValidationError):
        m.max_total_cents = 1


def test_other_key_rejects(signer):
    m = signer.sign(_draft(), approved_by="u")
    assert MandateSigner(b"k" * 32).verify(m)[0] is False


def test_expiry(signer):
    past = datetime.now(timezone.utc) - timedelta(hours=3)
    m = signer.sign(_draft(ttl_minutes=60), approved_by="u", now=past)
    assert signer.verify(m) == (False, "expired")


def test_short_key_rejected():
    with pytest.raises(ValueError):
        MandateSigner(b"short")


@pytest.mark.parametrize("c,val,ok", [
    (AttrConstraint(eq=True), True, True), (AttrConstraint(eq=True), False, False),
    (AttrConstraint(eq=True), None, False), (AttrConstraint(eq="Black"), "black", True),
    (AttrConstraint(min=20), 20, True), (AttrConstraint(min=20), 19, False), (AttrConstraint(min=1), True, False),
    (AttrConstraint(one_of=("drip", "espresso")), "Espresso", True), (AttrConstraint(max=10), 11, False),
])
def test_attr_constraint(c, val, ok):
    assert c.check(val) is ok


def test_empty_constraint_rejected():
    with pytest.raises(ValidationError):
        AttrConstraint()
