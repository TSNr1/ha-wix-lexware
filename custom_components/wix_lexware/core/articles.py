"""Artikel in Lexware: Veranstaltungen und Buchungen als Dienstleistung, Shop-Artikel als Produkt."""
from __future__ import annotations

import re

from .models import Item, Order

SERVICE, PRODUCT = "SERVICE", "PRODUCT"
_DATE = re.compile(r"\b(\d{1,2})\s*/\s*(\d{4})\b")


def article_type(order: Order) -> str:
    return PRODUCT if order.source == "shop" else SERVICE


def _words(text: str) -> list[str]:
    """Wörter in Großbuchstaben. Kürzel wie KGG bleiben ganz, andere Wörter werden auf vier Buchstaben gekürzt."""
    result = []
    for word in re.findall(r"[0-9A-Za-zÄÖÜäöüß]+", text):
        result.append(word.upper() if word.isupper() or word.isdigit() else word[:4].upper())
    return result


def make_number(title: str, ticket: str = "") -> str:
    """Artikelnummer aus Thema, Ort, Termin und Ticketart, zum Beispiel "KGG Beispielstadt 01/2027" + "Early Bird KGG"
    wird zu KGG-BEIS-0127-EB-KGG. Ein Termin am Ende des Titels (MM/JJJJ) wird zu MMJJ."""
    match = _DATE.search(title)
    date_part = f"{int(match.group(1)):02d}{match.group(2)[2:]}" if match else ""
    topic = _words(_DATE.sub(" ", title))
    ticket_part: list[str] = []
    initials = ""
    for word in re.findall(r"[0-9A-Za-zÄÖÜäöüß]+", ticket):
        if word.isupper() or word.isdigit():
            ticket_part.extend([initials, word.upper()] if initials else [word.upper()])
            initials = ""
        else:
            initials += word[0].upper()
    if initials:
        ticket_part.append(initials)
    parts = [*topic, *([date_part] if date_part else []), *ticket_part]
    return "-".join(parts)[:60]


def new_article(order: Order, item: Item, vatfree: bool) -> dict:
    """Neuer Artikel. Der Preis ist der der ersten Bestellung, auf der Rechnung gilt immer der tatsächliche Preis."""
    price: dict = {"leadingPrice": "NET" if vatfree else "GROSS", "taxRate": int(item.tax_rate)}
    price["netPrice" if vatfree else "grossPrice"] = float(item.unit_gross)
    return {"title": (item.article_title or item.name)[:255], "type": article_type(order),
            "articleNumber": item.article_number, "unitName": "Stück", "price": price}
