"""Verbindet Webhook, Ablaufprotokoll und Lexware-Verarbeitung mit Home Assistant."""
from __future__ import annotations

import asyncio
import hmac
import logging
import re
import smtplib
import ssl
from email.message import EmailMessage
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

from aiohttp import web

from homeassistant.components import persistent_notification, webhook
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

from .const import (
    CONF_API_KEY, CONF_WIX_API_KEY, CONF_WIX_SITE_ID, CONF_MODE, CONF_NOTIFY, CONF_DASHBOARD_URL, CONF_PAYMENT_DAYS, CONF_SECRET, CONF_START_DATE, CONF_TEST_FROM, CONF_TEST_TO, CONF_VATFREE, CONF_SYNC_PRICES,
    CONF_PDF_KEEP_DAYS, CONF_POLL_MINUTES, CONF_WEBHOOK_ID, DEFAULT_PAYMENT_DAYS, DEFAULT_PDF_KEEP_DAYS, DEFAULT_POLL_MINUTES, DOMAIN, FETCH_OVERLAP_DAYS, PDF_DIR, SECRET_HEADER, SIGNAL_UPDATE, STORAGE_KEY, STORAGE_VERSION,
    CONF_CLOSING_TEXT, CONF_PAID_SYNC, LEXWARE_PAYMENT_EVENT,
    CONF_MAIL_BCC, CONF_MAIL_BODY, CONF_COMPANY_NAME, CONF_COMPANY_OWNER, CONF_COMPANY_ADDRESS, CONF_COMPANY_PHONE, CONF_COMPANY_EMAIL, CONF_COMPANY_WEB, CONF_COMPANY_TAX_ID, CONF_COMPANY_BANK, CONF_COMPANY_SIGNATURE, CONF_MAIL_FROM, CONF_MAIL_MODE, CONF_MAIL_SUBJECT, CONF_SMTP_HOST,
    CONF_SMTP_PASSWORD, CONF_SMTP_PORT, CONF_SMTP_SECURITY, CONF_SMTP_USER, SMTP_SSL, SMTP_STARTTLS,
    TAX_NOTES,
)
from .core.ledger import RECEIVED, SKIPPED, WORKING, Entry, Ledger
from .core.lexware import InvoiceSettings
from .core.contacts import primary_email
from .core.mail import COMPANY_FIELDS, DEFAULT_BODY, DEFAULT_SUBJECT, MAIL_APPROVE, MAIL_AUTO, MAIL_OFF, Details, MailSettings, Mailer, who
from .core.paid import PAID_APPROVE, PAID_OFF, PaymentSync
from .core.models import OrderError, parse_order
from .core.wix_events import convert as convert_event_order
from .core.wix_shop import convert as convert_shop_order
from .core.processor import MODE_APPROVE, MODE_AUTO, Processor
from .lexware_client import LexwareClient, LexwareError
from .wix_client import APP_STORES, WixAuthError, WixClient, WixError

_LOGGER = logging.getLogger(__name__)


def _dashboard_link(value: object) -> str:
    """Macht aus der Eingabe einen Pfad für die Companion-App, zum Beispiel `/dashboard-wix/uebersicht`."""
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" in text:
        text = "/" + text.split("://", 1)[1].partition("/")[2]
    return text if text.startswith("/") else "/" + text


class WixLexwareManager:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.ledger = Ledger()
        self.processor: Processor | None = None
        self.wix: WixClient | None = None
        self.payments: PaymentSync | None = None
        self.mailer: Mailer | None = None
        self._lexware: LexwareClient | None = None
        self.mail_choice = ""                      # in der Auswahl gewählte Rechnung (Bestellschlüssel)
        self.payment_choice = ""                   # in der Auswahl gewählte Zahlung (Bestellschlüssel)
        self.mail_auto: bool | None = None         # Schalter: Rechnungsmails automatisch verschicken (None: gilt die Einstellung)
        self._mail_auto_base = ""                  # Einstellung, bei der der Schalter gesetzt wurde
        self.auto_fetch = False                    # Schalter: Bestellungen automatisch abholen (sonst nur auf Knopfdruck)
        self.last_fetch: dict[str, str] = {}       # je Quelle (events, shop): Tag des letzten erfolgreichen Abrufs
        self.last_fetch_at: datetime | None = None  # Zeitpunkt des letzten erfolgreichen Abrufs
        self._fetch_lock = asyncio.Lock()
        self._unsub_poll: CALLBACK_TYPE | None = None
        self._unsub_cleanup: CALLBACK_TYPE | None = None
        self._poll_error = ""

    @property
    def test_mode(self) -> bool:
        """Testmodus: nur Entwürfe. Ohne gespeicherten Wert ist er an, damit nichts versehentlich echt entsteht."""
        return self.processor.test_mode if self.processor else True

    @property
    def _config(self) -> dict[str, Any]:
        return {**self.entry.data, **self.entry.options}

    @property
    def webhook_id(self) -> str:
        return self.entry.data[CONF_WEBHOOK_ID]

    @property
    def lexware_webhook_id(self) -> str:
        """Adresse, an die Lexware Zahlungsänderungen meldet. Sie ist nur ein Anstoß: der Zahlungsstand wird danach
        bei Lexware selbst abgefragt, ein gefälschter Aufruf kann also nichts auslösen."""
        return f"{self.webhook_id}_lexware"

    @property
    def configured_mail_mode(self) -> str:
        return str(self._config.get(CONF_MAIL_MODE, MAIL_APPROVE))

    @property
    def mail_mode(self) -> str:
        """Der Schalter *Rechnungsmails automatisch verschicken* wählt zwischen Bestätigung und Automatik. Er gilt, solange
        die Einstellung dieselbe ist wie beim Umlegen und nicht auf *keine Mail* steht."""
        base = self.configured_mail_mode
        if base == MAIL_OFF or self.mail_auto is None or self._mail_auto_base != base:
            return base
        return MAIL_AUTO if self.mail_auto else MAIL_APPROVE

    @property
    def paid_sync_mode(self) -> str:
        return str(self._config.get(CONF_PAID_SYNC, PAID_APPROVE))

    async def async_setup(self) -> None:
        config = self._config
        stored = await self._store.async_load()
        self.ledger = Ledger(stored)
        self.auto_fetch = bool((stored or {}).get("auto_fetch", False))
        raw_auto = (stored or {}).get("mail_auto")
        self.mail_auto = None if raw_auto is None else bool(raw_auto)
        self._mail_auto_base = str((stored or {}).get("mail_auto_base") or "")
        self.last_fetch = dict((stored or {}).get("last_fetch") or {})
        raw_at = (stored or {}).get("last_fetch_at")
        self.last_fetch_at = datetime.fromisoformat(raw_at) if raw_at else None
        client = LexwareClient(async_get_clientsession(self.hass), config[CONF_API_KEY])
        self._lexware = client
        if config.get(CONF_WIX_API_KEY):
            self.wix = WixClient(
                async_get_clientsession(self.hass), config[CONF_WIX_API_KEY], config.get(CONF_WIX_SITE_ID, ""))
        settings = InvoiceSettings(
            payment_term_days=int(config.get(CONF_PAYMENT_DAYS, DEFAULT_PAYMENT_DAYS)),
            vatfree_when_zero=bool(config.get(CONF_VATFREE, False)),
            sync_prices=bool(config.get(CONF_SYNC_PRICES, False)),
            timezone=self.hass.config.time_zone,
            tax_notes={source: config.get(key, default) for source, (key, default) in TAX_NOTES.items()},
            closing_text=str(config.get(CONF_CLOSING_TEXT, "") or ""))
        user = str(config.get(CONF_SMTP_USER) or "")
        self.mailer = Mailer(
            self.ledger,
            MailSettings(
                sender=str(config.get(CONF_MAIL_FROM) or user), bcc=str(config.get(CONF_MAIL_BCC) or ""),
                subject=str(config.get(CONF_MAIL_SUBJECT) or DEFAULT_SUBJECT), body=str(config.get(CONF_MAIL_BODY) or DEFAULT_BODY),
                company={name: str(config.get(key) or "") for name, key in COMPANY_FIELDS.items()}),
            self.mail_mode, send=self._smtp_send, read_pdf=lambda entry: self._fresh_pdf(client, entry), persist=self._persist, notify=self._notify,
            lookup=lambda entry: self._lexware_details(client, entry))
        self.processor = Processor(
            self.ledger, client, settings, config.get(CONF_MODE, MODE_AUTO),
            persist=self._persist, save_pdf=self._save_pdf, notify=self._notify,
            after_invoice=self.mailer.after_invoice,
            start_date=date.fromisoformat(config[CONF_START_DATE]) if config.get(CONF_START_DATE) else None,
            test_mode=bool((stored or {}).get("test_mode", True)),
            test_from=date.fromisoformat(config[CONF_TEST_FROM]) if config.get(CONF_TEST_FROM) else None,
            test_to=date.fromisoformat(config[CONF_TEST_TO]) if config.get(CONF_TEST_TO) else None)
        self.payments = PaymentSync(
            self.ledger, client, self.wix, self.paid_sync_mode, persist=self._persist, notify=self._notify)
        await self._reconsider_skipped((stored or {}).get("start_date_applied"))
        webhook.async_register(
            self.hass, DOMAIN, "Wix → Lexware", self.webhook_id, self._handle_webhook, allowed_methods=["POST"])
        webhook.async_register(
            self.hass, DOMAIN, "Lexware → Wix (Zahlungen)", self.lexware_webhook_id, self._handle_lexware_webhook,
            allowed_methods=["HEAD", "POST"])
        if self.paid_sync_mode != PAID_OFF:
            self.entry.async_create_background_task(self.hass, self._ensure_subscription(), f"{DOMAIN}_subscription")
        # Nach einem Neustart weitermachen, was mittendrin stehen geblieben ist (auch bereits freigegebene Bestellungen).
        for entry in [*self.ledger.in_state(RECEIVED), *self.ledger.in_state(WORKING)]:
            self._schedule(entry.key)
        if self.auto_fetch and self.wix is not None:
            self._start_polling()
        self._unsub_cleanup = async_track_time_interval(self.hass, self.async_cleanup_pdfs, timedelta(hours=24))
        self.entry.async_create_background_task(self.hass, self.async_cleanup_pdfs(), f"{DOMAIN}_pdf_cleanup")

    async def _reconsider_skipped(self, applied: str | None) -> None:
        """Wird das Startdatum nach vorn verschoben, werden Bestellungen wieder geprüft, die wegen des alten
        Startdatums ausgelassen wurden. Ihr Schlüssel wird vergessen, und der nächste Abruf reicht bis zum neuen
        Startdatum zurück, auch wenn keine Bestellung ausgelassen wurde (der Abruf geht sonst nur wenige Tage hinter den
        letzten Abruf zurück). Ist nicht bekannt, welches Startdatum vorher galt (Einrichtung vor Version 0.6.4),
        gilt das auch."""
        assert self.processor is not None
        start = self.processor.start_date
        if start is None:
            return
        moved_earlier = applied is None or date.fromisoformat(applied) > start
        if moved_earlier:
            skipped = [e.key for e in self.ledger.in_state(SKIPPED) if not e.test]
            for key in skipped:
                del self.ledger.entries[key]
            self.last_fetch = {source: start.isoformat() for source in self.last_fetch}
        if moved_earlier or applied != start.isoformat():
            await self._persist()

    def async_unload(self) -> None:
        self._stop_polling()
        if self._unsub_cleanup is not None:
            self._unsub_cleanup()
            self._unsub_cleanup = None
        webhook.async_unregister(self.hass, self.webhook_id)
        webhook.async_unregister(self.hass, self.lexware_webhook_id)

    async def _handle_webhook(self, hass: HomeAssistant, webhook_id: str, request: web.Request) -> web.Response:
        given = request.headers.get(SECRET_HEADER, "")
        if not hmac.compare_digest(given.encode(), self._config[CONF_SECRET].encode()):
            _LOGGER.warning("Webhook mit falschem Geheimnis abgewiesen")
            return web.json_response({"error": "unauthorized"}, status=401)
        try:
            payload = await request.json()
        except ValueError:
            return web.json_response({"error": "kein gültiges JSON"}, status=400)
        try:
            order = parse_order(payload)
        except OrderError as err:
            # Nur die Fehlerart ins Protokoll, nie die Bestelldaten (personenbezogen).
            _LOGGER.warning("Bestellung abgewiesen: %s", err)
            return web.json_response({"error": str(err)}, status=422)
        assert self.processor is not None
        entry, new = await self.processor.receive(order, payload)
        if new and entry.state == RECEIVED:
            self._schedule(entry.key)
        return web.json_response({"status": entry.state, "duplicate": not new})

    async def _handle_lexware_webhook(self, hass: HomeAssistant, webhook_id: str, request: web.Request) -> web.Response:
        """Lexware meldet eine geänderte Zahlung. Die Antwort kommt sofort (Lexware wartet nur 5 Sekunden)."""
        if request.method == "HEAD":  # Lexware prüft damit beim Anlegen das Zertifikat
            return web.Response(status=200)
        voucher_id = ""
        try:
            payload = await request.json()
            voucher_id = str(payload.get("resourceId") or "") if isinstance(payload, dict) else ""
        except ValueError:
            pass
        if voucher_id and self.payments is not None:
            self.entry.async_create_background_task(
                self.hass, self.async_sync_payments(voucher_id), f"{DOMAIN}_payment_{voucher_id}")
        return web.Response(status=200)

    async def _ensure_subscription(self) -> None:
        """Meldet bei Lexware das Ereignis "Zahlung geändert" an, falls es noch nicht angemeldet ist."""
        assert self._lexware is not None
        try:
            url = webhook.async_generate_url(self.hass, self.lexware_webhook_id)
        except Exception:  # noqa: BLE001 - ohne erreichbare Adresse gibt es keine Meldung von Lexware
            url = ""
        if not url.startswith("https://"):
            _LOGGER.warning("Lexware kann Zahlungen nur an eine öffentliche https-Adresse melden; Abgleich nur beim Abruf")
            return
        try:
            known = await self._lexware.list_event_subscriptions()
            if not any(s.get("eventType") == LEXWARE_PAYMENT_EVENT and s.get("callbackUrl") == url for s in known):
                await self._lexware.create_event_subscription(LEXWARE_PAYMENT_EVENT, url)
        except LexwareError as err:
            _LOGGER.warning("Meldung von Zahlungen bei Lexware nicht angelegt: %s", err)

    async def async_sync_payments(self, voucher_id: str = "") -> list[str]:
        """Prüft bei Lexware, welche Rechnungen bezahlt sind, und gibt sie an Wix weiter (Modus beachtet)."""
        if self.processor is not None and not voucher_id:
            await self.processor.sync_drafts()  # was aus den Entwürfen in Lexware geworden ist
        if self.payments is None:
            return []
        return await self.payments.check(voucher_id)

    async def async_send_pending_mails(self) -> dict[str, list[str]]:
        assert self.mailer is not None
        return await self.mailer.send_pending()

    async def async_show_invoice(self, key: str) -> dict:
        """Die Rechnung und den Kunden zu einer Bestellung, wie Lexware sie liefert (nur lesend)."""
        entry = self.ledger.entries.get(key)
        if entry is None:
            raise KeyError(f"Unbekannte Bestellung: {key}")
        if not entry.invoice_id:
            raise ValueError(f"Bestellung {key}: Es gibt noch keine Rechnung in Lexware")
        result: dict[str, Any] = {"invoice": await self._lexware.get_invoice(entry.invoice_id)}
        if entry.contact_id:
            result["contact"] = await self._lexware.get_contact(entry.contact_id)
        return result

    async def async_confirm_payment(self, key: str) -> None:
        assert self.payments is not None
        await self.payments.confirm(key)

    def payment_options(self) -> dict[str, str]:
        """Auswahl für die Zahlungen, die auf die Meldung an Wix warten: Beschriftung -> Bestellschlüssel."""
        assert self.payments is not None
        return {f"{who(e)}, {e.invoice_number or e.key}": e.key for e in self.payments.waiting()}

    async def async_selected_payment(self) -> str:
        """Meldet die in der Auswahl gewählte Zahlung an Wix. Gibt deren Beschriftung zurück."""
        assert self.payments is not None
        key = self.payment_choice
        label = next((name for name, k in self.payment_options().items() if k == key), "")
        if not key or not label:
            self.payment_choice = ""
            raise HomeAssistantError("Es ist keine Zahlung in der Auswahl gewählt")
        entry = await self.payments.confirm(key)
        self.payment_choice = ""
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)
        if entry.paid_state != "done":
            raise HomeAssistantError(f"{label}: {entry.paid_error or 'Wix hat die Zahlung nicht angenommen'}")
        return label

    async def async_confirm_all_payments(self) -> dict[str, list[str]]:
        assert self.payments is not None
        result = await self.payments.confirm_all()
        self.payment_choice = ""
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)
        return result

    def _schedule(self, key: str) -> None:
        assert self.processor is not None
        self.entry.async_create_background_task(
            self.hass, self.processor.process(key), f"{DOMAIN}_process_{key}")

    async def _persist(self) -> None:
        await self._store.async_save({
            **self.ledger.dump(), "test_mode": self.test_mode, "auto_fetch": self.auto_fetch,
            "mail_auto": self.mail_auto, "mail_auto_base": self._mail_auto_base,
            "last_fetch": self.last_fetch,
            "start_date_applied": self.processor.start_date.isoformat() if self.processor and self.processor.start_date else None,
            "last_fetch_at": self.last_fetch_at.isoformat() if self.last_fetch_at else None})
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    async def _save_pdf(self, name: str, data: bytes) -> str:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name)
        path = Path(self.hass.config.path(*PDF_DIR, f"{safe}.pdf"))

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        await self.hass.async_add_executor_job(write)
        return str(path)

    async def _lexware_details(self, client: LexwareClient, entry: Entry) -> Details:
        """Rechnung und Kunde der Bestellung bei Lexware: Adresse, Datum, Fälligkeit, Betrag, Zahlungshinweis, Name."""
        details = Details()
        try:
            invoice = await client.get_invoice(entry.invoice_id) if entry.invoice_id else {}
        except LexwareError as err:  # was fehlt, ergänzt die Integration aus der Bestellung
            _LOGGER.warning("Rechnung %s bei Lexware nicht abrufbar: %s", entry.key, err)
            invoice = {}
        if invoice:
            details.date = str(invoice.get("voucherDate") or "")
            details.due_date = str(invoice.get("dueDate") or "")
            gross = (invoice.get("totalPrice") or {}).get("totalGrossAmount")
            details.total = float(gross) if gross is not None else None
            details.pay_text = str((invoice.get("paymentConditions") or {}).get("paymentTermLabel") or "").strip()
        try:
            contact = await client.get_contact(entry.contact_id) if entry.contact_id else {}
        except LexwareError as err:
            _LOGGER.warning("Kunde zu %s bei Lexware nicht abrufbar: %s", entry.key, err)
            contact = {}
        if contact:
            details.address = primary_email(contact)
            person = contact.get("person") or {}
            details.first_name = str(person.get("firstName") or "")
            details.last_name = str(person.get("lastName") or "")
        return details

    async def _read_pdf(self, path: str) -> bytes:
        return await self.hass.async_add_executor_job(Path(path).read_bytes)

    async def _fresh_pdf(self, client: LexwareClient, entry: Entry) -> bytes:
        """Die Rechnung für den Mailanhang: frisch aus Lexware, damit Änderungen von Hand (Datum, Text) mitkommen.
        Eine noch vorhandene Kopie wird aufgefrischt, eine aufgeräumte nicht neu angelegt. Ist Lexware nicht erreichbar,
        gilt die Kopie vom Anlegen."""
        try:
            pdf = await client.get_invoice_pdf(entry.invoice_id)
        except LexwareError as err:
            _LOGGER.warning("PDF zu %s bei Lexware nicht abrufbar, es gilt die gespeicherte Kopie: %s", entry.key, err)
            return await self._read_pdf(entry.pdf_path)
        if entry.pdf_path and await self.hass.async_add_executor_job(Path(entry.pdf_path).exists):
            entry.pdf_path = await self._save_pdf(entry.invoice_number or entry.invoice_id, pdf)
        return pdf

    @property
    def pdf_keep_days(self) -> int:
        return max(0, int(self._config.get(CONF_PDF_KEEP_DAYS, DEFAULT_PDF_KEEP_DAYS)))

    async def async_cleanup_pdfs(self, _now: datetime | None = None) -> list[str]:
        """Löscht gespeicherte PDF-Kopien, die älter sind als eingestellt. Nur Kopien, deren Mail erledigt ist
        (verschickt, von Hand verschickt oder kein Mailversand); wartende und gescheiterte Mails behalten ihre Kopie.
        Die Rechnung selbst bleibt in Lexware, bei einem Versand wird die PDF dort frisch geholt."""
        days = self.pdf_keep_days
        if days == 0:
            return []
        mail_off = self.mail_mode == MAIL_OFF
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).timestamp()
        paths = sorted({e.pdf_path for e in self.ledger.entries.values()
                        if e.pdf_path and (e.mail_state == "sent" or (not e.mail_state and mail_off))})
        blocked = {e.pdf_path for e in self.ledger.entries.values() if e.pdf_path and e.mail_state in ("waiting", "failed")}

        def clean() -> list[str]:
            removed = []
            for name in paths:
                path = Path(name)
                try:
                    if name not in blocked and path.stat().st_mtime < cutoff:
                        path.unlink()
                        removed.append(path.name)
                except FileNotFoundError:
                    continue
                except OSError as err:
                    _LOGGER.warning("PDF-Kopie %s nicht gelöscht: %s", path.name, err)
            return removed

        removed = await self.hass.async_add_executor_job(clean)
        if removed:
            _LOGGER.info("%d alte PDF-Kopie(n) gelöscht", len(removed))
        return removed

    async def _smtp_send(self, message: EmailMessage, recipients: list[str]) -> None:
        """Schickt die Mail über das eingetragene Postfach. Läuft im Hintergrund, damit Home Assistant nicht wartet."""
        config = self._config
        host = str(config.get(CONF_SMTP_HOST) or "").strip()
        user = str(config.get(CONF_SMTP_USER) or "")
        if not host or not user:
            raise HomeAssistantError("Der Mailserver (SMTP) ist in den Einstellungen nicht eingetragen")
        port = int(config.get(CONF_SMTP_PORT) or 587)
        security = str(config.get(CONF_SMTP_SECURITY) or SMTP_STARTTLS)
        password = "".join(str(config.get(CONF_SMTP_PASSWORD) or "").split())  # Google zeigt App-Passwörter mit Leerzeichen

        def send() -> None:
            context = ssl.create_default_context()
            step = "Verbindung zu " + f"{host}:{port}"
            try:
                if security == SMTP_SSL:
                    server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=30, context=context)
                else:
                    server = smtplib.SMTP(host, port, timeout=30)
                with server:
                    if security != SMTP_SSL:
                        step = "Umschalten auf STARTTLS"
                        server.starttls(context=context)
                    step = "Anmeldung"
                    server.login(user, password)
                    step = "Senden der Mail"
                    server.send_message(message, to_addrs=recipients)
            except smtplib.SMTPAuthenticationError as err:
                raise HomeAssistantError(
                    f"Anmeldung abgelehnt ({err.smtp_code}). Benutzer oder Passwort stimmen nicht; "
                    "bei Google ein App-Passwort verwenden") from err
            except (smtplib.SMTPException, OSError) as err:
                raise HomeAssistantError(
                    f"Fehler bei: {step} ({host}:{port}, {security}): {type(err).__name__}: {err}") from err

        await self.hass.async_add_executor_job(send)

    async def async_send_invoice_mail(self, key: str) -> None:
        assert self.mailer is not None
        entry = await self.mailer.send(key)
        if entry.mail_state != "sent":
            raise HomeAssistantError(entry.mail_error or "Die Mail wurde nicht verschickt")

    def mail_options(self) -> dict[str, str]:
        """Auswahl für die Rechnungen mit wartender Mail: Beschriftung -> Bestellschlüssel."""
        assert self.mailer is not None
        return {f"{who(e)}, {e.invoice_number or e.key}": e.key for e in self.mailer.waiting()}

    async def async_mark_mail_sent(self, key: str) -> None:
        assert self.mailer is not None
        await self.mailer.mark_sent(key)

    async def async_selected_mail(self, action: str) -> str:
        """Wendet 'mark' oder 'send' auf die in der Auswahl gewählte Rechnung an. Gibt deren Beschriftung zurück."""
        key = self.mail_choice
        label = next((name for name, k in self.mail_options().items() if k == key), "")
        if not key or not label:
            self.mail_choice = ""
            raise HomeAssistantError("Es ist keine Rechnung in der Auswahl gewählt")
        if action == "mark":
            await self.async_mark_mail_sent(key)
        else:
            await self.async_send_invoice_mail(key)
        self.mail_choice = ""
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)
        return label

    async def _notify(self, title: str, message: str) -> None:
        persistent_notification.async_create(
            self.hass, message, title=title, notification_id=f"{DOMAIN}_{abs(hash((title, message)))}")
        service = self._config.get(CONF_NOTIFY)
        if service:
            try:
                payload: dict = {"title": title, "message": message}
                link = _dashboard_link(self._config.get(CONF_DASHBOARD_URL))
                if link:  # Companion-App: Antippen öffnet das Dashboard (iOS: url, Android: clickAction)
                    payload["data"] = {"url": link, "clickAction": link}
                await self.hass.services.async_call("notify", service, payload, blocking=True)
            except Exception:  # noqa: BLE001 - eine kaputte Benachrichtigung darf die Rechnung nicht aufhalten
                _LOGGER.warning("Benachrichtigung über notify.%s fehlgeschlagen", service)

    async def async_set_test_mode(self, on: bool) -> None:
        assert self.processor is not None
        forgotten = await self.processor.set_test_mode(on)
        if not on:
            extra = f" {len(forgotten)} Testbestellung(en) wurden vergessen; die Entwürfe in Lexware kannst du löschen." if forgotten else ""
            await self._notify("Testmodus aus", f"Ab jetzt entstehen echte Rechnungen.{extra}")

    async def async_import_wix_events(self, since: datetime, until: datetime | None) -> list[dict]:
        """Holt Ticketbestellungen aus Wix und gibt sie an die Verarbeitung. Bekannte werden nicht doppelt verarbeitet."""
        assert self.processor is not None and self.wix is not None
        raw_orders = await self.wix.list_event_orders(since, until)
        events: dict[str, dict | None] = {}
        report = []
        for raw in raw_orders:
            number = str(raw.get("orderNumber"))
            event_id = str(raw.get("eventId") or "")
            if event_id and event_id not in events:
                events[event_id] = await self.wix.get_event(event_id)
            payload, why = convert_event_order(raw, events.get(event_id))
            if payload is None:
                report.append({"order": number, "result": f"übersprungen: {why}"})
                continue
            try:
                order = parse_order(payload)
            except OrderError as err:
                _LOGGER.warning("Event-Bestellung %s nicht übernommen: %s", number, err)
                report.append({"order": number, "result": f"abgewiesen: {err}"})
                continue
            entry, new = await self.processor.receive(order, payload)
            if new and entry.state == RECEIVED:
                self._schedule(entry.key)
            report.append({"order": number, "result": "angenommen" if new else "schon bekannt", "review": order.review})
        return report

    async def async_import_wix_shop(self, since: datetime, until: datetime | None) -> list[dict]:
        """Holt Shop-Bestellungen aus Wix eCommerce und gibt sie an die Verarbeitung. Bekannte werden nicht doppelt verarbeitet."""
        assert self.processor is not None and self.wix is not None
        raw_orders = [o for o in await self.wix.search_orders(since, until) if _is_shop_order(o)]
        try:
            payments = await self.wix.list_payments([str(o["id"]) for o in raw_orders if o.get("id")])
        except WixAuthError:
            raise
        except WixError as err:
            _LOGGER.warning("Zahlungen nicht lesbar: %s", err)
            payments = {}
        report = []
        for raw in raw_orders:
            number = str(raw.get("number"))
            payload, why = convert_shop_order(raw, payments.get(str(raw.get("id"))))
            if payload is None:
                report.append({"order": number, "result": f"übersprungen: {why}"})
                continue
            try:
                order = parse_order(payload)
            except OrderError as err:
                _LOGGER.warning("Shop-Bestellung %s nicht übernommen: %s", number, err)
                report.append({"order": number, "result": f"abgewiesen: {err}"})
                continue
            entry, new = await self.processor.receive(order, payload)
            if new and entry.state == RECEIVED:
                self._schedule(entry.key)
            report.append({"order": number, "result": "angenommen" if new else "schon bekannt", "review": order.review})
        return report

    # --- Abruf aus Wix: auf Knopfdruck oder automatisch -------------------------------------------------------

    @property
    def poll_minutes(self) -> int:
        return max(5, int(self._config.get(CONF_POLL_MINUTES, DEFAULT_POLL_MINUTES)))

    def fetch_window(self, source: str) -> tuple[datetime, datetime | None]:
        """Zeitraum für den Abruf einer Quelle (events oder shop).

        Im Testmodus gilt der Testzeitraum. Im Livebetrieb geht es ab dem letzten erfolgreichen Abruf einige Tage
        zurück (Bestellungen, die sich verspäten), mindestens ab dem Startdatum. Bekannte Bestellungen werden
        nie doppelt verarbeitet.
        """
        assert self.processor is not None
        zone = dt_util.get_default_time_zone()
        today = dt_util.now().date()
        until: date | None = None
        if self.test_mode:
            since_day = self.processor.test_from or self.processor.start_date or today - timedelta(days=30)
            until = self.processor.test_to
        else:
            last = self.last_fetch.get(source)
            since_day = date.fromisoformat(last) - timedelta(days=FETCH_OVERLAP_DAYS) if last else today - timedelta(days=7)
            if self.processor.start_date and since_day < self.processor.start_date:
                since_day = self.processor.start_date
        since = datetime.combine(since_day, time.min, tzinfo=zone)
        until_dt = datetime.combine(until + timedelta(days=1), time.min, tzinfo=zone) if until else None
        return since, until_dt

    async def async_fetch(self, source: str = "all") -> list[dict]:
        """Holt Bestellungen aus Wix (source: events, shop oder all) und verarbeitet sie. Läuft nie doppelt gleichzeitig."""
        if self.wix is None:
            raise HomeAssistantError("Es ist kein Wix-Schlüssel eingetragen (Einstellungen der Integration)")
        report: list[dict] = []
        async with self._fetch_lock:
            for name, importer in (("events", self.async_import_wix_events), ("shop", self.async_import_wix_shop)):
                if source not in ("all", name):
                    continue
                since, until = self.fetch_window(name)
                try:
                    report += await importer(since, until)
                except WixError as err:
                    raise HomeAssistantError(str(err)) from err
                self.last_fetch[name] = dt_util.now().date().isoformat()
            self.last_fetch_at = datetime.now(timezone.utc)
            await self._persist()
        return report

    async def async_set_mail_auto(self, on: bool) -> None:
        """Rechnungsmails automatisch verschicken (an) oder erst bestätigen (aus). Mails, die schon warten, bleiben liegen."""
        if self.configured_mail_mode == MAIL_OFF:
            raise HomeAssistantError("Der Mailversand ist in den Einstellungen ausgeschaltet (Rechnungsmail: keine Mail)")
        self.mail_auto, self._mail_auto_base = on, self.configured_mail_mode
        if self.mailer is not None:
            self.mailer.mode = self.mail_mode
        await self._persist()

    async def async_set_auto_fetch(self, on: bool) -> None:
        if on and self.wix is None:
            raise HomeAssistantError("Für den automatischen Abruf fehlt der Wix-Schlüssel (Einstellungen der Integration)")
        self.auto_fetch = on
        await self._persist()
        if on:
            self._start_polling()
            self.entry.async_create_background_task(self.hass, self._poll(None), f"{DOMAIN}_first_poll")
        else:
            self._stop_polling()

    def _start_polling(self) -> None:
        self._stop_polling()
        self._unsub_poll = async_track_time_interval(self.hass, self._poll, timedelta(minutes=self.poll_minutes))

    def _stop_polling(self) -> None:
        if self._unsub_poll is not None:
            self._unsub_poll()
            self._unsub_poll = None

    async def _poll(self, _now: datetime | None) -> None:
        if not self.auto_fetch or self.wix is None:
            return
        try:
            await self.async_fetch("all")
            await self.async_sync_payments()
            self._poll_error = ""
        except Exception as err:  # noqa: BLE001 - ein fehlgeschlagener Abruf darf den nächsten nicht verhindern
            _LOGGER.warning("Automatischer Abruf aus Wix fehlgeschlagen: %s", err)
            if str(err) != self._poll_error:  # dieselbe Störung nicht bei jedem Abruf melden
                self._poll_error = str(err)
                await self._notify("Abruf aus Wix fehlgeschlagen", f"{err} Der nächste Abruf folgt automatisch.")

    def entry_by_key(self, key: str) -> Entry | None:
        return self.ledger.entries.get(key)


def _is_shop_order(raw: dict) -> bool:
    """Bestellungen aus Wix Stores. Ticket- und Buchungsbestellungen laufen über andere Wege."""
    apps = {(line.get("catalogReference") or {}).get("appId") for line in raw.get("lineItems") or [] if isinstance(line, dict)}
    return APP_STORES in apps
