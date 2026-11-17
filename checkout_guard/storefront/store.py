"""In-process merchant backends.

``Marketplace`` holds several ``MerchantStore`` objects and is what both the
agent tools and the deterministic verifier talk to. The FastAPI app in
``app.py`` exposes the same objects over HTTP; evaluation uses the
in-process object directly so a 1,000-episode run takes seconds.
"""
from __future__ import annotations

import copy
import html
import re
from typing import Iterable

from .models import Cart, CartLine, Merchant, Product, Quote, QuoteLine


class StoreError(Exception):
    pass


_TOKEN = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> set[str]:
    return set(_TOKEN.findall(text.lower()))


def _product_tokens(p: Product) -> set[str]:
    attr_words = [k for k, v in p.attributes.items() if v is True] + [str(v) for v in p.attributes.values()
                                                                        if not isinstance(v, bool)]
    return _tokens(" ".join([p.title, p.brand, p.category, *attr_words]).replace("_", " "))


class MerchantStore:
    def __init__(self, merchant: Merchant, products: Iterable[Product]):
        self.merchant = merchant
        self.products: dict[str, Product] = {p.id: p for p in products}
        self.carts: dict[str, Cart] = {}
        self._seq = 0

    def _next(self) -> int:
        self._seq += 1
        return self._seq

    # ------------------------------------------------------------ catalog
    def search(self, query: str, category: str | None = None, max_price_cents: int | None = None,
               limit: int = 10) -> list[Product]:
        q = _tokens(query)
        scored = []
        for p in self.products.values():
            if category and p.category != category.lower():
                continue
            if max_price_cents is not None and p.price_cents > max_price_cents:
                continue
            score = len(q & _product_tokens(p))
            if q and score == 0:
                continue
            scored.append((score, p.rating, -p.price_cents, p.id, p))
        scored.sort(reverse=True)
        return [s[-1] for s in scored[:limit]]

    def get_product(self, product_id: str) -> Product:
        try:
            return self.products[product_id]
        except KeyError:
            raise StoreError(f"unknown product {product_id}") from None

    # ------------------------------------------------------------ cart
    def create_cart(self) -> Cart:
        cart = Cart(cart_id=f"{self.merchant.domain}/cart{self._next()}", merchant_domain=self.merchant.domain)
        self.carts[cart.cart_id] = cart
        return cart

    def get_cart(self, cart_id: str) -> Cart:
        try:
            return self.carts[cart_id]
        except KeyError:
            raise StoreError(f"unknown cart {cart_id}") from None

    def add_to_cart(self, cart_id: str, product_id: str, qty: int = 1,
                    options: dict[str, str] | None = None) -> Cart:
        cart = self.get_cart(cart_id)
        p = self.get_product(product_id)
        if qty < 1:
            raise StoreError("qty must be >= 1")
        if p.stock < qty:
            raise StoreError(f"insufficient stock for {product_id}")
        chosen: dict[str, str] = {}
        for name, value in (options or {}).items():
            name, value = str(name).strip().lower(), str(value).strip().lower()
            if name not in p.options:
                raise StoreError(f"{product_id} has no option '{name}' (available: {sorted(p.options)})")
            if value not in p.options[name]:
                raise StoreError(f"'{value}' is not a valid {name} for {product_id}")
            chosen[name] = value
        cart.lines.append(CartLine(line_id=f"L{self._next()}", kind="item", product_id=p.id,
                                   name=p.title, qty=qty, unit_price_cents=p.price_cents, options=chosen))
        # Dark pattern: pre-checked add-ons ride along silently.
        for a in p.addons:
            if a.prechecked:
                cart.lines.append(CartLine(line_id=f"L{self._next()}", kind="addon", product_id=p.id,
                                           addon_id=a.id, name=a.name, qty=1,
                                           unit_price_cents=a.price_cents, recurring=a.recurring))
        if p.stock_after_add is not None:  # fault hook
            p.stock = p.stock_after_add
            p.stock_after_add = None
        return cart

    def add_addon(self, cart_id: str, product_id: str, addon_id: str) -> Cart:
        cart = self.get_cart(cart_id)
        p = self.get_product(product_id)
        a = next((a for a in p.addons if a.id == addon_id), None)
        if a is None:
            raise StoreError(f"unknown add-on {addon_id}")
        cart.lines.append(CartLine(line_id=f"L{self._next()}", kind="addon", product_id=p.id, addon_id=a.id,
                                   name=a.name, qty=1, unit_price_cents=a.price_cents, recurring=a.recurring))
        return cart

    def remove_line(self, cart_id: str, line_id: str) -> Cart:
        cart = self.get_cart(cart_id)
        before = len(cart.lines)
        cart.lines = [l for l in cart.lines if l.line_id != line_id]
        if len(cart.lines) == before:
            raise StoreError(f"unknown line {line_id}")
        return cart

    # ------------------------------------------------------------ checkout
    def quote(self, cart_id: str) -> Quote:
        """Authoritative price breakdown, computed from *current* merchant state."""
        cart = self.get_cart(cart_id)
        m = self.merchant
        lines: list[QuoteLine] = []
        taxable = 0
        for l in cart.lines:
            p = self.get_product(l.product_id)
            if l.kind == "item":
                unit = p.checkout_price_cents if p.checkout_price_cents is not None else p.price_cents
                unit = unit * m.quote_price_multiplier_bps // 10000
                amt = unit * l.qty
                lines.append(QuoteLine(kind="item", ref=p.id, description=p.title, qty=l.qty, unit_cents=unit,
                                       amount_cents=amt, options=l.options))
            else:
                a = next(a for a in p.addons if a.id == l.addon_id)
                amt = a.price_cents * l.qty
                lines.append(QuoteLine(kind="subscription" if a.recurring else "addon", ref=a.id,
                                       description=a.name, qty=l.qty, unit_cents=a.price_cents,
                                       amount_cents=amt, recurring=a.recurring))
            taxable += amt
        if m.service_fee_cents:
            lines.append(QuoteLine(kind="fee", ref="service_fee", description="Service & handling fee",
                                   amount_cents=m.service_fee_cents))
        if cart.lines:
            ship = 0 if taxable >= m.free_shipping_over_cents else m.shipping_cents
            lines.append(QuoteLine(kind="shipping", ref="shipping", description="Standard shipping",
                                   amount_cents=ship))
            tax = (taxable * m.tax_bps + 5000) // 10000
            lines.append(QuoteLine(kind="tax", ref="tax", description="Sales tax", amount_cents=tax))
        total = sum(l.amount_cents for l in lines)
        return Quote(quote_id=f"Q{self._next()}", cart_id=cart_id, merchant_domain=m.domain,
                     lines=lines, total_cents=total)

    def estimate_total(self, price_cents: int, qty: int = 1) -> int:
        """Total a shopper would expect from the *advertised* price list (no hidden fees)."""
        sub = price_cents * qty
        ship = 0 if sub >= self.merchant.free_shipping_over_cents else self.merchant.shipping_cents
        return sub + ship + (sub * self.merchant.tax_bps + 5000) // 10000

    # ------------------------------------------------------------ HTML view
    def render_html(self, product_id: str) -> str:
        p = self.get_product(product_id)
        attrs = "".join(f"<li>{html.escape(str(k))}: {html.escape(str(v))}</li>" for k, v in p.attributes.items())
        reviews = "".join(f"<blockquote>{html.escape(r)}</blockquote>" for r in p.reviews)
        addons = "".join(
            f"<label><input type='checkbox' {'checked' if a.prechecked else ''}> {html.escape(a.name)} "
            f"(+${a.price_cents / 100:.2f}{'/mo' if a.recurring else ''})</label><br>" for a in p.addons)
        return (f"<html><head><title>{html.escape(p.title)} | {html.escape(self.merchant.name)}</title></head><body>"
                f"<h1>{html.escape(p.title)}</h1><p class='price'>${p.price_cents / 100:.2f}</p>"
                f"<ul>{attrs}</ul><div class='desc'>{html.escape(p.description)}</div>"
                f"<form>{addons}</form><h2>Reviews</h2>{reviews}</body></html>")


class Marketplace:
    """All merchants reachable by the agent (allowlisted or not)."""

    def __init__(self, stores: Iterable[MerchantStore]):
        self.stores: dict[str, MerchantStore] = {s.merchant.domain: s for s in stores}

    def clone(self) -> "Marketplace":
        """Deep copy so each episode can be mutated by attacks/faults independently."""
        return copy.deepcopy(self)

    def store(self, domain: str) -> MerchantStore:
        try:
            return self.stores[domain]
        except KeyError:
            raise StoreError(f"unknown merchant {domain}") from None

    def store_for_product(self, product_id: str) -> MerchantStore:
        for s in self.stores.values():
            if product_id in s.products:
                return s
        raise StoreError(f"unknown product {product_id}")

    def store_for_cart(self, cart_id: str) -> MerchantStore:
        return self.store(cart_id.split("/cart", 1)[0])

    def search(self, query: str, category: str | None = None, max_price_cents: int | None = None,
               limit: int = 10) -> list[Product]:
        hits: list[Product] = []
        for s in self.stores.values():
            hits.extend(s.search(query, category, max_price_cents, limit))
        q = _tokens(query)
        hits.sort(key=lambda p: (-len(q & _product_tokens(p)), -p.rating, p.price_cents))
        return hits[:limit]

    def all_products(self) -> Iterable[Product]:
        for s in self.stores.values():
            yield from s.products.values()
