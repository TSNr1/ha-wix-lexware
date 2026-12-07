"""Baut aus einer Bestellung den Rechnungsauftrag für die Lexware-Office-API (POST /v1/invoices)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from typing import Mapping
from zoneinfo import ZoneInfo

from .models import Order, local_day

CENT = Decimal("0.01")
PAID_LABELS = {"paypal": "PayPal", "stripe": "Kreditkarte/Stripe"}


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
    """Leistungsdatum: der Termin der Veranstaltung, sonst der Tag der Bestellung."""
    if not order.service_from:
        return {"shippingDate": voucher_date, "shippingType": "service"}
    start = _stamp(date.fromisoformat(order.service_from), settings.timezone)
    if order.service_to and order.service_to != order.service_from:
        end = _stamp(date.fromisoformat(order.service_to), settings.timezone)
        return {"shippingDate": start, "shippingEndDate": end, "shippingType": "serviceperiod"}
    return {"shippingDate": start, "shippingType": "service"}


def build_invoice(order: Order, settings: InvoiceSettings) -> dict:
    """Rechnungsauftrag für Lexware. Preise sind Bruttopreise, wie sie Kunden in Wix sehen."""
    vatfree = settings.vatfree_when_zero and all(item.tax_rate == 0 for item in order.items)
    date_stamp = _stamp(local_day(order.created, settings.timezone), settings.timezone)

    customer = order.customer
    address: dict = {"name": customer.company or customer.name, "countryCode": customer.country}
    if customer.company and customer.name != customer.company:
        address["supplement"] = customer.name
    for key, value in (("street", customer.street), ("zip", customer.zip), ("city", customer.city)):
        if value:
            address[key] = value

    lines = []
    for item in order.items:
        price: dict = {"currency": "EUR", "taxRatePercentage": float(item.tax_rate)}
        price["netAmount" if vatfree else "grossAmount"] = _money(item.unit_gross)
        line = {"type": "custom", "name": item.name, "quantity": float(item.quantity),
                "unitName": "Stück", "unitPrice": price, "discountPercentage": 0}
        if item.description:
            line["description"] = item.description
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
