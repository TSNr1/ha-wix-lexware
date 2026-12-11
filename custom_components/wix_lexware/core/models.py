"""Das neutrale Bestellformat, das der Webhook entgegennimmt, und seine Prüfung.

Wix-spezifische Daten werden später auf dieses Format abgebildet. So bleibt der Rest der Integration
unabhängig davon, ob eine Bestellung aus Booking, Shop oder Events kommt.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping
from zoneinfo import ZoneInfo

SOURCES = ("booking", "shop", "events", "inhouse")  # inhouse: Rechnung zu einer Terminbuchung aus einem Angebot
# Zahlarten, bei denen das Geld schon bei der Buchung eingeht, und die Vorkasse (Rechnung zum Überweisen).
PAID_METHODS = ("paypal", "stripe")
PREPAYMENT = "prepayment"
METHODS = (*PAID_METHODS, PREPAYMENT)


def local_day(created: str, timezone: str) -> date:
    """Kalendertag einer Bestellung in der Zeitzone von Home Assistant (ohne Zeitzone gilt diese ebenfalls)."""
    moment = datetime.fromisoformat(created)
    zone = ZoneInfo(timezone)
    moment = moment.replace(tzinfo=zone) if moment.tzinfo is None else moment.astimezone(zone)
    return moment.date()


class OrderError(ValueError):
    """Die Bestellung entspricht nicht dem erwarteten Format."""


@dataclass(frozen=True)
class Customer:
    name: str
    email: str
    company: str = ""
    street: str = ""
    zip: str = ""
    city: str = ""
    country: str = "DE"


@dataclass(frozen=True)
class Item:
    name: str
    quantity: Decimal
    unit_gross: Decimal
    tax_rate: Decimal
    description: str = ""
    service_from: str = ""  # Termin dieser Position, ISO-Datum; leer = Termin der Bestellung
    service_to: str = ""
    article_number: str = ""  # Artikelnummer in Lexware; leer = freie Position ohne Artikel
    article_title: str = ""    # Bezeichnung des Artikels, sonst der Name der Position
    discount: bool = False     # Rabattzeile mit negativem Betrag (zum Beispiel Gutschein)
    addon_number: str = ""     # Zusatzleistung im Preis (Installationsservice): Artikelnummer in Lexware, eigene Rechnungszeile
    participants: str = ""     # Namen der Teilnehmer (Veranstaltungen), stehen als Zeile "Teilnehmer: ..." unter der Position


@dataclass(frozen=True)
class Order:
    source: str
    order_id: str
    created: str
    payment_method: str
    paid: bool
    customer: Customer
    items: tuple[Item, ...]
    note: str = ""
    service_from: str = ""  # Leistungsdatum (z. B. Kurstermin), ISO-Datum
    service_to: str = ""    # Ende des Leistungszeitraums, wenn er über mehrere Tage geht
    review: str = ""        # Grund, warum nur ein Entwurf entstehen soll und ein Mensch prüfen muss

    def item_period(self, item: Item) -> tuple[str, str]:
        """Leistungszeitraum einer Position (von, bis): eigener Termin, sonst der Termin der Bestellung. ("", "") wenn keiner."""
        start = item.service_from or self.service_from
        if not start:
            return "", ""
        end = item.service_to if item.service_from else self.service_to
        return start, end or start

    @property
    def service_period(self) -> tuple[str, str]:
        """Frühester Beginn und spätestes Ende über Bestellung und Positionen. ("", "") wenn kein Termin bekannt ist."""
        periods = [p for p in [(self.service_from, self.service_to or self.service_from),
                               *(self.item_period(i) for i in self.items)] if p[0]]
        if not periods:
            return "", ""
        return min(p[0] for p in periods), max(p[1] for p in periods)

    @property
    def tax_rate(self) -> Decimal:
        """Steuersatz der ganzen Rechnung: der Satz der Hauptleistung, also der Position mit dem höchsten Betrag.
        Rabattzeilen zählen nicht. Bei gleichem Betrag gilt die erste Position."""
        priced = [i for i in self.items if not i.discount] or list(self.items)
        main = max(priced, key=lambda i: i.unit_gross * i.quantity)
        return main.tax_rate

    @property
    def key(self) -> str:
        """Eindeutiger Schlüssel einer Bestellung. Er verhindert doppelte Rechnungen bei erneut gesendeten Webhooks."""
        return f"{self.source}:{self.order_id}"


def _text(data: Mapping[str, Any], field: str, *, required: bool = False, limit: int = 200) -> str:
    value = data.get(field)
    if value is None or value == "":
        if required:
            raise OrderError(f"Feld fehlt: {field}")
        return ""
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise OrderError(f"Feld {field} muss Text sein")
    text = str(value).strip()
    if len(text) > limit:
        raise OrderError(f"Feld {field} ist zu lang")
    if required and not text:
        raise OrderError(f"Feld fehlt: {field}")
    return text


def _decimal(value: Any, field: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise OrderError(f"Feld {field} muss eine Zahl sein")
    try:
        number = Decimal(str(value))
    except InvalidOperation as err:
        raise OrderError(f"Feld {field} muss eine Zahl sein") from err
    if not number.is_finite():
        raise OrderError(f"Feld {field} muss eine Zahl sein")
    return number


def _service_range(data: Mapping[str, Any], prefix: str = "") -> tuple[str, str]:
    start = _service_day(data.get("service_from"), f"{prefix}service_from")
    end = _service_day(data.get("service_to"), f"{prefix}service_to")
    if end and not start:
        raise OrderError(f"{prefix}service_to braucht {prefix}service_from")
    if end and end < start:
        raise OrderError(f"{prefix}service_to liegt vor {prefix}service_from")
    return start, end


def _service_day(value: Any, field: str) -> str:
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise OrderError(f"Feld {field} muss ein Datum sein")
    try:
        return datetime.fromisoformat(value.strip()).date().isoformat()
    except ValueError as err:
        raise OrderError(f"Feld {field} ist kein ISO-Datum") from err


def _mapping(data: Mapping[str, Any], field: str) -> Mapping[str, Any]:
    value = data.get(field)
    if not isinstance(value, Mapping):
        raise OrderError(f"Feld fehlt: {field}")
    return value


def parse_order(payload: Any) -> Order:
    """Prüft eine Bestellung im neutralen Format und macht daraus ein `Order`. Wirft `OrderError`."""
    if not isinstance(payload, Mapping):
        raise OrderError("Die Bestellung muss ein JSON-Objekt sein")

    source = _text(payload, "source", required=True)
    if source not in SOURCES:
        raise OrderError(f"Unbekannte Quelle: {source}")
    order_id = _text(payload, "order_id", required=True, limit=100)

    created = _text(payload, "created", required=True)
    try:
        datetime.fromisoformat(created)
    except ValueError as err:
        raise OrderError("Feld created ist kein ISO-Datum") from err

    payment = _mapping(payload, "payment")
    method = _text(payment, "method", required=True)
    if method not in METHODS:
        raise OrderError(f"Unbekannte Zahlart: {method}")
    status = _text(payment, "status") or ("unpaid" if method == PREPAYMENT else "paid")
    if status not in ("paid", "unpaid"):
        raise OrderError(f"Unbekannter Zahlstatus: {status}")

    cust = _mapping(payload, "customer")
    company = _text(cust, "company")
    name = _text(cust, "name")
    if not (name or company):
        raise OrderError("Kunde braucht einen Namen oder eine Firma")
    email = _text(cust, "email", required=True)
    if "@" not in email:
        raise OrderError("Feld email ist keine Adresse")
    country = (_text(cust, "country") or "DE").upper()
    if len(country) != 2 or not country.isalpha():
        raise OrderError("Feld country braucht einen zweistelligen Ländercode")
    customer = Customer(
        name=name or company, email=email, company=company, street=_text(cust, "street"),
        zip=_text(cust, "zip", limit=20), city=_text(cust, "city"), country=country)

    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise OrderError("Die Bestellung braucht mindestens eine Position")
    items = []
    for index, raw in enumerate(raw_items, start=1):
        if not isinstance(raw, Mapping):
            raise OrderError(f"Position {index} muss ein Objekt sein")
        quantity = _decimal(raw.get("quantity", 1), f"items[{index}].quantity")
        unit_gross = _decimal(raw.get("unit_gross"), f"items[{index}].unit_gross")
        tax_rate = _decimal(raw.get("tax_rate"), f"items[{index}].tax_rate")
        if quantity <= 0:
            raise OrderError(f"Position {index}: Menge muss größer als 0 sein")
        is_discount = raw.get("discount") is True
        if unit_gross < 0 and not is_discount:
            raise OrderError(f"Position {index}: Preis darf nicht negativ sein")
        if not 0 <= tax_rate <= 100:
            raise OrderError(f"Position {index}: Steuersatz muss zwischen 0 und 100 liegen")
        item_from, item_to = _service_range(raw, f"items[{index}].")
        items.append(Item(
            name=_text(raw, "name", required=True), description=_text(raw, "description", limit=1000),
            quantity=quantity, unit_gross=unit_gross, tax_rate=tax_rate, service_from=item_from, service_to=item_to,
            article_number=_text(raw, "article_number", limit=60),
            article_title=_text(raw, "article_title", limit=255), discount=is_discount,
            addon_number=_text(raw, "addon_number", limit=60), participants=_text(raw, "participants", limit=500)))

    service_from, service_to = _service_range(payload)

    return Order(
        source=source, order_id=order_id, created=created, payment_method=method, paid=status == "paid",
        customer=customer, items=tuple(items), note=_text(payload, "note", limit=1000),
        service_from=service_from, service_to=service_to, review=_text(payload, "review", limit=500))
