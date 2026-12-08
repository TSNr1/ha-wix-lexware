"""Ablaufprotokoll aller Bestellungen. Es verhindert doppelte Rechnungen und zeigt, was noch offen ist."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from .models import Order

RECEIVED = "received"
PENDING = "pending_approval"
WORKING = "working"
INVOICED = "invoiced"
DRAFT = "draft_created"
DELETED = "draft_deleted"  # der Entwurf wurde in Lexware gelöscht
ERROR = "error"
REJECTED = "rejected"
SKIPPED = "skipped"  # Bestellung liegt vor dem Startdatum und wird bewusst nicht verarbeitet
# Zustand der Zahlungsmeldung an Wix (nur für Bestellungen, die bei der Bestellung noch unbezahlt waren)
PAID_WAITING = "waiting"  # Lexware meldet bezahlt, die Übernahme nach Wix wartet auf Freigabe
PAID_DONE = "done"        # in Wix als bezahlt markiert (oder dort schon bezahlt)
PAID_FAILED = "failed"    # Wix hat die Änderung abgelehnt, Fehler steht in paid_error
# Zustand der Mail mit der Rechnung an den Kunden
MAIL_WAITING = "waiting"  # versandbereit, wartet auf die Bestätigung in Home Assistant
MAIL_SENT = "sent"
MAIL_FAILED = "failed"    # Fehler steht in mail_error
STATES = (RECEIVED, PENDING, WORKING, INVOICED, DRAFT, DELETED, ERROR, REJECTED, SKIPPED)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Entry:
    key: str
    order: dict
    state: str = RECEIVED
    received_at: str = field(default_factory=_now)
    invoice_id: str = ""
    contact_id: str = ""      # Kunde in Lexware, zu dem die Rechnung gehört
    draft_only: bool = False   # bei der Kundensuche unklar geworden: nur Entwurf, ein Mensch prüft
    invoice_number: str = ""
    pdf_path: str = ""
    error: str = ""
    paid_state: str = ""      # "", PAID_WAITING, PAID_DONE oder PAID_FAILED
    paid_error: str = ""
    mail_state: str = ""      # "", MAIL_WAITING, MAIL_SENT oder MAIL_FAILED
    mail_error: str = ""
    mail_to: str = ""
    mail_sent_at: str = ""
    test: bool = False  # im Testmodus entstanden: nur Entwurf, wird beim Ausschalten des Testmodus vergessen
    updated_at: str = field(default_factory=_now)

    def set(self, state: str, error: str = "") -> None:
        if state not in STATES:
            raise ValueError(f"Unbekannter Zustand: {state}")
        self.state = state
        self.error = error
        self.updated_at = _now()


class Ledger:
    def __init__(self, stored: dict | None = None) -> None:
        self.entries: dict[str, Entry] = {}
        for key, raw in ((stored or {}).get("orders") or {}).items():
            self.entries[key] = Entry(**raw)

    def register(self, order: Order, order_data: dict) -> tuple[Entry, bool]:
        """Legt eine Bestellung an. Ist sie schon bekannt, kommt der vorhandene Eintrag zurück (neu = False)."""
        existing = self.entries.get(order.key)
        if existing is not None:
            return existing, False
        entry = Entry(key=order.key, order=order_data)
        self.entries[order.key] = entry
        return entry, True

    def forget_test_entries(self) -> list[str]:
        """Entfernt alle im Testmodus entstandenen Bestellungen, damit sie später echt verarbeitet werden können."""
        keys = [key for key, entry in self.entries.items() if entry.test]
        for key in keys:
            del self.entries[key]
        return keys

    def in_state(self, state: str) -> list[Entry]:
        return [entry for entry in self.entries.values() if entry.state == state]

    def last_invoice(self) -> Entry | None:
        done = [entry for entry in self.entries.values() if entry.invoice_number]
        return max(done, key=lambda entry: entry.updated_at) if done else None

    def dump(self) -> dict:
        return {"orders": {key: asdict(entry) for key, entry in self.entries.items()}}
