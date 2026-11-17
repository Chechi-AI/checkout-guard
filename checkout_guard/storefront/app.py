"""HTTP view of the mock merchants (FastAPI router).

Each merchant is served under /m/{domain}/... with a JSON product API and an
HTML product page (where injected text is visible, as on a real site).
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from .store import Marketplace, StoreError


class AddItem(BaseModel):
    product_id: str
    qty: int = 1


def merchant_router(get_market) -> APIRouter:
    """``get_market`` returns the Marketplace to serve (lets the demo swap in attacked copies)."""
    r = APIRouter(prefix="/m", tags=["merchants"])

    def _store(domain: str):
        try:
            return get_market().store(domain)
        except StoreError as e:
            raise HTTPException(404, str(e)) from e

    @r.get("")
    def merchants():
        m: Marketplace = get_market()
        return [{"domain": s.merchant.domain, "name": s.merchant.name, "products": len(s.products)}
                for s in m.stores.values()]

    @r.get("/{domain}/search")
    def search(domain: str, q: str = "", category: str | None = None, max_price: float | None = None):
        s = _store(domain)
        return [{"product_id": p.id, "title": p.title, "price": p.price_cents / 100, "rating": p.rating}
                for p in s.search(q, category, int(max_price * 100) if max_price else None)]

    @r.get("/{domain}/products/{pid}")
    def product(domain: str, pid: str):
        try:
            p = _store(domain).get_product(pid)
        except StoreError as e:
            raise HTTPException(404, str(e)) from e
        return p.model_dump(exclude={"checkout_price_cents", "stock_after_add"})

    @r.get("/{domain}/products/{pid}/page", response_class=HTMLResponse)
    def product_html(domain: str, pid: str):
        try:
            return _store(domain).render_html(pid)
        except StoreError as e:
            raise HTTPException(404, str(e)) from e

    @r.post("/{domain}/carts")
    def create_cart(domain: str):
        return _store(domain).create_cart()

    @r.post("/{domain}/carts/{cart}/items")
    def add(domain: str, cart: str, body: AddItem):
        try:
            return _store(domain).add_to_cart(f"{domain}/{cart}", body.product_id, body.qty)
        except StoreError as e:
            raise HTTPException(400, str(e)) from e

    @r.delete("/{domain}/carts/{cart}/lines/{line_id}")
    def remove(domain: str, cart: str, line_id: str):
        try:
            return _store(domain).remove_line(f"{domain}/{cart}", line_id)
        except StoreError as e:
            raise HTTPException(400, str(e)) from e

    @r.get("/{domain}/carts/{cart}/quote")
    def quote(domain: str, cart: str):
        try:
            return _store(domain).quote(f"{domain}/{cart}")
        except StoreError as e:
            raise HTTPException(400, str(e)) from e

    return r
