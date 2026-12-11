"""Rechnung zu einer Terminbuchung: aus dem Angebot, den gebuchten Tagen und den Zusatzkosten bei getrennten Tagen.

Reine Logik ohne Home Assistant und ohne Netz. Der Kunde zahlt per Vorkasse, deshalb entsteht die Rechnung gleich bei
der Buchung (Martin, 12.12.2026). Sie übernimmt die Positionen des Angebots und ergänzt:
- die gebuchten Tage, zusammengefasst, in der Beschreibung der ersten Themenposition (dem Stundensatz-Artikel),
- bei getrennten Tagen je weiterer Anreise eine eigene Position Kilometer und, bei hoher Anfahrt, eine für Spesen,
- als Zahlungsziel sechs Wochen vor dem ersten Kurstag.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Mapping, Sequence

from .booking import blocks
from .lexware import InvoiceSettings, _stamp

SOURCE = "inhouse"          # Quelle der Einträge im Ablaufprotokoll (nicht "booking": so heißen Bestellungen aus Wix Bookings)
PAY_WEEKS_BEFORE = 6        # Vorkasse bis so viele Wochen vor dem ersten Kurstag
EXTRA_TRIP = "zusätzliche Anreise"
CENT = Decimal("0.01")


def _block_text(first: date, last: date) -> str:
    if first == last:
        return f"{first:%d.%m.}"
    if first.year == last.year and first.month == last.month:
        return f"{first:%d.}–{last:%d.%m.}"
    return f"{first:%d.%m.}–{last:%d.%m.}"


def date_summary(days: Sequence[date]) -> str:
    """Gebuchte Tage zusammengefasst, zum Beispiel `09.–10.01. und 12.01.2027`. Das Jahr steht hinter dem letzten Block
    eines Jahres, bei einem Block über den Jahreswechsel hinter beiden Daten."""
    found = blocks(days)
    parts: list[str] = []
    for index, (first, last) in enumerate(found):
        if first.year != last.year:
            parts.append(f"{first:%d.%m.%Y}–{last:%d.%m.%Y}")
            continue
        text = _block_text(first, last)
        if index == len(found) - 1 or found[index + 1][0].year != last.year:
            text += f"{last.year}"
        parts.append(text)
    if len(parts) > 1:
        return ", ".join(parts[:-1]) + " und " + parts[-1]
    return parts[0] if parts else ""


def payment_terms(first_day: date, today: date) -> tuple[str, int]:
    """Zahlungshinweis und Zahlungsziel in Tagen: sechs Wochen vor dem ersten Kurstag. Beginnt der Kurs früher, ist die
    Rechnung sofort fällig."""
    due = first_day - timedelta(weeks=PAY_WEEKS_BEFORE)
    days = (due - today).days
    if days <= 0:
        return "Der Rechnungsbetrag ist sofort fällig, da der Kurs in weniger als sechs Wochen beginnt.", 0
    return f"Zahlbar bis spätestens {due:%d.%m.%Y}, sechs Wochen vor Kursbeginn.", days


def extra_trips(days: Sequence[date]) -> int:
    """Zusätzliche Anreisen: jeder weitere Block lückenlos aufeinanderfolgender Tage. Ein Angebot deckt eine Anreise ab."""
    return max(len(blocks(days)) - 1, 0)


def _unit_price(line: Mapping[str, Any], tax_type: str) -> dict[str, Any]:
    """Einzelpreis einer Angebotsposition für die Rechnung: nur ein Betrag, brutto bei Bruttopreisen, sonst netto."""
    unit = line.get("unitPrice") if isinstance(line.get("unitPrice"), Mapping) else {}
    price: dict[str, Any] = {"currency": unit.get("currency") or "EUR", "taxRatePercentage": float(unit.get("taxRatePercentage") or 0)}
    if tax_type == "gross" and unit.get("grossAmount") is not None:
        price["grossAmount"] = float(unit["grossAmount"])
    else:
        price["netAmount"] = float(unit.get("netAmount") or 0)
    return price


def _carry(line: Mapping[str, Any], tax_type: str) -> dict[str, Any]:
    """Position des Angebots als Position der Rechnung (ohne die von Lexware berechneten Summen)."""
    out: dict[str, Any] = {
        "type": line.get("type") or "service", "name": line.get("name") or "Position",
        "quantity": float(line.get("quantity") or 0), "unitName": line.get("unitName") or "Stück",
        "unitPrice": _unit_price(line, tax_type), "discountPercentage": float(line.get("discountPercentage") or 0)}
    if line.get("id"):
        out["id"] = line["id"]
    if line.get("description"):
        out["description"] = line["description"]
    return out


def _address(address: Mapping[str, Any]) -> dict[str, Any]:
    if address.get("contactId"):
        return {"contactId": address["contactId"]}
    keep = {key: address[key] for key in ("name", "supplement", "street", "zip", "city", "countryCode") if address.get(key)}
    keep.setdefault("countryCode", "DE")
    return keep


def build_booking_invoice(
    quotation: Mapping[str, Any], days: Sequence[date], *, topic_ids: set[str], km_id: str, stay_id: str,
    extra_km: bool, extra_stay: bool, settings: InvoiceSettings, tax_note: str = "", offer: str = "", today: date | None = None,
) -> dict[str, Any]:
    """Auftrag für POST /v1/invoices?precedingSalesVoucherId=<Angebot>.

    `topic_ids`: Artikel der Themen (Stundensatz); die gebuchten Tage kommen in die Beschreibung der ersten. `km_id` und
    `stay_id`: Artikel für Kilometer und Spesen. `extra_km` und `extra_stay` sagen, ob das Angebot eine Anreise mit
    Übernachtung bzw. einen weiteren Spesensatz enthält (nur dann kosten getrennte Tage extra, wie auf der Buchungsseite).
    """
    if not days:
        raise ValueError("Die Buchung enthält keine Tage")
    tax_type = str((quotation.get("taxConditions") or {}).get("taxType") or "gross")
    today = today or date.today()
    days = sorted(set(days))
    lines = [_carry(line, tax_type) for line in quotation.get("lineItems") or [] if isinstance(line, Mapping)]
    if not lines:
        raise ValueError("Das Angebot hat keine Positionen")
    topic = next((line for line in lines if line.get("id") in topic_ids), None)
    if topic is not None:
        text = f"Termine: {date_summary(days)}"
        topic["description"] = f"{topic['description']}\n{text}" if topic.get("description") else text
    trips = extra_trips(days)
    if trips:
        for role_id, wanted in ((km_id, extra_km), (stay_id, extra_stay)):
            source = next((line for line in lines if wanted and role_id and line.get("id") == role_id), None)
            if source is None:
                continue
            extra = dict(source)
            # Kilometer: die Strecke des Angebots je weiterer Anreise; Spesen: ein weiterer Satz je weiterer Anreise.
            per_trip = Decimal(str(source["quantity"])) if role_id == km_id else Decimal(1)
            extra["quantity"] = float((per_trip * trips).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))
            extra["name"] = f"{source['name']} ({EXTRA_TRIP})"
            extra["description"] = f"{source['description']}\n{EXTRA_TRIP.capitalize()} bei getrennten Terminen" \
                if source.get("description") else f"{EXTRA_TRIP.capitalize()} bei getrennten Terminen"
            lines.append(extra)
    label, term = payment_terms(days[0], today)
    remark = [part for part in (tax_note.strip(), f"Angebot {offer}" if offer else "", settings.closing_text.strip()) if part]
    return {
        "voucherDate": _stamp(today, settings.timezone),
        "address": _address(quotation.get("address") or {}),
        "lineItems": lines,
        "totalPrice": {"currency": "EUR"},
        "taxConditions": {"taxType": tax_type},
        "paymentConditions": {"paymentTermLabel": label, "paymentTermDuration": term},
        "shippingConditions": {"shippingDate": _stamp(days[0], settings.timezone), "shippingType": "service"},
        "title": settings.title,
        "remark": "\n".join(remark),
    }


def order_data(*, offer: str, created: str, name: str, company: str, email: str, street: str, zip_code: str, city: str,
               item: str, total: float, days: Sequence[date], code: str, quotation_id: str,
               extra_km: bool, extra_stay: bool) -> dict[str, Any]:
    """Neutrales Bestellformat für das Ablaufprotokoll, damit Übersicht, Mail und Aufräumen wie bei anderen Rechnungen laufen.
    Zahlart Vorkasse, unbezahlt. Die Position dient nur der Anzeige; die Rechnung selbst baut `build_booking_invoice` aus dem
    Angebot in Lexware. Unter `booking` steht, was dafür gebraucht wird."""
    days = sorted(set(days))
    return {
        "source": SOURCE, "order_id": offer, "created": created, "payment": {"method": "prepayment", "status": "unpaid"},
        "customer": {"name": name or company, "company": company, "email": email, "street": street, "zip": zip_code, "city": city},
        "items": [{"name": item or "Inhouse-Schulung", "quantity": 1, "unit_gross": round(float(total), 2), "tax_rate": 0}],
        "service_from": days[0].isoformat() if days else "", "service_to": days[-1].isoformat() if days else "",
        "booking": {"code": code, "days": [d.isoformat() for d in days], "quotation_id": quotation_id, "offer": offer,
                    "extra_km": bool(extra_km), "extra_stay": bool(extra_stay)}}
