"""Baut aus einer Bestellung den Rechnungsauftrag für die Lexware-Office-API (POST /v1/invoices)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from typing import Mapping
from zoneinfo import ZoneInfo

from .articles import PRODUCT, ArticleRef, article_type
from .models import Order, local_day

CENT = Decimal("0.01")
PAID_LABELS = {"paypal": "PayPal", "stripe": "Kreditkarte/Stripe", "prepayment": "Überweisung"}


@dataclass(frozen=True)
class InvoiceSettings:
    payment_term_days: int = 14
    vatfree_when_zero: bool = False
    sync_prices: bool = False  # Artikelpreise in Lexware an den Preis aus Wix anpassen
    title: str = "Rechnung"
    timezone: str = "Europe/Berlin"
    tax_notes: Mapping[str, str] = field(default_factory=dict)  # Steuerhinweis je Quelle (booking, events, shop)
    closing_text: str = ""  # Dankessatz o. Ä. ganz am Ende des Schlusstextes, für alle Quellen gleich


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


def _price(amount: Decimal, rate: Decimal, vatfree: bool) -> dict:
    price: dict = {"currency": "EUR", "taxRatePercentage": float(rate)}
    price["netAmount" if vatfree else "grossAmount"] = _money(amount)
    return price


def _line(order: Order, item, ref: ArticleRef | None, unit: Decimal, vatfree: bool, *, split: bool) -> dict:
    line = {"type": "custom", "name": item.name, "quantity": float(item.quantity), "unitName": "Stück",
            "unitPrice": _price(unit, order.tax_rate, vatfree), "discountPercentage": 0}
    if ref:
        # Verknüpfter Artikel: Dienstleistung (Veranstaltung, Buchung) oder Material (Shop-Produkt)
        line["type"] = "material" if (ref.type or article_type(order)) == PRODUCT else "service"
        line["id"] = ref.id
        if ref.title:
            # Bezeichnung und Beschreibung stehen in Lexware und werden dort gepflegt.
            line["name"] = ref.title
    period = "" if item.discount else period_text(*order.item_period(item))  # Rabatte haben keinen Leistungszeitraum
    own = ref.description if ref else ""
    text = own or "\n".join(part for part in (item.description, period) if part)
    if item.participants and not item.discount:
        text = "\n".join(part for part in (text, f"Teilnehmer: {item.participants}") if part)
    if item.addon_number and not split:
        text = "\n".join(part for part in (text, "Installationsservice: Ja") if part)  # Artikel fehlt: bleibt im Preis
    if text:
        line["description"] = text
    return line


def _addon_line(order: Order, item, addon: ArticleRef, price: Decimal, vatfree: bool) -> dict:
    line = {"type": "material" if addon.type == PRODUCT else "service", "id": addon.id,
            "name": addon.title or "Installationsservice", "quantity": float(item.quantity), "unitName": "Stück",
            "unitPrice": _price(price, order.tax_rate, vatfree), "discountPercentage": 0}
    if addon.description:
        line["description"] = addon.description
    return line


def build_invoice(order: Order, settings: InvoiceSettings, contact_id: str = "",
                  articles: dict[str, ArticleRef] | None = None, invoice_date: date | None = None) -> dict:
    """Rechnungsauftrag für Lexware. Preise sind Bruttopreise, wie sie Kunden in Wix sehen.

    Rechnungsdatum (und damit die Fälligkeit) ist der Tag, an dem die Rechnung entsteht, nicht der Bestelltag.
    Bleibt `invoice_date` leer, gilt heute in der eingestellten Zeitzone.
    """
    vatfree = settings.vatfree_when_zero and order.tax_rate == 0  # Steuersatz der Hauptleistung gilt für alle
    invoice_day = invoice_date or datetime.now(ZoneInfo(settings.timezone)).date()
    date_stamp = _stamp(invoice_day, settings.timezone)
    order_stamp = _stamp(local_day(order.created, settings.timezone), settings.timezone)  # Leistungsdatum ohne Veranstaltungstermin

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
    articles = articles or {}
    for item in order.items:
        ref = articles.get(item.article_number) if item.article_number else None
        addon = articles.get(item.addon_number) if item.addon_number else None
        addon_price = Decimal(str(addon.price)) if addon and addon.price is not None and addon.price > 0 else None
        if addon and addon_price is None:
            addon = None
        unit = item.unit_gross - addon_price if addon else item.unit_gross
        lines.append(_line(order, item, ref, unit, vatfree, split=bool(addon)))
        if addon:
            lines.append(_addon_line(order, item, addon, addon_price, vatfree))

    label, days = payment_text(order, settings)
    # Der Steuerhinweis steht ganz oben im Schlusstext, direkt unter dem Sternchen der Vorlage.
    remark_parts = []
    tax_note = (settings.tax_notes.get(order.source) or "").strip()
    if tax_note:
        remark_parts.append(tax_note)
    remark_parts.append(f"Bestellung {order.order_id}")
    if order.note:
        remark_parts.append(order.note)
    if settings.closing_text.strip():
        remark_parts.append(settings.closing_text.strip())
    return {
        "voucherDate": date_stamp,
        "address": address,
        "lineItems": lines,
        "totalPrice": {"currency": "EUR"},
        "taxConditions": {"taxType": "vatfree" if vatfree else "gross"},
        "paymentConditions": {"paymentTermLabel": label, "paymentTermDuration": days},
        "shippingConditions": _shipping(order, settings, order_stamp),
        "title": settings.title,
        "remark": "\n".join(remark_parts),
    }
