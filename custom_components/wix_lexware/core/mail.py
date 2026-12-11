"""Rechnung per E-Mail an den Kunden schicken.

Die Lexware-API kann keine Rechnung versenden. Die Integration hängt deshalb das PDF, das sie bei Lexware abgeholt und
abgelegt hat, selbst an eine Mail. Bei Firmenkunden ist dieses PDF die E-Rechnung (ZUGFeRD mit eingebettetem XML) und
wird unverändert verschickt. Verschickt werden nur fertige, echte Rechnungen, nie Entwürfe und nie Testbestellungen.
"""
from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate
from datetime import datetime, timezone
from typing import Awaitable, Callable

from .attachments import attach, check_size
from .models import OrderError, parse_order
from .ledger import INVOICED, MAIL_FAILED, MAIL_SENT, MAIL_WAITING, Entry, Ledger

_LOGGER = logging.getLogger(__name__)

MAIL_OFF = "off"          # keine Mail
MAIL_APPROVE = "approve"  # erst in Home Assistant bestätigen
MAIL_AUTO = "auto"        # gleich nach dem Fertigstellen verschicken
MAIL_MODES = (MAIL_OFF, MAIL_APPROVE, MAIL_AUTO)

DEFAULT_SUBJECT = "Rechnung {number} zur Bestellung {order_id}"
DEFAULT_BODY = ("Guten Tag,\n\nvielen Dank für Ihre Bestellung {order_id}. Im Anhang finden Sie die Rechnung {number} für „{item}“.\n\n"
                "Bei Fragen antworten Sie einfach auf diese Mail.\n\n{signature}")
DEFAULT_SIGNATURE = "Mit freundlichen Grüßen\n{company}"  # gilt, solange keine eigene Signatur eingetragen ist


@dataclass(frozen=True)
class MailSettings:
    sender: str
    bcc: str = ""
    subject: str = DEFAULT_SUBJECT
    body: str = DEFAULT_BODY
    company: dict[str, str] = field(default_factory=dict)  # eigene Firmendaten, Schlüssel wie COMPANY_FIELDS
    attachments: dict[str, tuple[str, ...]] = field(default_factory=dict)  # Quelle (events, shop) -> feste Anhänge


# Eigene Firmendaten aus den Einstellungen: Platzhalter -> Name des Einstellungsfelds
COMPANY_FIELDS = {"company": "company_name", "owner": "company_owner", "company_address": "company_address",
                  "company_phone": "company_phone", "company_email": "company_email", "company_web": "company_web",
                  "company_tax_id": "company_tax_id", "company_bank": "company_bank", "signature": "company_signature"}
ORDER_PLACEHOLDERS = ("number", "name", "first_name", "last_name", "total", "date", "due_date", "order_id", "item",
                      "service_date", "paid", "customer_email", "customer_address", "street", "zip", "city", "country",
                      "items", "quantity", "participants", "payment_method", "order_date", "source", "note", "today")
PLACEHOLDERS = ORDER_PLACEHOLDERS + tuple(COMPANY_FIELDS)
PAYMENT_LABELS = {"paypal": "PayPal", "stripe": "Stripe", "prepayment": "Vorkasse"}
SOURCE_LABELS = {"events": "Ticket", "shop": "Shop", "booking": "Buchung", "bookings": "Buchung", "inhouse": "Inhouse-Schulung"}
UNKNOWN = "siehe Rechnung"


@dataclass
class Details:
    """Was Lexware zu Rechnung und Kunde liefert. Leere Felder werden aus der Bestellung ergänzt oder bleiben leer."""
    address: str = ""
    date: str = ""         # Rechnungsdatum, ISO
    due_date: str = ""     # Fälligkeit, ISO
    total: float | None = None
    pay_text: str = ""     # Zahlungshinweis der Rechnung
    first_name: str = ""
    last_name: str = ""


def _german_date(value: str) -> str:
    try:
        return datetime.fromisoformat(value[:10]).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return ""


def _money(amount: float) -> str:
    return f"{amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " €"


def _split_name(name: str) -> tuple[str, str]:
    parts = name.split()
    return (" ".join(parts[:-1]), parts[-1]) if len(parts) > 1 else ("", name)


def placeholders(entry: Entry, details: Details | None = None, company: dict[str, str] | None = None) -> dict[str, str]:
    """Die Werte für Betreff und Text. Lexware ist die Quelle für Datum, Fälligkeit, Betrag und Zahlungshinweis,
    die Bestellung für den Rest. Was fehlt, steht als \"siehe Rechnung\" oder bleibt leer."""
    details = details or Details()
    customer = entry.order.get("customer") or {}
    values = {name: "" for name in PLACEHOLDERS}
    values["number"] = entry.invoice_number or entry.key
    values["customer_email"] = str(customer.get("email") or "")
    values["street"], values["zip"] = str(customer.get("street") or ""), str(customer.get("zip") or "")
    values["city"], values["country"] = str(customer.get("city") or ""), str(customer.get("country") or "")
    values["customer_address"] = "\n".join(line for line in (
        str(customer.get("company") or ""), str(customer.get("name") or ""), values["street"],
        f"{values['zip']} {values['city']}".strip(), values["country"]) if line)
    payment = entry.order.get("payment") or {}
    values["payment_method"] = PAYMENT_LABELS.get(str(payment.get("method") or ""), str(payment.get("method") or ""))
    values["order_date"] = _german_date(str(entry.order.get("created") or ""))
    values["source"] = SOURCE_LABELS.get(str(entry.order.get("source") or ""), "")
    values["note"] = str(entry.order.get("note") or "")
    values["today"] = datetime.now().strftime("%d.%m.%Y")
    values["name"] = str(customer.get("company") or customer.get("name") or "")
    first, last = (details.first_name, details.last_name) if (details.first_name or details.last_name) else \
        _split_name(str(customer.get("name") or ""))
    values["first_name"], values["last_name"] = first, last
    values["order_id"] = str(entry.order.get("order_id") or "")
    paid = (entry.order.get("payment") or {}).get("status") == "paid"
    total = details.total
    try:
        order = parse_order(entry.order)
    except (OrderError, ValueError, KeyError, TypeError):
        order = None
    if order is not None:
        priced = [i for i in order.items if not i.discount] or list(order.items)
        if priced:
            main = max(priced, key=lambda i: i.unit_gross * i.quantity)
            values["item"] = main.article_title or main.name
        real = [i for i in order.items if not i.discount]
        values["items"] = "\n".join(f"{i.quantity:g} × {i.article_title or i.name}" if not i.discount else i.name
                                    for i in order.items)
        values["quantity"] = f"{sum(i.quantity for i in real):g}"
        values["participants"] = ", ".join(dict.fromkeys(i.participants for i in real if i.participants))
        start, end = order.service_period
        values["service_date"] = " – ".join(dict.fromkeys(d for d in (_german_date(start), _german_date(end)) if d))
        if total is None:
            total = float(sum(i.unit_gross * i.quantity for i in order.items))
    values["total"] = _money(total) if total is not None else UNKNOWN
    values["date"] = _german_date(details.date) or UNKNOWN
    values["due_date"] = _german_date(details.due_date) or UNKNOWN
    values["paid"] = details.pay_text or ("Der Rechnungsbetrag wurde bereits beglichen." if paid else
                                          "Bitte überweisen Sie den Rechnungsbetrag zum angegebenen Fälligkeitsdatum.")
    # Firmendaten zuletzt: der Signaturblock darf selbst Platzhalter wie {company} oder {company_phone} enthalten
    firm = {name: str((company or {}).get(name) or "") for name in COMPANY_FIELDS}
    signature = firm.pop("signature") or DEFAULT_SIGNATURE
    values.update(firm)
    values["signature"] = fill(signature, **values).strip()
    return values


class _Keep(dict):
    """Unbekannte Platzhalter bleiben im Text stehen, statt die Mail zu verhindern."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def fill(template: str, **values: str) -> str:
    try:
        return template.format_map(_Keep(values))
    except (ValueError, IndexError, KeyError):  # zum Beispiel eine einzelne Klammer im Text
        return template


def wix_address(entry: Entry) -> str:
    """Die Adresse, die beim Abruf aus Wix in der Bestellung stand."""
    return str((entry.order.get("customer") or {}).get("email") or "").strip()


def why_not(entry: Entry, address: str) -> str:
    """Grund, warum zu dieser Bestellung keine Mail verschickt werden kann. Leer, wenn es geht."""
    if entry.test:
        return "Testbestellungen werden nie verschickt"
    if entry.state != INVOICED:
        return "Die Rechnung ist noch nicht fertig"
    if not entry.pdf_path:
        return "Es liegt kein PDF der Rechnung vor"
    if "@" not in address:
        return "Es ist keine E-Mail-Adresse des Kunden bekannt"
    return ""


def build_message(entry: Entry, settings: MailSettings, pdf: bytes, address: str,
                  values: dict[str, str] | None = None, extra: Sequence[tuple[str, bytes]] = ()) -> EmailMessage:
    number = entry.invoice_number or entry.key
    values = values if values is not None else placeholders(entry, company=settings.company)
    message = EmailMessage()
    message["From"] = settings.sender
    message["To"] = address
    message["Date"] = formatdate(localtime=True)
    message["Subject"] = " ".join(fill(settings.subject, **values).split())
    message.set_content(fill(settings.body, **values))
    message.add_attachment(pdf, maintype="application", subtype="pdf", filename=f"{number}.pdf")
    attach(message, extra)
    return message


class Mailer:
    def __init__(
        self, ledger: Ledger, settings: MailSettings, mode: str,
        send: Callable[[EmailMessage, list[str]], Awaitable[None]],
        read_pdf: Callable[[Entry], Awaitable[bytes]],
        persist: Callable[[], Awaitable[None]],
        notify: Callable[[str, str], Awaitable[None]],
        lookup: Callable[[Entry], Awaitable[Details]] | None = None,
        read_attachments: Callable[[tuple[str, ...]], Awaitable[list[tuple[str, bytes]]]] | None = None,
    ) -> None:
        self.ledger = ledger
        self.settings = settings
        self._read_attachments = read_attachments
        self.mode = mode
        self._send = send
        self._read_pdf = read_pdf
        self._persist = persist
        self._notify = notify
        self._lookup = lookup  # Adresse des Kunden in Lexware; leer oder Fehler: es gilt die Adresse aus Wix

    async def prepare(self, entry: Entry) -> tuple[str, dict[str, str]]:
        """Adresse und Platzhalterwerte für den Versand: zuerst, was Lexware zur Rechnung und zum Kunden meldet,
        sonst die Angaben aus der Bestellung."""
        details = Details()
        if self._lookup is not None:
            try:
                details = await self._lookup(entry)
            except Exception as err:  # noqa: BLE001 - Lexware nicht erreichbar: mit den Angaben der Bestellung weitermachen
                _LOGGER.warning("Angaben zur Rechnung %s bei Lexware nicht abrufbar: %s", entry.key, err)
        return details.address or wix_address(entry), placeholders(entry, details, self.settings.company)

    async def after_invoice(self, entry: Entry, hold: bool = False) -> None:
        """Wird aufgerufen, wenn eine Rechnung fertig ist. Je nach Modus passiert nichts, es wartet auf die
        Bestätigung, oder die Mail geht gleich raus. Eine Rechnung wird dabei höchstens einmal angefasst.
        Mit `hold` wartet die Mail immer auf die Bestätigung, auch im automatischen Modus (Rechnung von Hand fertiggestellt,
        möglicherweise schon aus Lexware verschickt)."""
        if self.mode not in (MAIL_APPROVE, MAIL_AUTO) or entry.mail_state:
            return
        address, values = await self.prepare(entry)
        reason = why_not(entry, address)
        if reason:
            await self._fail(entry, reason)
        elif self.mode == MAIL_AUTO and not hold:
            await self._deliver(entry, address, values)
        else:
            entry.mail_state = MAIL_WAITING
            await self._persist()
            await self._notify(
                "Rechnung versandbereit",
                f"{who(entry)}, {entry.invoice_number or entry.key}: Die Rechnung kann an {address} gehen. "
                f"Verschicken mit dem Button *Rechnungsmails verschicken* des Geräts Wix → Lexware.")

    async def send(self, key: str) -> Entry:
        """Schickt die Mail jetzt: nach Bestätigung, nach einem Fehler oder noch einmal."""
        entry = self.ledger.entries.get(key)
        if entry is None:
            raise KeyError(f"Unbekannte Bestellung: {key}")
        address, values = await self.prepare(entry)
        reason = why_not(entry, address)
        if reason:
            raise ValueError(f"Bestellung {key}: {reason}")
        await self._deliver(entry, address, values)
        return entry

    def waiting(self) -> list[Entry]:
        """Rechnungen, deren Mail wartet oder gescheitert ist, die ältesten zuerst."""
        return sorted((e for e in self.ledger.entries.values() if e.mail_state in (MAIL_WAITING, MAIL_FAILED)),
                      key=lambda e: e.received_at)

    async def mark_sent(self, key: str) -> Entry:
        """Merkt sich, dass die Rechnung von Hand verschickt wurde (zum Beispiel aus Lexware). Es geht nichts raus."""
        entry = self.ledger.entries.get(key)
        if entry is None:
            raise KeyError(f"Unbekannte Bestellung: {key}")
        if entry.state != INVOICED or entry.test:
            raise ValueError(f"Bestellung {key}: Nur fertige, echte Rechnungen lassen sich als verschickt markieren")
        entry.mail_state, entry.mail_error = MAIL_SENT, ""
        entry.mail_to = "von Hand verschickt"
        entry.mail_sent_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        await self._persist()
        return entry

    async def send_pending(self) -> dict[str, list[str]]:
        """Schickt alle Mails, die auf Bestätigung warten oder fehlgeschlagen sind. Nicht Verschickbares wird übersprungen."""
        result: dict[str, list[str]] = {"sent": [], "failed": [], "skipped": []}
        for entry in sorted(self.ledger.entries.values(), key=lambda e: e.received_at):
            if entry.mail_state not in (MAIL_WAITING, MAIL_FAILED):
                continue
            try:
                done = await self.send(entry.key)
            except ValueError:
                result["skipped"].append(entry.key)
                continue
            result["sent" if done.mail_state == MAIL_SENT else "failed"].append(entry.key)
        return result

    async def _deliver(self, entry: Entry, address: str, values: dict[str, str]) -> None:
        try:
            pdf = await self._read_pdf(entry)
            names = self.settings.attachments.get(entry.key.split(":", 1)[0], ())
            extra = await self._read_attachments(names) if names and self._read_attachments else []
            check_size([pdf, *(data for _, data in extra)])
            message = build_message(entry, self.settings, pdf, address, values, extra)
            bcc = [self.settings.bcc] if self.settings.bcc else []
            await self._send(message, [address, *bcc])
        except Exception as err:  # noqa: BLE001 - jeder Fehler wird gemeldet, die Rechnung selbst bleibt unberührt
            _LOGGER.warning("Mail zu %s nicht verschickt: %s", entry.key, err)
            await self._fail(entry, f"{type(err).__name__}: {err}")
            return
        entry.mail_state, entry.mail_error = MAIL_SENT, ""
        entry.mail_to = address
        entry.mail_sent_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        await self._persist()

    async def _fail(self, entry: Entry, error: str) -> None:
        entry.mail_state, entry.mail_error = MAIL_FAILED, error
        await self._persist()
        await self._notify(
            "Rechnung nicht per Mail verschickt",
            f"{who(entry)}, {entry.invoice_number or entry.key}: {error}. "
            f"Noch einmal mit dem Button *Rechnungsmails verschicken*, oder in Lexware von Hand versenden.")


def who(entry: Entry) -> str:
    customer = entry.order.get("customer") or {}
    return str(customer.get("company") or customer.get("name") or entry.key)
