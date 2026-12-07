"""Artikel in Lexware: Veranstaltungen und Buchungen als Dienstleistung, Shop-Artikel als Produkt."""
from __future__ import annotations

from .models import Item, Order

SERVICE, PRODUCT = "SERVICE", "PRODUCT"
_PREFIX = {"events": "WIX-EV", "booking": "WIX-BU", "shop": "WIX-SH"}


def article_type(order: Order) -> str:
    return PRODUCT if order.source == "shop" else SERVICE


def article_number(order: Order, item: Item) -> str:
    """Artikelnummer in Lexware, zum Beispiel WIX-EV-3f2a9c1b. So findet die Integration den Artikel wieder."""
    return f"{_PREFIX.get(order.source, 'WIX')}-{item.article_id.replace('-', '')[:8].upper()}"


def new_article(order: Order, item: Item, vatfree: bool) -> dict:
    """Neuer Artikel. Der Preis ist der der ersten Bestellung, auf der Rechnung gilt immer der tatsächliche Preis."""
    price: dict = {"leadingPrice": "NET" if vatfree else "GROSS", "taxRate": int(item.tax_rate)}
    price["netPrice" if vatfree else "grossPrice"] = float(item.unit_gross)
    return {"title": item.name[:255], "type": article_type(order), "articleNumber": article_number(order, item),
            "unitName": "Stück", "price": price}
