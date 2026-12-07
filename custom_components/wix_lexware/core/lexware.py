"""Baut aus einer Bestellung den Rechnungsauftrag für die Lexware-Office-API (POST /v1/invoices)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from typing import Mapping
from zoneinfo import ZoneInfo

from .articles import PRODUCT, article_type
from .models import Order, local_day

CENT = Decimal("0.01")
PAID_LABELS = {"paypal": "PayPal", "stripe": "Kreditkarte/Stripe", "prepayment": "Überweisung"}


@dataclass(frozen=True)
class InvoiceSettings:
    payment_term_days: int = 14
    vatfree_when_zero: bool = False
    title: str = "Rechnung"
    timezone: str = "Europe/Berlin"
    tax_notes: Mapping[str, str] = field(default_factory=dict)  # Steuerhinweis je Quelle (booking, events, shop)


def _money(value: Decimal) -> float:
    return float(value.quantize(CENT, rounding=ROUND_HALF_UP))


def _stamp(day: date, timezone: str) -> str:
    """Tag im Format der Lexware-API, zum Beispiel 2026-12-07T00:00:00.000+01:00."""
    moment = datetime.combine(day, time.min, tzinfo=ZoneInfo(timezone))
    offset = moment.strftime("%z")
    return f"{moment:%Y-%m-%dT%H:%M:%S}.000{offset[:3]}:{offset[3:]}"


def payment_text(order: Order, settings: InvoiceSettings) -> tuple[str, int]:
    """Zahlungshinweis und Zahlungsziel in Tagen. Bezahlte Bestellungen haben kein Ziel."""
    if order.paid:
        way = PAID_LABELS.get(order.payment_method, order.payment_method)
        return f"Der Rechnungsbetrag wurde bereits per {way} beglichen.", 0
    days = settings.payment_term_days
    return f"Zahlbar innerhalb von {days} Tagen ohne Abzug.", days


def _shipping(order: Order, settings: InvoiceSettings, voucher_date: str) -> dict:
    """Leistungsdatum: der erste Tag der Veranstaltung, sonst der Tag der Bestellung.

    Den ganzen Zeitraum (von – bis) nennt der Text der jeweiligen Position.
    """
    first, _ = order.service_period
    if not first:
        return {"shippingDate": voucher_date, "shippingType": "service"}
    return {"shippingDate": _stamp(date.fromisoformat(first), settings.timezone), "shippingType": "service"}


def _german(day: str) -> str:
    return date.fromisoformat(day).strftime("%d.%m.%Y")


def period_text(start: str, end: str) -> str:
    """Zeile für die Position, zum Beispiel "Leistungszeitraum: 12.05.2027 – 14.05.2027"."""
    if not start:
        return ""
    if end and end != start:
        return f"Leistungszeitraum: {_german(start)} – {_german(end)}"
    return f"Leistungsdatum: {_german(start)}"


def build_invoice(order: Order, settings: InvoiceSettings, contact_id: str = "",
                  articles: dict[str, str] | None = None,
                  article_texts: dict[str, tuple[str, str]] | None = None) -> dict:
    """Rechnungsauftrag für Lexware. Preise sind Bruttopreise, wie sie Kunden in Wix sehen."""
    vatfree = settings.vatfree_when_zero and all(item.tax_rate == 0 for item in order.items)
    date_stamp = _stamp(local_day(order.created, settings.timezone), settings.timezone)

    customer = order.customer
    if contact_id:
        # Vorhandener Kunde in Lexware: Name und Adresse kommen von dort.
        address: dict = {"contactId": contact_id}
    else:
        address = {"name": customer.company or customer.name, "countryCode": customer.country}
        if customer.company and customer.name != customer.company:
            address["supplement"] = customer.name
        for key, value in (("street", customer.street), ("zip", customer.zip), ("city", customer.city)):
            if value:
                address[key] = value

    lines = []
    for item in order.items:
        article = (articles or {}).get(item.article_number) if item.article_number else None
        price: dict = {"currency": "EUR", "taxRatePercentage": float(item.tax_rate)}
        price["netAmount" if vatfree else "grossAmount"] = _money(item.unit_gross)
        line = {"type": "custom", "name": item.name, "quantity": float(item.quantity),
                "unitName": "Stück", "unitPrice": price, "discountPercentage": 0}
        if article:
            # Verknüpfter Artikel: Dienstleistung (Veranstaltung, Buchung) oder Material (Shop-Produkt)
            line["type"] = "material" if article_type(order) == PRODUCT else "service"
            line["id"] = article
        title, own_text = (article_texts or {}).get(item.article_number, ("", "")) if article else ("", "")
        if title:
            # Bezeichnung und Beschreibung stehen in Lexware und werden dort gepflegt. Die Beschreibung enthält
            # den Termin schon, sonst ergänzt die Integration ihn.
            line["name"] = title
        period = "" if item.discount else period_text(*order.item_period(item))  # Rabatte haben keinen Leistungszeitraum
        text = own_text or "\n".join(part for part in (item.description, period) if part)
        if text:
            line["description"] = text
        lines.append(line)

    label, days = payment_text(order, settings)
    remark_parts = [f"Bestellung {order.order_id}"]
    if order.note:
        remark_parts.append(order.note)
    tax_note = (settings.tax_notes.get(order.source) or "").strip()
    if tax_note:
        remark_parts.append(tax_note)
    return {
        "voucherDate": date_stamp,
        "address": address,
        "lineItems": lines,
        "totalPrice": {"currency": "EUR"},
        "taxConditions": {"taxType": "vatfree" if vatfree else "gross"},
        "paymentConditions": {"paymentTermLabel": label, "paymentTermDuration": days},
        "shippingConditions": _shipping(order, settings, date_stamp),
        "title": settings.title,
        "remark": "\n".join(remark_parts),
    }
