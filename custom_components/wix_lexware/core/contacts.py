"""Kunden in Lexware Office: vorhandene Kunden finden, neue anlegen.

Eine Rechnung hängt an einem Kunden (Kontakt) in Lexware, nicht nur an einer Adresse. Gibt es den Kunden schon,
wird er verwendet. Er wird über die E-Mail-Adresse erkannt, bei Firmen über den Namen, jeweils nur bei genauer
Übereinstimmung. Gibt es mehrere Treffer, entscheidet ein Mensch.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from .models import Customer


def norm(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def emails_of(contact: Mapping[str, Any]) -> set[str]:
    """Alle E-Mail-Adressen eines Kontakts, auch die seiner Ansprechpartner (klein geschrieben)."""
    found: set[str] = set()

    def collect(block: Any) -> None:
        if isinstance(block, Mapping):
            for values in block.values():
                if isinstance(values, list):
                    found.update(norm(v) for v in values if isinstance(v, str))

    collect(contact.get("emailAddresses"))
    for person in (contact.get("company") or {}).get("contactPersons") or []:
        if isinstance(person, Mapping):
            value = person.get("emailAddress")
            if isinstance(value, str):
                found.add(norm(value))
    return found


def primary_email(contact: Mapping[str, Any]) -> str:
    """Die Hauptadresse eines Kontakts für den Rechnungsversand: geschäftlich vor Büro vor privat vor sonstige."""
    block = contact.get("emailAddresses")
    if isinstance(block, Mapping):
        for kind in ("business", "office", "private", "other"):
            for value in block.get(kind) or []:
                if isinstance(value, str) and "@" in value:
                    return value.strip()
    return ""


def company_name(contact: Mapping[str, Any]) -> str:
    return norm((contact.get("company") or {}).get("name", ""))


def split_person(name: str) -> tuple[str, str]:
    """(Vorname, Nachname): der letzte Teil ist der Nachname. Ohne Leerzeichen gibt es nur einen Nachnamen."""
    parts = name.split()
    if len(parts) <= 1:
        return "", name.strip()
    return " ".join(parts[:-1]), parts[-1]


def new_contact(customer: Customer) -> dict:
    """Auftrag zum Anlegen eines Kunden in Lexware (POST /v1/contacts)."""
    address: dict = {"countryCode": customer.country}
    for key, value in (("street", customer.street), ("zip", customer.zip), ("city", customer.city)):
        if value:
            address[key] = value
    payload: dict = {"version": 0, "roles": {"customer": {}}, "addresses": {"billing": [address]}}
    if customer.company:
        payload["company"] = {"name": customer.company}
    else:
        first, last = split_person(customer.name)
        payload["person"] = {"lastName": last, **({"firstName": first} if first else {})}
    if customer.email:
        payload["emailAddresses"] = {"business": [customer.email]}
    return payload


ADDRESS_HINT = re.compile(r"adress|anschrift|abweichend", re.IGNORECASE)


def mentions_address(note: str) -> bool:
    """Schreibt der Kunde in seiner Anmerkung etwas zur Adresse (zum Beispiel eine abweichende Rechnungsadresse)?"""
    return bool(ADDRESS_HINT.search(note or ""))


def _plain(text: Any) -> str:
    """Vergleichsform einer Adresse: klein, ohne Umlaute und Satzzeichen, Straße und Str. gleich."""
    value = str(text or "").lower()
    for old, new in (("ß", "ss"), ("ä", "ae"), ("ö", "oe"), ("ü", "ue")):
        value = value.replace(old, new)
    value = re.sub(r"str\b\.?", "strasse", value)
    return re.sub(r"[^a-z0-9]", "", value)


def billing_address(contact: Mapping[str, Any]) -> dict:
    block = (contact.get("addresses") or {}).get("billing") or []
    return dict(block[0]) if block and isinstance(block[0], Mapping) else {}


def address_differs(customer: Customer, contact: Mapping[str, Any]) -> str:
    """Beschreibung des Unterschieds, wenn die Adresse aus der Bestellung nicht zur Rechnungsadresse des Kunden in
    Lexware passt, sonst leer. Verglichen wird nur, was beide Seiten angeben."""
    stored = billing_address(contact)
    if not stored:
        return ""
    for given, kept in ((customer.street, stored.get("street")), (customer.zip, stored.get("zip")),
                        (customer.city, stored.get("city"))):
        if _plain(given) and _plain(kept) and _plain(given) != _plain(kept):
            wanted = ", ".join(x for x in (customer.street, f"{customer.zip} {customer.city}".strip()) if x)
            have = ", ".join(x for x in (stored.get("street"), f"{stored.get('zip') or ''} {stored.get('city') or ''}".strip()) if x)
            return f"Adresse in Wix ({wanted}) weicht von Lexware ({have}) ab"
    return ""
