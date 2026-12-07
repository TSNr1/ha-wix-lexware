"""Rechnung per E-Mail an den Kunden schicken.

Die Lexware-API kann keine Rechnung versenden. Die Integration hängt deshalb das PDF, das sie bei Lexware abgeholt und
abgelegt hat, selbst an eine Mail. Bei Firmenkunden ist dieses PDF die E-Rechnung (ZUGFeRD mit eingebettetem XML) und
wird unverändert verschickt. Verschickt werden nur fertige, echte Rechnungen, nie Entwürfe und nie Testbestellungen.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate
from datetime import datetime, timezone
from typing import Awaitable, Callable

from .ledger import INVOICED, MAIL_FAILED, MAIL_SENT, MAIL_WAITING, Entry, Ledger

_LOGGER = logging.getLogger(__name__)

MAIL_OFF = "off"          # keine Mail
MAIL_APPROVE = "approve"  # erst in Home Assistant bestätigen
MAIL_AUTO = "auto"        # gleich nach dem Fertigstellen verschicken
MAIL_MODES = (MAIL_OFF, MAIL_APPROVE, MAIL_AUTO)

DEFAULT_SUBJECT = "Rechnung {number}"
DEFAULT_BODY = "Guten Tag,\n\nanbei erhalten Sie die Rechnung {number}.\n\nMit freundlichen Grüßen\nFIEOM"


@dataclass(frozen=True)
class MailSettings:
    sender: str
    bcc: str = ""
    subject: str = DEFAULT_SUBJECT
    body: str = DEFAULT_BODY


class _Keep(dict):
    """Unbekannte Platzhalter bleiben im Text stehen, statt die Mail zu verhindern."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def fill(template: str, **values: str) -> str:
    try:
        return template.format_map(_Keep(values))
    except (ValueError, IndexError, KeyError):  # zum Beispiel eine einzelne Klammer im Text
        return template


def recipient(entry: Entry) -> str:
    return str((entry.order.get("customer") or {}).get("email") or "").strip()


def why_not(entry: Entry) -> str:
    """Grund, warum zu dieser Bestellung keine Mail verschickt werden kann. Leer, wenn es geht."""
    if entry.test:
        return "Testbestellungen werden nie verschickt"
    if entry.state != INVOICED:
        return "Die Rechnung ist noch nicht fertig"
    if not entry.pdf_path:
        return "Es liegt kein PDF der Rechnung vor"
    if "@" not in recipient(entry):
        return "Es ist keine E-Mail-Adresse des Kunden bekannt"
    return ""


def build_message(entry: Entry, settings: MailSettings, pdf: bytes) -> EmailMessage:
    number = entry.invoice_number or entry.key
    customer = entry.order.get("customer") or {}
    values = {"number": number, "name": str(customer.get("company") or customer.get("name") or "")}
    message = EmailMessage()
    message["From"] = settings.sender
    message["To"] = recipient(entry)
    message["Date"] = formatdate(localtime=True)
    message["Subject"] = " ".join(fill(settings.subject, **values).split())
    message.set_content(fill(settings.body, **values))
    message.add_attachment(pdf, maintype="application", subtype="pdf", filename=f"{number}.pdf")
    return message


class Mailer:
    def __init__(
        self, ledger: Ledger, settings: MailSettings, mode: str,
        send: Callable[[EmailMessage, list[str]], Awaitable[None]],
        read_pdf: Callable[[str], Awaitable[bytes]],
        persist: Callable[[], Awaitable[None]],
        notify: Callable[[str, str], Awaitable[None]],
    ) -> None:
        self.ledger = ledger
        self.settings = settings
        self.mode = mode
        self._send = send
        self._read_pdf = read_pdf
        self._persist = persist
        self._notify = notify

    async def after_invoice(self, entry: Entry) -> None:
        """Wird aufgerufen, wenn eine Rechnung fertig ist. Je nach Modus passiert nichts, es wartet auf die
        Bestätigung, oder die Mail geht gleich raus. Eine Rechnung wird dabei höchstens einmal angefasst."""
        if self.mode not in (MAIL_APPROVE, MAIL_AUTO) or entry.mail_state:
            return
        reason = why_not(entry)
        if reason:
            await self._fail(entry, reason)
        elif self.mode == MAIL_AUTO:
            await self._deliver(entry)
        else:
            entry.mail_state = MAIL_WAITING
            await self._persist()
            await self._notify(
                "Rechnung versandbereit",
                f"{_who(entry)}, {entry.invoice_number or entry.key}: Die Rechnung kann an {recipient(entry)} gehen. "
                f"Verschicken mit wix_lexware.send_invoice_mail ({entry.key}).")

    async def send(self, key: str) -> Entry:
        """Schickt die Mail jetzt: nach Bestätigung, nach einem Fehler oder noch einmal."""
        entry = self.ledger.entries.get(key)
        if entry is None:
            raise KeyError(f"Unbekannte Bestellung: {key}")
        reason = why_not(entry)
        if reason:
            raise ValueError(f"Bestellung {key}: {reason}")
        await self._deliver(entry)
        return entry

    async def _deliver(self, entry: Entry) -> None:
        try:
            pdf = await self._read_pdf(entry.pdf_path)
            message = build_message(entry, self.settings, pdf)
            bcc = [self.settings.bcc] if self.settings.bcc else []
            await self._send(message, [recipient(entry), *bcc])
        except Exception as err:  # noqa: BLE001 - jeder Fehler wird gemeldet, die Rechnung selbst bleibt unberührt
            _LOGGER.warning("Mail zu %s nicht verschickt: %s", entry.key, err)
            await self._fail(entry, f"{type(err).__name__}: {err}")
            return
        entry.mail_state, entry.mail_error = MAIL_SENT, ""
        entry.mail_to = recipient(entry)
        entry.mail_sent_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        await self._persist()

    async def _fail(self, entry: Entry, error: str) -> None:
        entry.mail_state, entry.mail_error = MAIL_FAILED, error
        await self._persist()
        await self._notify(
            "Rechnung nicht per Mail verschickt",
            f"{_who(entry)}, {entry.invoice_number or entry.key}: {error}. "
            f"Noch einmal mit wix_lexware.send_invoice_mail ({entry.key}), oder in Lexware von Hand versenden.")


def _who(entry: Entry) -> str:
    customer = entry.order.get("customer") or {}
    return str(customer.get("company") or customer.get("name") or entry.key)
