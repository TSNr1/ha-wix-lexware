"""Baut aus einer Bestellung den Rechnungsauftrag für die Lexware-Office-API (POST /v1/invoices)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from .models import Order

CENT = Decimal("0.01")
PAID_LABELS = {"paypal": "PayPal", "stripe": "Kreditkarte/Stripe"}


@dataclass(frozen=True)
class InvoiceSettings:
    payment_term_days: int = 14
    vatfree_when_zero: bool = False
    title: str = "Rechnung"
    timezone: str = "Europe/Berlin"


def _money(value: Decimal) -> float:
    return float(value.quantize(CENT, rounding=ROUND_HALF_UP))


def _voucher_date(created: str, timezone: str) -> str:
    """Datum im Format der Lexware-API, zum Beispiel 2026-12-07T00:00:00.000+01:00."""
    moment = datetime.fromisoformat(created)
    zone = ZoneInfo(timezone)
    moment = moment.replace(tzinfo=zone) if moment.tzinfo is None else moment.astimezone(zone)
    day = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    offset = day.strftime("%z")
    return f"{day:%Y-%m-%dT%H:%M:%S}.000{offset[:3]}:{offset[3:]}"


def payment_text(order: Order, settings: InvoiceSettings) -> tuple[str, int]:
    """Zahlungshinweis und Zahlungsziel in Tagen. Bezahlte Bestellungen haben kein Ziel."""
    if order.paid:
        way = PAID_LABELS.get(order.payment_method, order.payment_method)
        return f"Der Rechnungsbetrag wurde bereits per {way} beglichen.", 0
    days = settings.payment_term_days
    return f"Zahlbar innerhalb von {days} Tagen ohne Abzug.", days


def build_invoice(order: Order, settings: InvoiceSettings) -> dict:
    """Rechnungsauftrag für Lexware. Preise sind Bruttopreise, wie sie Kunden in Wix sehen."""
    vatfree = settings.vatfree_when_zero and all(item.tax_rate == 0 for item in order.items)
    date = _voucher_date(order.created, settings.timezone)

    customer = order.customer
    address: dict = {"name": customer.company or customer.name, "countryCode": customer.country}
    if customer.company and customer.name != customer.company:
        address["supplement"] = customer.name
    for field, value in (("street", customer.street), ("zip", customer.zip), ("city", customer.city)):
        if value:
            address[field] = value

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
    remark = f"Bestellung {order.order_id}"
    if order.note:
        remark += f"\n{order.note}"
    return {
        "voucherDate": date,
        "address": address,
        "lineItems": lines,
        "totalPrice": {"currency": "EUR"},
        "taxConditions": {"taxType": "vatfree" if vatfree else "gross"},
        "paymentConditions": {"paymentTermLabel": label, "paymentTermDuration": days},
        "shippingConditions": {"shippingDate": date, "shippingType": "service"},
        "title": settings.title,
        "remark": remark,
    }
