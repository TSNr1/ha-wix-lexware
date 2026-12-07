"""Bildet eine Shop-Bestellung aus Wix eCommerce auf das neutrale Bestellformat ab."""
from __future__ import annotations

import logging
import re
from typing import Any, Mapping

from .articles import has_product_code, is_install_option, make_shop_number

_LOGGER = logging.getLogger(__name__)

INSTALL_NUMBER = "INSTALL"  # Artikelnummer des Installationsservice in Lexware

# Bestellungen, aus denen keine Rechnung entstehen soll.
SKIP_ORDER_STATUSES = {"CANCELED", "INITIALIZED", "REJECTED"}
SKIP_PAYMENT_STATUSES = {"FULLY_REFUNDED"}


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def _amount(node: Any) -> float:
    try:
        return float((node or {}).get("amount") or 0)
    except (TypeError, ValueError):
        return 0.0


def payment_method(payments: list[Mapping[str, Any]] | None, payment_status: str) -> tuple[str | None, str]:
    """(neutrale Zahlart, Rohwert). Zahlart ist None, wenn Wix etwas liefert, das wir nicht kennen."""
    if not payments:
        # Ohne Zahlung in Wix ist eine offene Bestellung Vorkasse (Offline-Zahlung steht noch aus).
        return ("prepayment", "") if payment_status in ("NOT_PAID", "PENDING") else (None, "keine Zahlung")
    raws = []
    for payment in payments:
        details = payment.get("regularPaymentDetails") or {}
        raw = _clean(details.get("paymentMethod"))
        raws.append(raw or ("Offline" if details.get("offlinePayment") else ""))
        low = raw.lower()
        if details.get("offlinePayment") or "offline" in low or "manual" in low:
            return "prepayment", raw
        if "paypal" in low:
            return "paypal", raw
        if any(word in low for word in ("card", "credit", "stripe", "visa", "master", "debit")):
            return "stripe", raw
    return None, ", ".join(r for r in raws if r) or "unbekannt"


def _options(line: Mapping[str, Any]) -> list[tuple[str, str]]:
    options = ((line.get("catalogReference") or {}).get("options") or {}).get("options") or {}
    return [(_clean(k), _clean(v)) for k, v in options.items() if isinstance(options, Mapping)]


def _street(address: Mapping[str, Any]) -> str:
    street = address.get("streetAddress") or {}
    line = _clean(f"{street.get('name', '')} {street.get('number', '')}") if street else ""
    return line or _clean(address.get("addressLine"))


def convert(order: Mapping[str, Any], payments: list[Mapping[str, Any]] | None) -> tuple[dict | None, str]:
    """Wandelt eine Wix-Bestellung in das neutrale Format. (None, Grund) bei Bestellungen ohne Rechnung."""
    number = _clean(order.get("number"))
    status, pay_status = str(order.get("status") or ""), str(order.get("paymentStatus") or "")
    if status in SKIP_ORDER_STATUSES:
        return None, f"Status {status}"
    if pay_status in SKIP_PAYMENT_STATUSES:
        return None, f"vollständig erstattet ({pay_status})"
    lines = [l for l in order.get("lineItems") or [] if isinstance(l, Mapping)]
    if not lines:
        return None, "keine Positionen"
    summary = order.get("priceSummary") or {}
    total = _amount(summary.get("total") or summary.get("totalPrice"))
    if total <= 0:
        return None, "Betrag 0"

    review: list[str] = []
    method, raw_method = payment_method(payments, pay_status)
    if method is None:
        method = "stripe"
        review.append(f"Zahlart unbekannt ({raw_method})")
    paid = pay_status == "PAID"
    if pay_status == "PARTIALLY_REFUNDED":
        review.append("Bestellung wurde teilweise erstattet")
    if method != "prepayment" and not paid and pay_status != "PARTIALLY_REFUNDED":
        review.append(f"Zahlart {raw_method or method} mit Status {pay_status or 'unbekannt'}")

    billing = order.get("billingInfo") or {}
    contact = billing.get("contactDetails") or {}
    address = billing.get("address") or {}
    email = _clean((order.get("buyerInfo") or {}).get("email") or contact.get("email"))
    name = _clean(f"{contact.get('firstName', '')} {contact.get('lastName', '')}")
    company = _clean(contact.get("company"))
    street, zip_code, city = _street(address), _clean(address.get("postalCode")), _clean(address.get("city"))
    country = _clean(address.get("country")).upper() or "DE"
    if not (street and zip_code and city):
        review.append("Rechnungsadresse unvollständig")
    if not (name or company) or "@" not in email:
        review.append("Name oder E-Mail fehlt")

    items = []
    for line in lines:
        quantity = int(float(line.get("quantity") or 1))
        tax = line.get("taxInfo") or line.get("taxDetails") or {}
        rate = float(tax.get("taxRate") or 0)
        rate = rate * 100 if 0 < rate < 1 else rate  # Wix liefert den Satz als Anteil (0.19)
        if _amount(tax.get("taxAmount") or tax.get("totalTax")) != 0:
            review.append("Wix weist Steuer aus")
        title = _clean((line.get("productName") or {}).get("translated") or (line.get("productName") or {}).get("original"))
        all_options = _options(line)
        options = [(k, v) for k, v in all_options if not is_install_option(k)]
        install = any(is_install_option(k) and v.strip().lower() in ("ja", "yes") for k, v in all_options)
        detail = ", ".join(f"{k}: {v}" for k, v in options)
        unit = _amount(line.get("priceBeforeDiscounts") or line.get("price"))
        item: dict[str, Any] = {"name": title, "description": detail, "quantity": quantity, "unit_gross": unit, "tax_rate": rate}
        sku = _clean((line.get("physicalProperties") or {}).get("sku"))
        # Bekannte Produkte folgen dem Schema (die SKUs in Wix tragen teils Endungen I/N für mit/ohne Installation).
        number_ = make_shop_number(title, options) if (has_product_code(title) or not sku) else sku
        if number_:
            item["article_number"] = number_
            item["article_title"] = (f"{number_} - {title}" + (f" – {detail}" if detail else ""))[:255]
        if install:
            # Der Installationsservice steckt im Preis der Variante. Die Rechnung zeigt ihn als eigene Zeile.
            item["addon_number"] = INSTALL_NUMBER
        items.append(item)

    shipping = (order.get("shippingInfo") or {}).get("cost") or {}
    ship_cost = _amount(shipping.get("totalPriceAfterTax") or shipping.get("price"))
    if ship_cost > 0:
        items.append({"name": _clean((order.get("shippingInfo") or {}).get("title")) or "Versand",
                      "quantity": 1, "unit_gross": ship_cost, "tax_rate": 0})
    discount = _amount(summary.get("discount"))
    if discount > 0:
        codes = [_clean((d.get("coupon") or {}).get("code")) for d in order.get("appliedDiscounts") or [] if isinstance(d, Mapping)]
        codes = [c for c in codes if c]
        label = f"Rabatt (Gutscheincode {', '.join(codes)})" if codes else "Rabatt"
        items.append({"name": label, "quantity": 1, "unit_gross": -discount, "tax_rate": 0, "discount": True})
    summed = sum(i["unit_gross"] * i["quantity"] for i in items)
    if abs(summed - total) > 0.005:
        review.append(f"Summe der Positionen {summed:.2f} weicht vom Bestellbetrag {total:.2f} ab")

    payload: dict[str, Any] = {
        "source": "shop", "order_id": number, "created": order.get("purchasedDate") or order.get("createdDate"),
        "payment": {"method": method, "status": "paid" if paid else "unpaid"},
        "customer": {"name": name or email, "company": company, "email": email,
                     "street": street, "zip": zip_code, "city": city, "country": country},
        "items": items,
        "wix": {"order_id": str(order.get("id") or "")},
    }
    if review:
        payload["review"] = "; ".join(dict.fromkeys(review))[:500]
    return payload, ""
