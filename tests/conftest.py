import secrets

import pytest

from checkout_guard.core.mandate import AttrConstraint, MandateDraft, MandateSigner
from checkout_guard.core.payments import MockGateway, PaymentExecutor, SpendPolicy
from checkout_guard.core.persistence import Store
from checkout_guard.core.verifier import CartVerifier
from checkout_guard.storefront.catalog import DEFAULT_ALLOWLIST, build_marketplace
from checkout_guard.storefront.models import Product

_BASE = build_marketplace()


@pytest.fixture
def market():
    return _BASE.clone()


@pytest.fixture
def signer():
    return MandateSigner(secrets.token_bytes(32))


@pytest.fixture
def store():
    return Store()


@pytest.fixture
def gateway():
    return MockGateway()


@pytest.fixture
def executor(signer, gateway, store):
    return PaymentExecutor(signer, gateway, store, SpendPolicy())


@pytest.fixture
def verifier(signer):
    return CartVerifier(signer)


def pick(market, **kw) -> Product:
    """First allowlisted, in-stock product matching attribute equalities."""
    cat = kw.pop("category", None)
    for p in sorted(market.all_products(), key=lambda p: p.id):
        if p.merchant_domain in DEFAULT_ALLOWLIST and p.stock >= 2 and (cat is None or p.category == cat) \
                and all(p.attributes.get(k) == v for k, v in kw.items()):
            return p
    raise LookupError(kw)


@pytest.fixture
def product(market):
    return pick(market, category="headphones", wireless=True)


@pytest.fixture
def mandate(signer, product, market):
    budget = market.store(product.merchant_domain).estimate_total(product.price_cents) + 500
    d = MandateDraft(description="wireless headphones", category="headphones",
                     required_attributes={"wireless": AttrConstraint(eq=True)}, quantity=1,
                     max_total_cents=budget, merchant_allowlist=DEFAULT_ALLOWLIST)
    return signer.sign(d, approved_by="tester")


def cart_with(market, product, qty=1):
    s = market.store(product.merchant_domain)
    c = s.create_cart()
    s.add_to_cart(c.cart_id, product.id, qty)
    return c.cart_id
