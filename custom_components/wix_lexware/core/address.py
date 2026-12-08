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

_LABEL = re.compile(r"^\s*(?:abweichende\w*\s+)?rechnung\w*[^:\n]{0,30}:\s*", re.IGNORECASE)
# Überschrift in einer eigenen Zeile ("Rechnungsadresse", "Rechnung bitte an", "Bitte Rechnung an folgende Adresse"): nur diese
# Wörter, und mindestens eines davon nennt die Rechnung oder die Adresse. Alles andere gilt als Empfänger.
_HEADING_WORDS = re.compile(
    r"^(?:abweichende[rn]?|rechnung\w*|adress\w*|anschrift\w*|empf(?:ä|ae)nger\w*|bitte|an|auf|f(?:ü|ue)r|die|der|den|meine|"
    r"unsere|lautet|ist|wie|folgt|folgende[rn]?|folgenderma(?:ß|ss)en|bzw|und|hier|siehe|unten)$", re.IGNORECASE)
_HEADING_KEY = re.compile(r"rechnung|adress|anschrift", re.IGNORECASE)
# Einleitung ohne Doppelpunkt vor dem Empfänger in derselben Zeile: "Rechnung bitte an Firma A, ..."
_INLINE_INTRO = re.compile(r"^\s*(?:bitte\s+)?(?:die\s+)?rechnung\w*\s+(?:bitte\s+)?(?:an|auf|f(?:ü|ue)r)\s+", re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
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
    email: str = ""     # E-Mail-Adresse für die Rechnung, wenn im Text eine steht
    reason: str = ""    # bei AMBIGUOUS: warum


def _is_heading(line: str) -> bool:
    words = [w for w in re.split(r"[\s:,;.\-–]+", line.strip()) if w]
    return bool(words) and len(words) <= 8 and all(_HEADING_WORDS.match(w) for w in words) \
        and any(_HEADING_KEY.search(w) for w in words)


def _strip_intro(text: str) -> str:
    """Entfernt die Einleitung vor dem Empfänger: "Rechnungsadresse:", eine Überschriftenzeile oder "Rechnung bitte an"."""
    stripped = _LABEL.sub("", text, count=1).strip()
    if stripped != text:
        return stripped
    lines = text.splitlines()
    while lines and (not lines[0].strip() or _is_heading(lines[0])):
        lines.pop(0)
    stripped = "\n".join(lines).strip()
    if stripped != text:
        return stripped
    return _INLINE_INTRO.sub("", text, count=1).strip()


def parse_billing_text(text: str) -> Billing:
    cleaned = (text or "").strip()
    if not cleaned:
        return Billing(NONE)
    body = _strip_intro(cleaned)
    zips = _ZIP.findall(body)
    if not zips:
        return Billing(NOTE, note=" ".join(cleaned.split()))
    if len(set(zips)) > 1:
        return Billing(AMBIGUOUS, reason="mehrere Postleitzahlen im Rechnungsadress-Feld")

    # Die Adresse reicht bis zur Zeile mit der Postleitzahl. Danach darf freier Text in eigenen Zeilen folgen
    # (Dank, Hinweis auf die E-Mail), solange er keine Ziffern enthält. Hinter dem Ort in derselben Zeile bleibt es streng.
    lines = body.splitlines()
    zip_line = next(i for i, line in enumerate(lines) if _ZIP.search(line))
    for line in lines[zip_line + 1:]:
        rest = _EMAIL.sub("", line).strip(" .,;:!")
        if not rest or rest.lower() in _COUNTRIES:
            continue
        # Eine Ziffer oder ein einzelnes Wort (vielleicht ein anderes Land) ist kein Schlusssatz: dann lieber ein Mensch.
        if re.search(r"\d", rest) or len(rest.split()) < 3:
            return Billing(AMBIGUOUS, reason="Text hinter dem Ort")
    found = _EMAIL.search(body)
    email = found.group(0) if found else ""
    head = "\n".join(lines[:zip_line + 1])
    tokens = [t.strip() for line in head.splitlines() for t in line.split(",") if t.strip()]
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
                   city=match.group("city").strip(), note=", ".join(notes), email=email)
