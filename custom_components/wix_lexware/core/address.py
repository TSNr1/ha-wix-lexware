"""Liest eine abweichende Rechnungsadresse aus dem Freitextfeld einer Anmeldung.

Das Feld ist frei ausfüllbar: mal eine Zeile mit Kommas, mal mehrere Zeilen, mal nur ein Hinweis.
Die Auswertung ist bewusst streng. Nur was eindeutig als Adresse erkennbar ist, wird als Adresse übernommen.
Alles dazwischen heißt "unklar", und die Rechnung bleibt dann ein Entwurf, den ein Mensch prüft.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

NONE = "none"            # kein Feld ausgefüllt: die Adresse aus dem Formular gilt
NOTE = "note"            # nur ein Hinweis ohne Postleitzahl: Adresse aus dem Formular, Hinweis auf die Rechnung
ADDRESS = "address"      # eindeutig erkannte abweichende Adresse
AMBIGUOUS = "ambiguous"  # sieht nach einer Adresse aus, ist aber nicht eindeutig

_LABEL = re.compile(r"^\s*rechnung\w*[^:\n]{0,30}:\s*", re.IGNORECASE)
_CONTACT = re.compile(r"(z\.?\s*hd|zu\s+händen|c/o|attn|e-?mail|@|tel\b|telefon|ust|steuer)", re.IGNORECASE)
_ZIP = re.compile(r"\b\d{5}\b")
_ZIP_CITY = re.compile(r"^(?P<before>.*?)\s*\b(?P<zip>\d{5})\s+(?P<city>[^\d]+?)\s*$")
_COUNTRIES = {"deutschland", "germany", "de"}


@dataclass(frozen=True)
class Billing:
    kind: str
    name: str = ""
    street: str = ""
    zip: str = ""
    city: str = ""
    note: str = ""      # Zusätze für die Rechnung, zum Beispiel "Z.Hd. Linda Imhoff"
    reason: str = ""    # bei AMBIGUOUS: warum


def parse_billing_text(text: str) -> Billing:
    cleaned = (text or "").strip()
    if not cleaned:
        return Billing(NONE)
    body = _LABEL.sub("", cleaned, count=1).strip()
    zips = _ZIP.findall(body)
    if not zips:
        return Billing(NOTE, note=" ".join(cleaned.split()))
    if len(set(zips)) > 1:
        return Billing(AMBIGUOUS, reason="mehrere Postleitzahlen im Rechnungsadress-Feld")

    tokens = [t.strip() for line in body.splitlines() for t in line.split(",") if t.strip()]
    zip_index = next((i for i, t in enumerate(tokens) if _ZIP.search(t)), None)
    match = _ZIP_CITY.match(tokens[zip_index]) if zip_index is not None else None
    if match is None:
        return Billing(AMBIGUOUS, reason="Postleitzahl ohne erkennbaren Ort")
    after = tokens[zip_index + 1:]
    if any(t.lower() not in _COUNTRIES for t in after):
        return Billing(AMBIGUOUS, reason="Text hinter dem Ort")

    before = [t for t in tokens[:zip_index]]
    street = match.group("before").strip()
    if not street:
        # Die Straße steht in der Zeile davor und enthält eine Hausnummer.
        if not before or not re.search(r"\d", before[-1]) or _CONTACT.search(before[-1]):
            return Billing(AMBIGUOUS, reason="keine Straße mit Hausnummer erkannt")
        street = before.pop()
    extra = [t for t in before if _CONTACT.search(t)]
    recipients = [t for t in before if not _CONTACT.search(t)]
    if len(recipients) != 1:
        return Billing(AMBIGUOUS, reason="Empfänger nicht eindeutig" if recipients else "kein Empfänger erkannt")
    notes = [t for t in extra if "@" not in t]
    return Billing(ADDRESS, name=recipients[0], street=street, zip=match.group("zip"),
                   city=match.group("city").strip(), note=", ".join(notes))
