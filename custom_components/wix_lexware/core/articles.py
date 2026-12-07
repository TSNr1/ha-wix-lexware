"""Artikel in Lexware: Veranstaltungen und Buchungen als Dienstleistung, Shop-Artikel als Produkt."""
from __future__ import annotations

import re

from .models import Item, Order

SERVICE, PRODUCT = "SERVICE", "PRODUCT"
_DATE = re.compile(r"\b(\d{1,2})\s*/\s*(\d{4})\b")


def article_type(order: Order) -> str:
    return PRODUCT if order.source == "shop" else SERVICE


_TRANSLIT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"})
# Wörter, die in Titeln oft vorkommen und nichts zur Unterscheidung beitragen
_FILLER = {"in", "und", "der", "die", "das", "am", "im", "mal", "fuer", "zur", "zum", "de", "of", "the",
           "zertifikat", "zusatzkurs", "fachkonzept", "therapie", "training", "kurs", "anders", "als", "wiedenbrueck"}
MAX_LENGTH = 18  # Lexware nimmt Artikelnummern nur bis zu dieser Länge an


def _tokens(text: str) -> list[str]:
    return re.findall(r"[0-9A-Za-z]+", text.translate(_TRANSLIT))


def make_number(title: str, ticket: str = "") -> str:
    """Kurze Artikelnummer aus Thema, Ort, Termin und Ticketart, höchstens 18 Zeichen.

    "KGG Zertifikat Bensheim 01/2027" mit dem Ticket "Early Bird KGG" wird zu KGG-BENS-0127-EB. Der Termin am Ende
    des Titels (MM/JJJJ) wird zu MMJJ. Kürzel wie KGG bleiben ganz, andere Wörter werden auf vier Buchstaben gekürzt,
    Füllwörter fallen weg. Bei der Ticketart zählen die Anfangsbuchstaben der Wörter, die nicht schon im Titel stehen.
    Ist die Nummer zu lang, werden die Wörter weiter gekürzt.
    """
    match = _DATE.search(title)
    date_part = f"{int(match.group(1)):02d}{match.group(2)[2:]}" if match else ""
    title_tokens = _tokens(_DATE.sub(" ", title).replace("T-Rena", "TRena"))
    words = []  # (Text, kürzbar)
    for token in title_tokens:
        low = token.lower()
        if low == "webinar":
            words.append(("W", False))
        elif low not in _FILLER:
            words.append((token.upper(), not (token.isupper() or token.isdigit())))
    words = [(w[:4], True) if shrink else (w, False) for w, shrink in words]
    known = {t.lower() for t in title_tokens}
    own = [t for t in _tokens(ticket) if t.lower() not in _FILLER]
    new = [t for t in own if t.lower() not in known]
    ticket_part = "".join(t[0].upper() for t in (new or own))

    def build() -> str:
        return "-".join([*(w for w, _ in words), *([date_part] if date_part else []), *([ticket_part] if ticket_part else [])])

    while len(build()) > MAX_LENGTH and words:
        shrinkable = [i for i, (w, s) in enumerate(words) if s and len(w) > 2]
        if shrinkable:
            i = max(shrinkable, key=lambda k: len(words[k][0]))
            words[i] = (words[i][0][:-1], True)
        else:
            words.pop()
    return build()[:MAX_LENGTH]


_SHOP_FILLER = _FILLER | {"paket", "set"}
_YES, _NO = {"ja", "yes"}, {"nein", "no", "keine", "kein", "ohne"}


def make_shop_number(product: str, options: list[tuple[str, str]]) -> str:
    """Artikelnummer für ein Shop-Produkt in einer Variante, höchstens 18 Zeichen.

    Das erste Wort des Produktnamens ist meist die Marke (THEORG) und fällt weg, wenn danach noch Wörter kommen.
    Es folgen die Produktwörter (auf vier Buchstaben gekürzt, Kürzel in Großbuchstaben bleiben ganz) und die Werte
    der Optionen. Ein "Ja" wird zum Namen der Option (Installationsservice Ja ergibt INST), ein "Nein" entfällt.
    Ist die Nummer zu lang, werden zuerst die längsten Wörter gekürzt, zuletzt fallen Produktwörter weg.
    """
    tokens = _tokens(product)
    if len(tokens) > 2:
        tokens = tokens[1:]
    words = [(t.upper(), not (t.isupper() or t.isdigit())) for t in tokens if t.lower() not in _SHOP_FILLER]
    words = [(w[:4], True) if shrink else (w, False) for w, shrink in words]
    for name, value in options:
        if value.strip().lower() in _NO:
            continue
        source = name if value.strip().lower() in _YES else value
        words.extend((t.upper()[:4], not t.isdigit()) for t in _tokens(source) if t.lower() not in _SHOP_FILLER)
    product_count = len([t for t in tokens if t.lower() not in _SHOP_FILLER])

    def build() -> str:
        return "-".join(w for w, _ in words)

    while len(build()) > MAX_LENGTH and words:
        shrinkable = [i for i, (w, s) in enumerate(words) if s and len(w) > 2]
        if shrinkable:
            i = max(shrinkable, key=lambda k: (len(words[k][0]), k))  # bei Gleichstand zuerst die Optionen
            words[i] = (words[i][0][:-1], True)
        elif product_count > 1:
            words.pop(product_count - 1)
            product_count -= 1
        else:
            words.pop()
    return build()[:MAX_LENGTH]


def new_article(order: Order, item: Item, vatfree: bool) -> dict:
    """Neuer Artikel. Der Preis ist der der ersten Bestellung, auf der Rechnung gilt immer der tatsächliche Preis."""
    price: dict = {"leadingPrice": "NET" if vatfree else "GROSS", "taxRate": int(item.tax_rate)}
    price["netPrice" if vatfree else "grossPrice"] = float(item.unit_gross)
    return {"title": (item.article_title or item.name)[:255], "type": article_type(order),
            "articleNumber": item.article_number, "unitName": "Stück", "price": price}
