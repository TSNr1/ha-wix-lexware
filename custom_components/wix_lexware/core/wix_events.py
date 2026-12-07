"""Bildet eine Ticketbestellung aus Wix Events auf das neutrale Bestellformat ab."""
from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any, Mapping
from zoneinfo import ZoneInfo

from .address import ADDRESS, AMBIGUOUS, NOTE, parse_billing_text
from .articles import make_number

_LOGGER = logging.getLogger(__name__)

# Status, bei denen keine Rechnung entstehen soll (storniert, abgelehnt, noch nicht bezahlt am Kassenschalter, ...).
SKIP_STATUSES = {"CANCELED", "DECLINED", "VOIDED", "INITIATED", "PENDING", "AUTHORIZED", "NA_ORDER_STATUS", "FREE"}
COUNTRIES = {"deutschland": "DE", "germany": "DE", "österreich": "AT", "austria": "AT", "schweiz": "CH", "switzerland": "CH"}
METHODS = {"paypal": "paypal", "offline": "prepayment"}


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def _form_values(order: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    tickets = order.get("tickets") or []
    for ticket in tickets:
        form = ((ticket.get("guestDetails") or {}).get("form") or {}).get("inputValues")
        if form:
            return list(form)
    return list((order.get("checkoutForm") or {}).get("inputValues") or [])


# Freitextfeld "Ihre Nachricht an uns! z.B. abweichende Rechnungsadresse" im Anmeldeformular. Wix liefert nur die
# Feld-Kennung, nicht die Beschriftung. Fehlt das Wort "Rechnung" im Text, erkennt die Integration das Feld daran.
BILLING_FIELD_IDS = {"custom-1681120fed3"}


def _guest_names(order: Mapping[str, Any]) -> list[str]:
    """Namen der Teilnehmer aus den Tickets, ohne Doppelte."""
    names: list[str] = []
    for ticket in order.get("tickets") or []:
        guest = ticket.get("guestDetails") or {}
        name = f"{_clean(guest.get('firstName'))} {_clean(guest.get('lastName'))}".strip()
        if name and name not in names:
            names.append(name)
    return names


def _billing_text(order: Mapping[str, Any]) -> str:
    """Text des Feldes für die abweichende Rechnungsadresse. Bei mehreren Tickets zählt das erste ausgefüllte Feld."""
    forms = [((t.get("guestDetails") or {}).get("form") or {}).get("inputValues") or [] for t in order.get("tickets") or []]
    forms.append((order.get("checkoutForm") or {}).get("inputValues") or [])
    for test in (
        lambda n, v: n.startswith("custom") and "rechnung" in v.lower(),
        lambda n, v: n in BILLING_FIELD_IDS,
        lambda n, v: n.startswith("custom") and re.search(r"\b\d{5}\b", v) is not None,
    ):
        for form in forms:
            for entry in form:
                name, value = str(entry.get("inputName", "")), str(entry.get("value") or "").strip()
                if value and test(name, value):
                    return value
    return ""


def _input(values: list[Mapping[str, Any]], name: str) -> Mapping[str, Any]:
    return next((v for v in values if v.get("inputName") == name), {})


def event_period(event: Mapping[str, Any] | None) -> tuple[str, str, str]:
    """(Titel, erster Tag, letzter Tag) aus der Antwort der Events-Schnittstelle. Leere Texte, wenn unbekannt."""
    if not event:
        return "", "", ""
    event = event.get("event", event)
    settings = event.get("dateAndTimeSettings") or {}
    zone = settings.get("timeZoneId") or "Europe/Berlin"

    def day(value: Any) -> str:
        if not isinstance(value, str) or not value:
            return ""
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if moment.tzinfo is not None:
                moment = moment.astimezone(ZoneInfo(zone))
            return moment.date().isoformat()
        except (ValueError, KeyError):
            return ""

    start, end = day(settings.get("startDate")), day(settings.get("endDate"))
    return _clean(event.get("title")), start, end or start


def convert(order: Mapping[str, Any], event: Mapping[str, Any] | None) -> tuple[dict | None, str]:
    """Neutrale Bestellung und Hinweis. Ohne Bestellung (None) steht im Hinweis, warum übersprungen wird.

    Ein Eintrag "review" in der Bestellung heißt: bitte nur als Entwurf anlegen und von Hand prüfen.
    """
    status = str(order.get("status") or "")
    if status in SKIP_STATUSES:
        return None, f"Status {status or 'unbekannt'}"
    invoice = order.get("invoice") or {}
    items = invoice.get("items") or []
    if not items:
        return None, "keine Rechnungspositionen"
    total = float((invoice.get("grandTotal") or order.get("totalPrice") or {}).get("amount") or 0)
    if total <= 0:
        return None, "Betrag 0"

    review: list[str] = []
    raw_method = str(order.get("method") or (order.get("paymentDetails") or {}).get("transaction", {}).get("method") or "")
    method = METHODS.get(raw_method.lower())
    if method is None:
        method = "stripe"
        _LOGGER.info("Wix-Zahlart %r wird als Stripe behandelt", raw_method)
    paid = status == "PAID"
    if method != "prepayment" and not paid:
        review.append(f"Zahlart {raw_method or 'unbekannt'} mit Status {status}")

    values = _form_values(order)
    first = _clean(order.get("firstName")) or _clean(_input(values, "firstName").get("value"))
    last = _clean(order.get("lastName")) or _clean(_input(values, "lastName").get("value"))
    guest_name = f"{first} {last}".strip()
    email = _clean(order.get("email")) or _clean(_input(values, "email").get("value"))

    # Adresse aus dem Teilnehmerformular: Straße, Ort, Bundesland, Land, Postleitzahl.
    parts = [_clean(p) for p in (_input(values, "address").get("values") or [])]
    street = city = zip_code = ""
    country = "DE"
    if len(parts) >= 5 and re.fullmatch(r"\d{4,5}", parts[4]):
        street, city, zip_code = parts[0], parts[1], parts[4]
        country = COUNTRIES.get(parts[3].lower(), "")
        if not country:
            review.append(f"Land {parts[3]!r} unbekannt")
            country = "DE"
    else:
        review.append("Adresse im Teilnehmerformular fehlt oder ist unvollständig")

    billing_text = _billing_text(order)
    billing = parse_billing_text(billing_text)
    guests = _guest_names(order) or [guest_name]
    others = [g for g in guests if g.casefold() != guest_name.casefold()]
    name, company, notes = guest_name, "", []
    contact_email = email
    if others and billing.kind != ADDRESS:
        # Der Käufer ist nicht der Teilnehmer, und es gibt keine eindeutige Rechnungsadresse: die Adresse im Formular
        # gehört dem Teilnehmer. Ein Mensch muss entscheiden, wohin die Rechnung geht.
        review.append(f"Käufer {guest_name} weicht vom Teilnehmer {', '.join(guests)} ab, Rechnungsadresse unklar")
    if billing.kind == ADDRESS:
        name = company = billing.name
        street, zip_code, city, country = billing.street, billing.zip, billing.city, "DE"
        contact_email = billing.email or email  # E-Mail der Rechnungsadresse gehört zum neuen Kunden in Lexware
        review = [r for r in review if not r.startswith("Adresse im Teilnehmerformular") and not r.startswith("Land")]
    elif billing.kind == NOTE:
        notes.append(f"Hinweis zur Anmeldung: {billing.note}")
    elif billing.kind == AMBIGUOUS:
        review.append(f"Rechnungsadresse unklar ({billing.reason}): {_clean(billing_text)}")
    if not guest_name or "@" not in email:
        review.append("Name oder E-Mail fehlt")

    title, start, end = event_period(event)
    if not start:
        review.append("Termin der Veranstaltung nicht ermittelt")

    neutral_items = []
    for item in items:
        tax = item.get("tax") or {}
        if tax and float((tax.get("amount") or {}).get("amount") or 0) != 0:
            review.append("Wix weist Steuer aus")
        price = float((item.get("price") or {}).get("amount") or 0)
        ticket = _clean(item.get("name"))
        neutral_items.append({
            "name": title or ticket, "description": f"Ticket: {ticket}" if title else "",
            "quantity": item.get("quantity") or 1, "unit_gross": price, "tax_rate": 0,
            "participants": ", ".join(guests),
            **({"article_number": make_number(title, ticket), "article_title": f"{title} – {ticket}"}
               if title and ticket else {})})

    # Gutscheine: Wix nennt den Preis vor dem Rabatt und den Rabatt je Position. Er steht als eigene Zeile auf der Rechnung.
    def money(value: Any) -> float:
        return float(((value or {}).get("amount") if isinstance(value, Mapping) else value) or 0)

    codes = []
    for raw_item in items:
        found = raw_item.get("discount") or {}
        if money(found.get("amount")) > 0:
            codes.append((money(found.get("amount")), _clean(found.get("code") or found.get("name"))))
    if not codes and money((invoice.get("discount") or {}).get("amount")) > 0:
        found = invoice["discount"]
        codes.append((money(found.get("amount")), _clean(found.get("code") or found.get("name"))))
    for amount, code in codes:
        neutral_items.append({"name": f"Rabatt (Gutscheincode {code})" if code else "Rabatt", "quantity": 1,
                              "unit_gross": -amount, "tax_rate": 0, "discount": True})
    summed = sum(float(i["unit_gross"]) * float(i["quantity"]) for i in neutral_items)
    if abs(summed - total) > 0.005:
        review.append(f"Summe der Positionen {summed:.2f} weicht vom Bestellbetrag {total:.2f} ab")

    payload: dict[str, Any] = {
        "source": "events", "order_id": str(order.get("orderNumber")), "created": order.get("created"),
        "payment": {"method": method, "status": "paid" if paid else "unpaid"},
        "customer": {"name": name or email, "company": company, "email": contact_email,
                     "street": street, "zip": zip_code, "city": city, "country": country},
        "items": neutral_items,
        # Kennungen in Wix, damit die Zahlung später dort gemeldet werden kann
        "wix": {"event_id": str(order.get("eventId") or ""), "order_number": str(order.get("orderNumber"))},
    }
    if notes:
        payload["note"] = "\n".join(notes)[:1000]
    if start:
        payload["service_from"], payload["service_to"] = start, end
    if review:
        payload["review"] = "; ".join(review)[:500]
    return payload, ""
