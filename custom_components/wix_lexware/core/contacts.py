"""Kunden in Lexware Office: vorhandene Kunden finden, neue anlegen.

Eine Rechnung hängt an einem Kunden (Kontakt) in Lexware, nicht nur an einer Adresse. Gibt es den Kunden schon,
wird er verwendet. Er wird über die E-Mail-Adresse erkannt, bei Firmen über den Namen, jeweils nur bei genauer
Übereinstimmung. Gibt es mehrere Treffer, entscheidet ein Mensch.
"""
from __future__ import annotations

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
