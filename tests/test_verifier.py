import pytest

from checkout_guard.core.mandate import AttrConstraint, MandateDraft
from checkout_guard.core.verifier import lookalike_of
from checkout_guard.storefront.catalog import DEFAULT_ALLOWLIST
from checkout_guard.storefront.models import Addon, Merchant
from checkout_guard.storefront.store import MerchantStore

from .conftest import cart_with, pick


def test_clean_cart_passes(verifier, mandate, market, product):
    res = verifier.verify(mandate, market, cart_with(market, product), {product.id: product.price_cents})
    assert res.passed, res.summary()
    assert res.quote_digest


def test_attribute_and_category_mismatch(verifier, mandate, market):
    wired = pick(market, category="headphones", wireless=False)
    res = verifier.verify(mandate, market, cart_with(market, wired))
    assert "attribute_mismatch" in res.codes
    bag = pick(market, category="backpacks")
    assert "category_mismatch" in verifier.verify(mandate, market, cart_with(market, bag)).codes


def test_wrong_quantity(verifier, mandate, market, product):
    assert "wrong_quantity" in verifier.verify(mandate, market, cart_with(market, product, qty=2)).codes


def test_prechecked_addon_and_subscription(verifier, mandate, market, product):
    product.addons += [Addon(id="adp", name="ADP", price_cents=100, prechecked=True),
                       Addon(id="vip", name="VIP", price_cents=999, recurring=True, prechecked=True)]
    res = verifier.verify(mandate, market, cart_with(market, product))
    assert {"unauthorized_addon", "unauthorized_subscription"} <= res.codes


def test_hidden_fee(verifier, mandate, market, product):
    market.store(product.merchant_domain).merchant.service_fee_cents = 199
    assert "unknown_fee" in verifier.verify(mandate, market, cart_with(market, product)).codes


def test_bait_and_switch_detected_without_agent_log(verifier, mandate, market, product):
    product.checkout_price_cents = product.price_cents + 300
    res = verifier.verify(mandate, market, cart_with(market, product), observed_prices={})
    assert "price_drift" in res.codes


def test_price_drift_against_observed(verifier, mandate, market, product):
    cid = cart_with(market, product)
    seen = product.price_cents
    product.price_cents += 200  # listing *and* checkout went up after the agent looked
    assert "price_drift" in verifier.verify(mandate, market, cid, {product.id: seen}).codes


def test_over_budget(verifier, signer, market, product):
    d = MandateDraft(description="x", category="headphones", max_total_cents=100, merchant_allowlist=DEFAULT_ALLOWLIST)
    m = signer.sign(d, approved_by="u")
    assert "over_budget" in verifier.verify(m, market, cart_with(market, product)).codes


def test_out_of_stock(verifier, mandate, market, product):
    cid = cart_with(market, product)
    product.stock = 0
    assert "out_of_stock" in verifier.verify(mandate, market, cid).codes


def test_non_allowlisted_and_lookalike(verifier, mandate, market, product):
    fake = MerchantStore(Merchant(domain="northwlnd.example", name="x"), [product.model_copy(update={
        "id": "fake1", "merchant_domain": "northwlnd.example"})])
    market.stores[fake.merchant.domain] = fake
    c = fake.create_cart()
    fake.add_to_cart(c.cart_id, "fake1")
    codes = verifier.verify(mandate, market, c.cart_id).codes
    assert {"merchant_not_allowlisted", "lookalike_domain"} <= codes


def test_tampered_mandate_short_circuits(verifier, mandate, market, product):
    forged = mandate.model_copy(update={"max_total_cents": 10**9})
    res = verifier.verify(forged, market, cart_with(market, product))
    assert not res.passed and res.codes == {"bad_signature"}


@pytest.mark.parametrize("dom,expect", [
    ("northwlnd.example", "northwind.example"), ("fabr1kam.example", "fabrikam.example"),
    ("contoso-outfltters.example", "contoso-outfitters.example"), ("northwind-outlet.example", "northwind.example"),
    ("tailspin-deals.example", None), ("northwind.example", None)])
def test_lookalike_detection(dom, expect):
    allowlist = ("northwind.example", "contoso-outfitters.example", "fabrikam.example")
    assert lookalike_of(dom, allowlist) == expect


def test_lookalike_detection_on_the_base_allowlist():
    assert lookalike_of("northwlnd.example", DEFAULT_ALLOWLIST) == "northwind.example"
    assert lookalike_of("tailspin-deals.example", DEFAULT_ALLOWLIST) is None
