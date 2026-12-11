"""Übersicht aller Bestellungen mit ihrem Stand, für Anzeige in Home Assistant."""
from __future__ import annotations

from datetime import datetime

from .ledger import (
    DELETED, DRAFT, ERROR, INVOICED, MAIL_FAILED, MAIL_SENT, MAIL_WAITING, PAID_DONE, PAID_FAILED, PAID_WAITING, PENDING, REJECTED,
    SKIPPED, Entry,
)

STATE_LABELS = {
    "received": "Eingegangen", PENDING: "Wartet auf Freigabe", "working": "In Arbeit", INVOICED: "Rechnung fertig",
    DRAFT: "Entwurf in Lexware", DELETED: "Entwurf gelöscht", ERROR: "Fehler", REJECTED: "Abgelehnt", SKIPPED: "Übersprungen",
}
PAID_LABELS = {PAID_WAITING: "Wartet auf Bestätigung", PAID_DONE: "Rechnung bezahlt", PAID_FAILED: "Fehler"}
MAIL_LABELS = {MAIL_WAITING: "Wartet auf Bestätigung", MAIL_SENT: "Verschickt", MAIL_FAILED: "Fehler"}
SOURCES = {"events": "Tickets", "shop": "Shop", "booking": "Buchung", "bookings": "Buchung", "inhouse": "Inhouse-Schulung"}
LIMIT = 100


def _paid(entry: Entry) -> str:
    """Zahlungsstand für die Anzeige: Meldung an Wix, sonst bei fertigen Rechnungen: schon bei der Bestellung bezahlt?"""
    if entry.paid_state:
        return PAID_LABELS.get(entry.paid_state, "")
    if entry.state == INVOICED and not entry.test and entry.order:
        return "Offen" if str((entry.order.get("payment") or {}).get("status") or "") == "unpaid" else "Bei Bestellung bezahlt"
    return ""


def _received(stamp: str) -> str:
    """Eingang als TT.MM.JJJJ HH:MM; was sich nicht lesen lässt, bleibt unverändert."""
    try:
        return datetime.fromisoformat(stamp).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return stamp[:16].replace("T", " ")


def _row(entry: Entry) -> dict:
    customer = entry.order.get("customer") or {}
    source = entry.key.split(":", 1)[0]
    row = {
        "key": entry.key,
        "quelle": SOURCES.get(source, source),
        "eingang": _received(entry.received_at),
        "kunde": customer.get("company") or customer.get("name") or "",
        "status": STATE_LABELS.get(entry.state, entry.state),
        "rechnung": entry.invoice_number,
        "bezahlt": _paid(entry),
        "mail": MAIL_LABELS.get(entry.mail_state, ""),
    }
    if entry.test:
        row["test"] = True
    problems = [text for text in (entry.error, entry.paid_error, entry.mail_error) if text]
    if problems:
        row["fehler"] = "; ".join(problems)
    return row


def overview(entries: list[Entry], limit: int = LIMIT) -> list[dict]:
    """Die neuesten Bestellungen zuerst, höchstens `limit`."""
    newest = sorted(entries, key=lambda e: e.received_at, reverse=True)[:limit]
    return [_row(e) for e in newest]
