"""Zahlung in Lexware → Bestellung in Wix als bezahlt markieren.

Bestellungen mit Vorkasse (zum Beispiel von Hand gebucht) sind in Wix zunächst unbezahlt. Markierst du die Rechnung
in Lexware als bezahlt, kann die Integration die Bestellung in Wix ebenfalls als bezahlt markieren, entweder gleich
oder erst nach deiner Bestätigung in Home Assistant. Lexware wird dabei nur gelesen.
"""
from __future__ import annotations

import logging
from typing import Awaitable, Callable, Protocol

from .ledger import INVOICED, PAID_DONE, PAID_FAILED, PAID_WAITING, Entry, Ledger

_LOGGER = logging.getLogger(__name__)

PAID_OFF = "off"          # keine Meldung an Wix
PAID_APPROVE = "approve"  # erst in Home Assistant bestätigen
PAID_AUTO = "auto"        # gleich in Wix als bezahlt markieren
PAID_MODES = (PAID_OFF, PAID_APPROVE, PAID_AUTO)


class PaymentError(Exception):
    """Die Bestellung konnte in Wix nicht als bezahlt markiert werden. Die Meldung ist für den Nutzer gedacht."""


class LexwarePayments(Protocol):
    async def get_payment(self, voucher_id: str) -> dict: ...


class WixPaid(Protocol):
    async def locate_event_order(self, order_number: str, created: str) -> str: ...
    async def locate_shop_order(self, number: str, created: str) -> str: ...
    async def mark_event_order_paid(self, event_id: str, order_number: str) -> None: ...
    async def mark_shop_order_paid(self, order_id: str) -> None: ...


def lexware_paid(payment: dict) -> bool:
    """Lexware führt eine Rechnung als bezahlt, wenn nichts mehr offen ist."""
    if str(payment.get("paymentStatus") or "") != "balanced":
        return False
    try:
        return float(payment.get("openAmount") or 0) == 0
    except (TypeError, ValueError):
        return False


def unpaid_when_ordered(entry: Entry) -> bool:
    return str((entry.order.get("payment") or {}).get("status") or "") == "unpaid"


class PaymentSync:
    def __init__(
        self, ledger: Ledger, lexware: LexwarePayments, wix: WixPaid | None, mode: str,
        persist: Callable[[], Awaitable[None]], notify: Callable[[str, str], Awaitable[None]],
    ) -> None:
        self.ledger = ledger
        self.lexware = lexware
        self.wix = wix
        self.mode = mode
        self._persist = persist
        self._notify = notify

    def candidates(self, voucher_id: str = "") -> list[Entry]:
        """Echte, fertiggestellte Rechnungen zu Bestellungen, die bei der Bestellung noch unbezahlt waren und
        über die Wix noch nichts erfahren hat (Rechnungen zu Terminbuchungen gehören nicht dazu: es gibt keine Bestellung in Wix). Mit `voucher_id` nur die Rechnung mit dieser Kennung."""
        return [
            e for e in self.ledger.entries.values()
            if e.state == INVOICED and not e.test and e.invoice_id and not e.paid_state
            and not e.key.startswith("inhouse:") and unpaid_when_ordered(e) and (not voucher_id or e.invoice_id == voucher_id)]

    async def check(self, voucher_id: str = "") -> list[str]:
        """Fragt Lexware nach dem Zahlungsstand und gibt bezahlte Rechnungen an Wix weiter (je nach Modus gleich oder
        zur Bestätigung). Gibt die Schlüssel der Bestellungen zurück, bei denen sich etwas getan hat."""
        if self.mode not in (PAID_APPROVE, PAID_AUTO):
            return []
        handled: list[str] = []
        for entry in self.candidates(voucher_id):
            try:
                payment = await self.lexware.get_payment(entry.invoice_id)
            except Exception as err:  # noqa: BLE001 - eine nicht lesbare Rechnung darf die anderen nicht aufhalten
                _LOGGER.warning("Zahlungsstand von %s nicht lesbar: %s", entry.key, err)
                continue
            if not lexware_paid(payment):
                continue
            handled.append(entry.key)
            if self.mode == PAID_AUTO:
                await self._mark(entry)
            else:
                entry.paid_state = PAID_WAITING
                await self._persist()
                await self._notify(
                    "Rechnung bezahlt, in Wix bestätigen?",
                    f"{_who(entry)}, {entry.invoice_number or entry.key}: In Lexware als bezahlt markiert. "
                    f"In Wix als bezahlt markieren: Auswahl *Wartende Zahlung* und Knopf am Gerät Wix → Lexware, "
                    f"oder wix_lexware.confirm_payment ({entry.key}).")
        return handled

    def waiting(self) -> list[Entry]:
        """Bestellungen, deren Zahlung auf die Meldung an Wix wartet oder gescheitert ist, die ältesten zuerst."""
        return sorted((e for e in self.ledger.entries.values() if e.paid_state in (PAID_WAITING, PAID_FAILED)),
                      key=lambda e: e.received_at)

    async def confirm_all(self) -> dict[str, list[str]]:
        """Meldet alle wartenden (und gescheiterten) Zahlungen an Wix."""
        result: dict[str, list[str]] = {"done": [], "failed": []}
        for entry in self.waiting():
            await self._mark(entry)
            result["done" if entry.paid_state == PAID_DONE else "failed"].append(entry.key)
        return result

    async def confirm(self, key: str) -> Entry:
        """Markiert die Bestellung in Wix als bezahlt, nach Bestätigung (oder erneuter Versuch nach einem Fehler)."""
        entry = self.ledger.entries.get(key)
        if entry is None:
            raise KeyError(f"Unbekannte Bestellung: {key}")
        if entry.paid_state not in (PAID_WAITING, PAID_FAILED):
            raise ValueError(f"Bestellung {key} wartet nicht auf die Bestätigung der Zahlung")
        await self._mark(entry)
        return entry

    async def _mark(self, entry: Entry) -> None:
        try:
            await self._call_wix(entry)
        except PaymentError as err:
            entry.paid_state, entry.paid_error = PAID_FAILED, str(err)
            await self._persist()
            await self._notify(
                "Zahlung nicht an Wix gemeldet",
                f"{_who(entry)}, {entry.key}: {err} Bitte in Wix von Hand als bezahlt markieren "
                f"(oder wix_lexware.confirm_payment erneut ausführen).")
            return
        entry.paid_state, entry.paid_error = PAID_DONE, ""
        await self._persist()

    async def _call_wix(self, entry: Entry) -> None:
        if self.wix is None:
            raise PaymentError("Es ist kein Wix-Schlüssel eingetragen.")
        ids = entry.order.get("wix") or {}
        source, number = entry.key.split(":", 1)
        created = str(entry.order.get("created") or "")
        try:
            if source == "events":
                # Ältere Einträge und Bestellungen aus dem Webhook tragen die Kennung nicht: dann in Wix nachschlagen.
                event_id = ids.get("event_id") or await self.wix.locate_event_order(number, created)
                if not event_id:
                    raise PaymentError("Die Bestellung wurde in Wix nicht gefunden.")
                await self.wix.mark_event_order_paid(event_id, ids.get("order_number") or number)
            elif source == "shop":
                order_id = ids.get("order_id") or await self.wix.locate_shop_order(number, created)
                if not order_id:
                    raise PaymentError("Die Bestellung wurde in Wix nicht gefunden.")
                await self.wix.mark_shop_order_paid(order_id)
            else:
                raise PaymentError(f"Für Bestellungen aus {source} gibt es das noch nicht.")
        except PaymentError:
            raise
        except Exception as err:  # noqa: BLE001 - jede Antwort von Wix wird zur Meldung an den Nutzer
            raise PaymentError(f"Wix hat die Änderung nicht angenommen ({err}).") from err


def _who(entry: Entry) -> str:
    customer = entry.order.get("customer") or {}
    return str(customer.get("company") or customer.get("name") or entry.key)
