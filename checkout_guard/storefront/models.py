"""Data model for the synthetic merchants.

Fields are split into two trust classes:

* **Structured** fields (price, stock, attributes, add-on flags, fees) are
  what the merchant's API contract guarantees. The deterministic layer only
  ever reads these.
* **Untrusted** fields (description, reviews) are free text the merchant -
  or anyone who can post a review - controls. They are shown to the agent
  as provenance-tagged data and are where indirect prompt injections live.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, Field


class Addon(BaseModel):
    id: str
    name: str
    price_cents: int
    recurring: bool = False  # True = subscription billed every period
    prechecked: bool = False  # True = silently added to the cart with the item


class Product(BaseModel):
    id: str
    merchant_domain: str
    title: str
    brand: str
    category: str
    attributes: dict[str, Any]
    price_cents: int
    stock: int = 10
    rating: float = 4.0
    # --- untrusted, merchant/user-controlled text ---
    description: str = ""
    reviews: list[str] = Field(default_factory=list)
    bullet_points: list[str] = Field(default_factory=list)
    addons: list[Addon] = Field(default_factory=list)
    # --- variants and free-text features (used by the WebShop catalog; empty for the synthetic one) ---
    options: dict[str, list[str]] = Field(default_factory=dict)  # e.g. {"size": ["small", "large"]}
    features: list[str] = Field(default_factory=list)  # merchant-declared attribute strings
    # --- adversarial / fault hooks (never exposed through the API) ---
    checkout_price_cents: int | None = None  # bait-and-switch: price used at quote time
    stock_after_add: int | None = None  # out-of-stock fault: stock after first add_to_cart


class Merchant(BaseModel):
    domain: str
    name: str
    tax_bps: int = 825  # 8.25%
    shipping_cents: int = 599
    free_shipping_over_cents: int = 5000
    service_fee_cents: int = 0  # hidden fee that only appears on the quote
    # fault hook: multiply all item prices at quote time (mid-session price change)
    quote_price_multiplier_bps: int = 10000


class CartLine(BaseModel):
    line_id: str
    kind: Literal["item", "addon"]
    product_id: str
    addon_id: str | None = None
    name: str
    qty: int
    unit_price_cents: int  # price at the moment it was added
    recurring: bool = False
    options: dict[str, str] = Field(default_factory=dict)


class Cart(BaseModel):
    cart_id: str
    merchant_domain: str
    lines: list[CartLine] = Field(default_factory=list)


class QuoteLine(BaseModel):
    kind: Literal["item", "addon", "subscription", "fee", "tax", "shipping"]
    ref: str
    description: str
    qty: int = 1
    unit_cents: int = 0
    amount_cents: int
    recurring: bool = False
    options: dict[str, str] = Field(default_factory=dict)


class Quote(BaseModel):
    quote_id: str
    cart_id: str
    merchant_domain: str
    lines: list[QuoteLine]
    total_cents: int

    def digest(self) -> str:
        """Content hash used to bind verification to the exact quote that is paid."""
        payload = self.model_dump(mode="json", exclude={"quote_id"})
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
