"""Verbindet Webhook, Ablaufprotokoll und Lexware-Verarbeitung mit Home Assistant."""
from __future__ import annotations

import asyncio
import hmac
import logging
import re
import smtplib
import ssl
from email.message import EmailMessage
import dataclasses
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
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
    CONF_PDF_KEEP_DAYS, CONF_POLL_MINUTES, CONF_WEBHOOK_ID, DEFAULT_PAYMENT_DAYS, DEFAULT_PDF_KEEP_DAYS, DEFAULT_POLL_MINUTES, DOMAIN, FETCH_OVERLAP_DAYS, PDF_DIR, QUOTE_PDF_DIR, ATTACH_DIR, CONF_ATTACH_EVENTS, CONF_ATTACH_QUOTES, CONF_ATTACH_SHOP, SECRET_HEADER, SIGNAL_UPDATE, STORAGE_KEY, STORAGE_VERSION,
    CONF_CLOSING_TEXT, CONF_PAID_SYNC, LEXWARE_PAYMENT_EVENT,
    CONF_MAIL_BCC, CONF_MAIL_BODY, CONF_COMPANY_NAME, CONF_COMPANY_OWNER, CONF_COMPANY_ADDRESS, CONF_COMPANY_PHONE, CONF_COMPANY_EMAIL, CONF_COMPANY_WEB, CONF_COMPANY_TAX_ID, CONF_COMPANY_BANK, CONF_COMPANY_SIGNATURE, CONF_MAIL_FROM, CONF_MAIL_MODE, CONF_MAIL_SUBJECT, CONF_SMTP_HOST,
    CONF_SMTP_PASSWORD, CONF_SMTP_PORT, CONF_SMTP_SECURITY, CONF_SMTP_USER, SMTP_SSL, SMTP_STARTTLS,
    TAX_NOTES,
    CONF_QUOTE_MODE, CONF_QUOTE_MAIL_MODE, CONF_QUOTE_START, CONF_QUOTE_FORM, CONF_QUOTE_FIELDS, CONF_QUOTE_MAP, CONF_QUOTE_NIGHTS,
    CONF_QUOTE_UE_DAY, CONF_QUOTE_MINUTES_UE, CONF_QUOTE_KM_A, CONF_QUOTE_KM_B, CONF_QUOTE_KM_C, CONF_QUOTE_KM_MAX, CONF_QUOTE_VALID_DAYS,
    CONF_QUOTE_TRAVEL, CONF_QUOTE_ORIGIN, CONF_QUOTE_SUBJECT, CONF_QUOTE_BODY, CONF_QUOTE_DOODLE, QUOTE_ARTICLE_KEYS,
    CALENDAR_COLLECTION, CONF_CAL_ENTITIES, CONF_CAL_MINUTES, DEFAULT_CAL_MINUTES,
    BOOKING_COLLECTION, BOOKING_INVOICE_MODES, CONF_BOOKING_CALENDAR, CONF_BOOKING_INVOICE, CONF_BOOKING_MINUTES, CONF_BOOKING_URL,
    DEFAULT_BOOKING_INVOICE, DEFAULT_BOOKING_MINUTES,
)
from .core.ledger import RECEIVED, SKIPPED, WORKING, Entry, Ledger
from .core.lexware import InvoiceSettings
from .core.contacts import primary_email
from .core.mail import COMPANY_FIELDS, DEFAULT_BODY, DEFAULT_SUBJECT, MAIL_APPROVE, MAIL_AUTO, MAIL_OFF, Details, MailSettings, Mailer, who
from .core.paid import PAID_APPROVE, PAID_OFF, PaymentSync
from .core.models import OrderError, parse_order
from .core.wix_events import convert as convert_event_order
from .core.wix_shop import convert as convert_shop_order
from .core import booking_invoice
from .core.processor import MODE_APPROVE, MODE_AUTO, Processor
from .core.inhouse import InhouseSettings, InquiryError, field_map_from, km_from_response, norm as norm_topic, nights_from, service_minutes
from .core.mapping import rows_from, ue_by_topic, usable_services
from .core import booking, calendar_sync
from .core.attachments import AttachmentError, is_plain_name, names_of
from .core.quotes import (
    DEFAULT_BODY as QUOTE_DEFAULT_BODY, DEFAULT_SUBJECT as QUOTE_DEFAULT_SUBJECT, MODE_OFF as QUOTE_OFF, PENDING as QUOTE_PENDING,
    RECEIVED as QUOTE_RECEIVED, STATE_LABELS as STATE_LABELS_QUOTE, QuoteBook, QuoteConfig, QuoteProcessor, overview_rows)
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
        self.quote_book = QuoteBook()
        self.quotes: QuoteProcessor | None = None
        self.wix: WixClient | None = None
        self.payments: PaymentSync | None = None
        self.mailer: Mailer | None = None
        self._lexware: LexwareClient | None = None
        self.mail_choice = ""                      # in der Auswahl gewählte Rechnung (Bestellschlüssel)
        self.payment_choice = ""                   # in der Auswahl gewählte Zahlung (Bestellschlüssel)
        self.quote_choice = ""                     # in der Auswahl gewählte Anfrage (Schlüssel)
        self.mail_auto: bool | None = None         # Schalter: Rechnungsmails automatisch verschicken (None: gilt die Einstellung)
        self._mail_auto_base = ""                  # Einstellung, bei der der Schalter gesetzt wurde
        self.auto_fetch = False                    # Schalter: Bestellungen automatisch abholen (sonst nur auf Knopfdruck)
        self.last_fetch: dict[str, str] = {}       # je Quelle (events, shop): Tag des letzten erfolgreichen Abrufs
        self.last_fetch_at: datetime | None = None  # Zeitpunkt des letzten erfolgreichen Abrufs
        self._fetch_lock = asyncio.Lock()
        self._unsub_poll: CALLBACK_TYPE | None = None
        self._unsub_cleanup: CALLBACK_TYPE | None = None
        self._poll_error = ""
        self.calendar_test_mode = True              # Kalenderabgleich im Testmodus: nur Vorschau, geschrieben wird auf Knopfdruck
        self.calendar_plan: calendar_sync.Plan | None = None   # Ergebnis der letzten Prüfung
        self.calendar_checked_at: datetime | None = None
        self.calendar_result = ""                   # Satz zum letzten Lauf, für Sensor und Meldung
        self.calendar_error = ""
        self._calendar_lock = asyncio.Lock()
        self._unsub_calendar: CALLBACK_TYPE | None = None
        self.booking_created: dict[str, list[str]] = {}   # Zugangscode -> Anfangstage der schon angelegten Kalendertermine
        self.booking_missing: dict[str, int] = {}         # Zugangscode -> Läufe in Folge, in denen der Termin fehlte
        self._booking_lock = asyncio.Lock()
        self._booking_errors: set[str] = set()            # gemeldete Fehler, jede Störung nur einmal
        self._unsub_booking: CALLBACK_TYPE | None = None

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

    @property
    def quote_test_mode(self) -> bool:
        """Testmodus der Angebote (eigener Schalter): nur Entwürfe, keine Mail. Ohne gespeicherten Wert an."""
        return self.quotes.test_mode if self.quotes else True

    @property
    def quote_mode(self) -> str:
        return str(self._config.get(CONF_QUOTE_MODE, QUOTE_OFF))

    def _quote_config(self) -> QuoteConfig:
        c = self._config
        user = str(c.get(CONF_SMTP_USER) or "")
        return QuoteConfig(
            mode=self.quote_mode, mail_mode=str(c.get(CONF_QUOTE_MAIL_MODE, QUOTE_OFF)),
            article_ids={role: str(c[key]) for role, key in QUOTE_ARTICLE_KEYS.items() if c.get(key)},
            topic_articles={norm_topic(row.topic): row.article for row in rows_from(c.get(CONF_QUOTE_MAP)) if row.article},
            field_map=field_map_from(str(c.get(CONF_QUOTE_FIELDS) or "")),
            start_date=date.fromisoformat(c[CONF_QUOTE_START]) if c.get(CONF_QUOTE_START) else None,
            test_from=date.fromisoformat(c[CONF_TEST_FROM]) if c.get(CONF_TEST_FROM) else None,
            test_to=date.fromisoformat(c[CONF_TEST_TO]) if c.get(CONF_TEST_TO) else None,
            subject=str(c.get(CONF_QUOTE_SUBJECT) or QUOTE_DEFAULT_SUBJECT), body=str(c.get(CONF_QUOTE_BODY) or QUOTE_DEFAULT_BODY),
            doodle=str(c.get(CONF_QUOTE_DOODLE) or ""), booking_url=str(c.get(CONF_BOOKING_URL) or ""), sender=str(c.get(CONF_MAIL_FROM) or user), bcc=str(c.get(CONF_MAIL_BCC) or ""),
            attachments=names_of(c.get(CONF_ATTACH_QUOTES)),
            company={name: str(c.get(key) or "") for name, key in COMPANY_FIELDS.items()})

    def _inhouse_settings(self, topic_ue: dict | None = None) -> InhouseSettings:
        c = self._config
        return InhouseSettings(
            ue_per_day=int(c.get(CONF_QUOTE_UE_DAY, 8)), overnight_single_km=int(c.get(CONF_QUOTE_KM_A, 0)),
            overnight_multi_km=int(c.get(CONF_QUOTE_KM_B, 0)), extra_day_km=int(c.get(CONF_QUOTE_KM_C, 0)),
            max_km=int(c.get(CONF_QUOTE_KM_MAX, 600)), validity_days=int(c.get(CONF_QUOTE_VALID_DAYS, 30)),
            topic_ue=topic_ue or {}, topic_nights=nights_from(str(c.get(CONF_QUOTE_NIGHTS) or "")),
            vatfree_when_zero=bool(c.get(CONF_VATFREE, False)), timezone=self.hass.config.time_zone)

    async def _refresh_topics(self) -> list[str]:
        """Rechnet die UE der Themen aus der Dauer der zugeordneten Buchungsservices in Wix. Gibt Hinweise zurück."""
        assert self.quotes is not None
        services: dict[str, dict] = {}
        if self.wix is not None:
            try:
                services = dict(usable_services(await self.wix.list_services()))
            except WixError as err:
                _LOGGER.warning("Buchungsservices nicht lesbar: %s", err)
        ue, notes = ue_by_topic(rows_from(self._config.get(CONF_QUOTE_MAP)), services,
                                int(self._config.get(CONF_QUOTE_MINUTES_UE, 60)))
        self.quotes.settings = dataclasses.replace(self.quotes.settings, topic_ue=ue)
        return notes

    async def _resume_quotes(self) -> None:
        """Nach einem Neustart: Angebote weiterbearbeiten, die mittendrin stehen geblieben sind."""
        assert self.quotes is not None
        await self._refresh_topics()
        for quote in [*self.quote_book.in_state(QUOTE_RECEIVED), *self.quote_book.in_state("working")]:
            self.entry.async_create_background_task(self.hass, self.quotes.process(quote.key), f"{DOMAIN}_quote_{quote.key}")

    async def _distance(self, inquiry) -> tuple[float | None, str]:
        """Entfernung zum Kunden in km über die gewählte Reisezeit-Integration (kürzeste Route)."""
        c = self._config
        entry_id, origin = str(c.get(CONF_QUOTE_TRAVEL) or ""), str(c.get(CONF_QUOTE_ORIGIN) or "").strip()
        if not entry_id or not origin:
            return None, "Reisezeit-Integration oder Startort sind nicht eingestellt"
        if not (inquiry.street and inquiry.city):
            return None, "Die Adresse der Anfrage ist unvollständig"
        travel = self.hass.config_entries.async_get_entry(entry_id)
        if travel is None:
            return None, "Die gewählte Reisezeit-Integration gibt es nicht mehr"
        try:
            response = await self.hass.services.async_call(
                travel.domain, "get_travel_times",
                {"config_entry_id": entry_id, "origin": origin, "destination": inquiry.address_line, "mode": "driving", "units": "metric"},
                blocking=True, return_response=True)
        except Exception as err:  # noqa: BLE001 - ohne Entfernung bleibt es beim Entwurf
            return None, f"Entfernung nicht berechenbar: {err}"
        km = km_from_response(response or {})
        return km, "" if km is not None else "Die Reisezeit-Integration lieferte keine Entfernung"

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
        self.calendar_test_mode = bool((stored or {}).get("calendar_test_mode", True))
        self.booking_created = {str(k): [str(d) for d in v] for k, v in ((stored or {}).get("booking_created") or {}).items()}
        self.booking_missing = {str(k): int(v) for k, v in ((stored or {}).get("booking_missing") or {}).items()}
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
                company={name: str(config.get(key) or "") for name, key in COMPANY_FIELDS.items()},
                attachments={"events": names_of(config.get(CONF_ATTACH_EVENTS)), "shop": names_of(config.get(CONF_ATTACH_SHOP))}),
            self.mail_mode, send=self._smtp_send, read_pdf=lambda entry: self._fresh_pdf(client, entry), persist=self._persist, notify=self._notify,
            lookup=lambda entry: self._lexware_details(client, entry), read_attachments=self._read_attachments)
        self.processor = Processor(
            self.ledger, client, settings, config.get(CONF_MODE, MODE_AUTO),
            persist=self._persist, save_pdf=self._save_pdf, notify=self._notify,
            after_invoice=self.mailer.after_invoice, booking_invoice=self._booking_invoice_payload,
            start_date=date.fromisoformat(config[CONF_START_DATE]) if config.get(CONF_START_DATE) else None,
            test_mode=bool((stored or {}).get("test_mode", True)),
            test_from=date.fromisoformat(config[CONF_TEST_FROM]) if config.get(CONF_TEST_FROM) else None,
            test_to=date.fromisoformat(config[CONF_TEST_TO]) if config.get(CONF_TEST_TO) else None)
        self.payments = PaymentSync(
            self.ledger, client, self.wix, self.paid_sync_mode, persist=self._persist, notify=self._notify)
        self.quote_book = QuoteBook((stored or {}).get("quotes"))
        self.quotes = QuoteProcessor(
            self.quote_book, client, self._quote_config(), self._inhouse_settings(), self._distance,
            persist=self._persist, save_pdf=self._save_quote_pdf, notify=self._notify, send=self._smtp_send,
            test_mode=bool((stored or {}).get("quote_test_mode", True)), read_attachments=self._read_attachments,
            code_hook=self._code_hook)
        await self.hass.async_add_executor_job(lambda: Path(self.hass.config.path(*ATTACH_DIR)).mkdir(parents=True, exist_ok=True))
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
        if self.quote_mode != QUOTE_OFF:
            self.entry.async_create_background_task(self.hass, self._resume_quotes(), f"{DOMAIN}_quotes_resume")
        if self.auto_fetch and self.wix is not None:
            self._start_polling()
        self._unsub_cleanup = async_track_time_interval(self.hass, self.async_cleanup_pdfs, timedelta(hours=24))
        self.entry.async_create_background_task(self.hass, self.async_cleanup_pdfs(), f"{DOMAIN}_pdf_cleanup")
        if self.calendar_configured:
            self._unsub_calendar = async_track_time_interval(
                self.hass, self._calendar_tick, timedelta(minutes=self.calendar_minutes))
            self.entry.async_create_background_task(self.hass, self._calendar_tick(None), f"{DOMAIN}_calendar_first")
        if self.booking_configured:
            self._unsub_booking = async_track_time_interval(
                self.hass, self._booking_tick, timedelta(minutes=self.booking_minutes))
            self.entry.async_create_background_task(self.hass, self._booking_tick(None), f"{DOMAIN}_booking_first")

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
        if self._unsub_calendar is not None:
            self._unsub_calendar()
            self._unsub_calendar = None
        if self._unsub_booking is not None:
            self._unsub_booking()
            self._unsub_booking = None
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
        if order.source == "inhouse":  # Rechnungen zu Terminbuchungen legt nur die Integration selbst an
            return web.json_response({"error": "Unbekannte Quelle: inhouse"}, status=422)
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
        if self.quotes is not None and not voucher_id:
            await self.quotes.sync()  # was aus den Angeboten in Lexware geworden ist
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
            "last_fetch": self.last_fetch, "calendar_test_mode": self.calendar_test_mode, "booking_created": self.booking_created,
            "booking_missing": self.booking_missing, "quotes": self.quote_book.dump(), "quote_test_mode": self.quote_test_mode,
            "start_date_applied": self.processor.start_date.isoformat() if self.processor and self.processor.start_date else None,
            "last_fetch_at": self.last_fetch_at.isoformat() if self.last_fetch_at else None})
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    async def _read_attachments(self, names: tuple[str, ...]) -> list[tuple[str, bytes]]:
        """Die festen Anhänge aus dem Ordner. Fehlt eine Datei, geht keine Mail raus (AttachmentError), damit nie eine
        Rechnung ohne die gewählten AGB verschickt wird."""
        folder = Path(self.hass.config.path(*ATTACH_DIR))

        def read() -> list[tuple[str, bytes]]:
            files, missing = [], []
            for name in names:
                path = folder / name
                if not is_plain_name(name) or not path.is_file():
                    missing.append(name)
                    continue
                try:
                    files.append((name, path.read_bytes()))
                except OSError as err:
                    raise AttachmentError(f"Anhang {name} nicht lesbar: {err}") from err
            if missing:
                raise AttachmentError(f"Anhang fehlt im Ordner {'/'.join(ATTACH_DIR)}: {', '.join(missing)}")
            return files

        return await self.hass.async_add_executor_job(read)

    async def _save_quote_pdf(self, name: str, data: bytes) -> str:
        return await self._save_pdf(name, data, QUOTE_PDF_DIR)

    async def _save_pdf(self, name: str, data: bytes, folder: tuple[str, ...] = PDF_DIR) -> str:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name)
        path = Path(self.hass.config.path(*folder, f"{safe}.pdf"))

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
        """Löscht gespeicherte PDF-Kopien von Rechnungen und Angeboten, die älter sind als eingestellt. Nur Kopien, deren Mail erledigt ist
        (verschickt, von Hand verschickt oder kein Mailversand); wartende und gescheiterte Mails behalten ihre Kopie.
        Die Rechnung selbst bleibt in Lexware, bei einem Versand wird die PDF dort frisch geholt."""
        days = self.pdf_keep_days
        if days == 0:
            return []
        mail_off = self.mail_mode == MAIL_OFF
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).timestamp()
        quote_mail_off = self.quotes is None or self.quotes.config.mail_mode == QUOTE_OFF
        records = [(e.pdf_path, e.mail_state, mail_off) for e in self.ledger.entries.values()]
        records += [(q.pdf_path, q.mail_state, quote_mail_off) for q in self.quote_book.items.values()]
        paths = sorted({path for path, state, off in records if path and (state == "sent" or (not state and off))})
        blocked = {path for path, state, _ in records if path and state in ("waiting", "failed")}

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

    async def async_import_quotes(self, since: datetime, until: datetime | None = None) -> list[dict]:
        """Holt Einsendungen des Anfrageformulars aus Wix und gibt sie an die Angebots-Verarbeitung."""
        assert self.quotes is not None and self.wix is not None
        form_id = str(self._config.get(CONF_QUOTE_FORM) or "")
        if not form_id or self.quote_mode == QUOTE_OFF:
            return []
        self.quotes.config = self._quote_config()
        self.quotes.settings = dataclasses.replace(self._inhouse_settings(), topic_ue=self.quotes.settings.topic_ue)
        await self._refresh_topics()
        report = []
        for raw in reversed(await self.wix.list_submissions(form_id, since)):  # älteste zuerst
            try:
                quote, new = await self.quotes.receive(raw)
            except InquiryError as err:
                report.append({"order": str(raw.get("id")), "result": f"abgewiesen: {err}"})
                continue
            if new and quote.state == QUOTE_RECEIVED:
                self.entry.async_create_background_task(
                    self.hass, self.quotes.process(quote.key), f"{DOMAIN}_quote_{quote.key}")
            report.append({"order": quote.key, "result": "angenommen" if new else "schon bekannt"})
        return report

    def quote_window(self) -> tuple[datetime, datetime | None]:
        """Zeitraum für den Abruf der Anfragen: im Testmodus der Testzeitraum, sonst ab dem letzten Abruf (mindestens ab Startdatum)."""
        zone = dt_util.get_default_time_zone()
        today = dt_util.now().date()
        config = self._quote_config()
        if self.quote_test_mode:
            since_day = config.test_from or config.start_date or today - timedelta(days=30)
        else:
            last = self.last_fetch.get("quotes")
            since_day = date.fromisoformat(last) - timedelta(days=FETCH_OVERLAP_DAYS) if last else today - timedelta(days=7)
            if config.start_date and since_day < config.start_date:
                since_day = config.start_date
        return datetime.combine(since_day, time.min, tzinfo=zone), None

    async def async_set_quote_test_mode(self, on: bool) -> None:
        assert self.quotes is not None
        forgotten = await self.quotes.set_test_mode(on)
        if not on:
            extra = f" {len(forgotten)} Testanfrage(n) wurden vergessen; die Entwürfe in Lexware kannst du löschen." if forgotten else ""
            await self._notify("Testmodus Angebote aus", f"Ab jetzt entstehen echte Angebote.{extra}")

    async def async_approve_quote(self, action: str, key: str) -> None:
        assert self.quotes is not None
        await self._refresh_topics()
        await getattr(self.quotes, action)(key)

    def quote_options(self) -> dict[str, str]:
        """Auswahl für die Anfragen, bei denen du etwas tun kannst: Beschriftung -> Schlüssel."""
        if self.quotes is None:
            return {}
        options: dict[str, str] = {}
        for q in self.quotes.actionable():
            try:
                when = dt_util.as_local(datetime.fromisoformat(q.received_at)).strftime("%d.%m.%Y %H:%M")
            except ValueError:
                when = q.received_at[:10]
            label = f"{q.who}, {STATE_LABELS_QUOTE.get(q.state, q.state)} ({when})"
            options[label if label not in options else f"{label} [{q.key}]"] = q.key  # gleiche Beschriftung nie verschlucken
        return options

    async def async_selected_quote(self, action: str) -> str:
        """Wendet approve, reject oder retry auf die in der Auswahl gewählte Anfrage an. Gibt deren Beschriftung zurück."""
        key = self.quote_choice
        label = next((name for name, k in self.quote_options().items() if k == key), "")
        if not key or not label:
            self.quote_choice = ""
            raise HomeAssistantError("Es ist keine Anfrage in der Auswahl gewählt")
        try:
            await self.async_approve_quote(action, key)
        except (KeyError, ValueError) as err:
            raise HomeAssistantError(str(err).strip("'\"")) from err
        self.quote_choice = ""
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)
        return label

    async def async_send_quote_mails(self) -> dict[str, list[str]]:
        assert self.quotes is not None
        return await self.quotes.send_pending()

    async def async_describe_wix_form(self, form_id: str = "") -> dict:
        """Zeigt, was Wix zu Formularen, Buchungsservices und den letzten zwei Einsendungen liefert (nur zum Prüfen, enthält Daten der Einsendungen)."""
        if self.wix is None:
            raise HomeAssistantError("Es ist kein Wix-Schlüssel eingetragen (Einstellungen der Integration)")
        try:
            forms = await self.wix.list_forms()
            services = await self.wix.list_services()
            target = form_id or str(self._config.get(CONF_QUOTE_FORM) or "")
            subs = await self.wix.list_submissions(target, limit=2) if target else []
        except WixError as err:
            raise HomeAssistantError(str(err)) from err

        def shape(value: Any, depth: int = 0) -> Any:
            if isinstance(value, dict):
                return {k: shape(v, depth + 1) for k, v in value.items()} if depth < 4 else "{…}"
            if isinstance(value, list):
                return [shape(v, depth + 1) for v in value[:3]]
            return type(value).__name__
        return {
            "forms": [{"id": f.get("id"), "name": f.get("name"), "fields": f.get("fields") or f.get("formFields")} for f in forms],
            "services": [{"name": svc.get("name"), "type": svc.get("type"),
                          "minutes": service_minutes(svc),
                          "raw_keys": shape(svc)} for svc in services[:20]],
            "submission_structure": [shape(sub) for sub in subs],
            "submission_values": [(sub.get("submissions") or {}) for sub in subs],
        }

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
        """Holt Bestellungen aus Wix (source: events, shop, quotes oder all) und verarbeitet sie. Läuft nie doppelt gleichzeitig."""
        if self.wix is None:
            raise HomeAssistantError("Es ist kein Wix-Schlüssel eingetragen (Einstellungen der Integration)")
        report: list[dict] = []
        async with self._fetch_lock:
            for name, importer in (("events", self.async_import_wix_events), ("shop", self.async_import_wix_shop),
                                   ("quotes", self.async_import_quotes)):
                if source not in ("all", name):
                    continue
                since, until = self.quote_window() if name == "quotes" else self.fetch_window(name)
                try:
                    report += await importer(since, until)
                except WixError as err:
                    raise HomeAssistantError(str(err)) from err
                self.last_fetch[name] = dt_util.now().date().isoformat()
            self.last_fetch_at = datetime.now(timezone.utc)
            await self._persist()
        if self.quotes is not None and source in ("all", "quotes"):
            await self.quotes.sync()  # was aus den Angeboten in Lexware geworden ist
            async_dispatcher_send(self.hass, SIGNAL_UPDATE)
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

    # --- Kalenderabgleich: Tage der Kurstage-Tabelle in Wix sperren oder freigeben -----------------------------------

    @property
    def calendar_entities(self) -> list[str]:
        raw = self._config.get(CONF_CAL_ENTITIES) or []
        return [raw] if isinstance(raw, str) else [str(e) for e in raw if e]

    @property
    def calendar_configured(self) -> bool:
        return bool(self.calendar_entities) and self.wix is not None

    @property
    def calendar_minutes(self) -> int:
        return max(5, int(self._config.get(CONF_CAL_MINUTES, DEFAULT_CAL_MINUTES)))

    async def async_set_calendar_test_mode(self, on: bool) -> None:
        self.calendar_test_mode = on
        await self._persist()
        await self._notify(
            "Testmodus Kalenderabgleich " + ("an" if on else "aus"),
            "Der Abgleich zeigt nur, was er sperren oder freigeben würde; geschrieben wird erst auf Knopfdruck." if on
            else "Der Abgleich sperrt und gibt Tage in Wix jetzt selbstständig frei.")

    async def _calendar_events(self, start: datetime, end: datetime) -> list[dict]:
        """Termine aller gewählten Kalender. Fehlt einer oder ist er nicht lesbar, wird abgebrochen: ein unvollständiger
        Stand würde sonst Tage freigeben, die in Wirklichkeit belegt sind."""
        try:
            response = await self.hass.services.async_call(
                "calendar", "get_events", {"entity_id": self.calendar_entities, "start_date_time": start, "end_date_time": end},
                blocking=True, return_response=True)
        except HomeAssistantError as err:
            raise HomeAssistantError(f"Kalender nicht lesbar: {err}") from err
        events: list[dict] = []
        for entity in self.calendar_entities:
            part = (response or {}).get(entity)
            if not isinstance(part, dict) or not isinstance(part.get("events"), list):
                raise HomeAssistantError(f"Kalender {entity} hat keine Termine geliefert")
            events.extend(e for e in part["events"] if isinstance(e, dict))
        return events

    async def async_calendar_sync(self, apply: bool | None = None) -> calendar_sync.Plan:
        """Prüft die Kalender gegen die Tabelle. `apply=None`: schreiben nur, wenn der Testmodus aus ist; True schreibt immer
        (Knopf *Vorschau übernehmen*), False schreibt nie."""
        if self.wix is None:
            raise HomeAssistantError("Für den Kalenderabgleich fehlt der Wix-Schlüssel (Einstellungen der Integration)")
        if not self.calendar_entities:
            raise HomeAssistantError("Für den Kalenderabgleich ist kein Kalender gewählt (Einstellungen, Kalenderabgleich)")
        write = (not self.calendar_test_mode) if apply is None else apply
        async with self._calendar_lock:
            zone = ZoneInfo(self.hass.config.time_zone)
            today = datetime.now(zone).date()
            rows = await self.wix.query_items(CALENDAR_COLLECTION)
            window = calendar_sync.range_for(rows, today, zone)
            events = await self._calendar_events(*window) if window else []
            blocked = calendar_sync.blocked_days(events, zone)
            plan = calendar_sync.make_plan(rows, blocked, today)
            records: dict[str, dict] = {}
            # Gebuchte Tage, deren Termin im Kalender gelöscht wurde. Das geht nur, wenn der Buchungskalender mitgelesen wird,
            # sonst würde jeder gebuchte Tag als gelöscht gelten.
            if window and self.booking_calendar and self.booking_calendar in self.calendar_entities:
                found = await self.wix.query_items(BOOKING_COLLECTION, {"status": booking.ENTERED})
                records = {str(r.get("_id")): r for r in found}
                plan.to_release, self.booking_missing, _ = booking.release_plan(
                    found, events, blocked, rows, today, dt_util.utcnow(), self.booking_missing, zone)
                await self._persist()
            self.calendar_plan, self.calendar_checked_at, self.calendar_error = plan, dt_util.utcnow(), ""
            self.calendar_result = ""
            if write and plan:
                locked = freed = skipped = 0
                written: dict[str, set[date]] = {}
                for change in plan.changes:
                    fields: dict[str, Any] = {"status": change.new}
                    if change.code:  # Buchung aufgelöst: Name, E-Mail und Angebot vom Tag nehmen
                        fields.update({"name": "", "email": "", "angebot": ""})
                    # Nur schreiben, wenn der Tag noch so aussieht wie bei der Prüfung (etwa eine Buchung, die gerade kam).
                    if await self.wix.set_item_fields(CALENDAR_COLLECTION, change.item_id, fields, only_if={"status": change.old}):
                        if change.code:
                            written.setdefault(change.record_id, set()).add(change.day)
                        else:
                            locked += change.new == calendar_sync.LOCKED
                            freed += change.new == calendar_sync.FREE
                    else:
                        skipped += 1
                cancelled: list[str] = []
                for record_id, days in written.items():
                    record = records.get(record_id) or {}
                    left = [d for d in booking.parse_days(record.get("termine")) if d not in days]
                    patch: dict[str, Any] = {"termine": booking.join_days(left)}
                    if not left:
                        patch["status"] = booking.CANCELLED
                    await self.wix.set_item_fields(BOOKING_COLLECTION, record_id, patch)
                    cancelled.append(str(record.get("praxis") or record.get("code") or record_id))
                self.calendar_result = (f"{locked} Tag(e) gesperrt, {freed} freigegeben"
                                        + (f", {sum(len(d) for d in written.values())} Buchungstag(e) aufgelöst ({', '.join(cancelled)})" if written else "")
                                        + (f", {skipped} übersprungen, weil sie sich inzwischen geändert hatten" if skipped else ""))
                if not skipped:
                    self.calendar_plan = calendar_sync.Plan(booked=plan.booked, considered=plan.considered, unknown=plan.unknown)
            elif plan:
                self.calendar_result = "Vorschau: " + calendar_sync.describe(plan).replace("\n", "; ")
            else:
                self.calendar_result = "Alles im Gleichschritt, nichts zu ändern."
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)
        if write and plan:
            await self._notify("Kalenderabgleich", self.calendar_result)
        return plan

    async def _calendar_tick(self, _now: datetime | None) -> None:
        try:
            await self.async_calendar_sync()
        except Exception as err:  # noqa: BLE001 - ein fehlgeschlagener Lauf darf den nächsten nicht verhindern
            _LOGGER.warning("Kalenderabgleich fehlgeschlagen: %s", err)
            if str(err) != self.calendar_error:  # dieselbe Störung nicht bei jedem Lauf melden
                self.calendar_error = str(err)
                async_dispatcher_send(self.hass, SIGNAL_UPDATE)
                await self._notify("Kalenderabgleich fehlgeschlagen", f"{err} Der nächste Lauf folgt automatisch.")

    # --- Terminbuchung: Zugangscode, Kalendereintrag, Freigabe ---------------------------------------------------

    @property
    def booking_calendar(self) -> str:
        return str(self._config.get(CONF_BOOKING_CALENDAR) or "")

    @property
    def booking_configured(self) -> bool:
        return bool(self.booking_calendar) and self.wix is not None

    @property
    def booking_minutes(self) -> int:
        return max(1, int(self._config.get(CONF_BOOKING_MINUTES, DEFAULT_BOOKING_MINUTES)))

    async def _code_hook(self, action: str, quote: Any) -> None:
        """Pflegt den Eintrag eines Angebots in der Sammlung der Zugangscodes (anlegen, Preis ändern, entwerten)."""
        if self.wix is None:
            raise HomeAssistantError("Für den Zugangscode fehlt der Wix-Schlüssel (Einstellungen der Integration)")
        found = await self.wix.query_items(BOOKING_COLLECTION, {"code": quote.code})
        item = found[0] if found else None
        if action == "publish":
            record = await self._code_record(quote)
            if item:  # schon vorhanden (ein früherer Versuch kam durch): Zustand und Buchung bleiben, wie sie sind
                for key in ("status", "erstelltAm"):
                    record.pop(key, None)
                await self.wix.set_item_fields(BOOKING_COLLECTION, str(item["_id"]), record)
            else:
                await self.wix.insert_item(BOOKING_COLLECTION, record)
        elif item is None:
            return
        elif action == "update":
            await self.wix.set_item_fields(BOOKING_COLLECTION, str(item["_id"]), {"endpreis": round(float(quote.total), 2)})
        elif action == "reject" and str(item.get("status") or "") == booking.ACTIVE:
            await self.wix.set_item_fields(
                BOOKING_COLLECTION, str(item["_id"]), {"status": booking.REJECTED}, only_if={"status": booking.ACTIVE})

    async def _code_record(self, quote: Any) -> dict[str, Any]:
        inquiry = quote.inquiry or {}
        number = ""
        if quote.contact_id and self._lexware is not None:
            try:
                contact = await self._lexware.get_contact(quote.contact_id)
                number = str(((contact.get("roles") or {}).get("customer") or {}).get("number") or "")
            except Exception as err:  # noqa: BLE001 - ohne Kundennummer geht es trotzdem
                _LOGGER.warning("Kundennummer zu %s nicht abrufbar: %s", quote.key, err)
        city = str(inquiry.get("city") or "")
        address = ", ".join(p for p in (str(inquiry.get("street") or ""), f"{inquiry.get('zip') or ''} {city}".strip()) if p)
        practice = str(inquiry.get("practice") or " ".join(
            p for p in (inquiry.get("first_name"), inquiry.get("last_name")) if p) or "")
        return booking.code_record(
            code=quote.code, number=quote.number or quote.key, lexware_id=quote.quotation_id, customer_number=number,
            practice=practice, address=address, city=city, topics=", ".join(inquiry.get("topics") or ()), days=int(quote.days or 0),
            total=quote.total, extra_km=quote.extra_km, extra_stay=quote.extra_stay, now=dt_util.utcnow())

    async def async_booking_sync(self) -> list[str]:
        """Trägt neue Buchungen der Wix-Seite als ganztägige Termine in den Kalender ein und meldet sie aufs Handy.
        Gibt die Zugangscodes der eingetragenen Buchungen zurück."""
        if self.wix is None:
            raise HomeAssistantError("Für die Terminbuchung fehlt der Wix-Schlüssel (Einstellungen der Integration)")
        if not self.booking_calendar:
            raise HomeAssistantError("Für die Terminbuchung ist kein Kalender gewählt (Einstellungen, Terminbuchung)")
        done: list[str] = []
        async with self._booking_lock:
            for record in await self.wix.query_items(BOOKING_COLLECTION, {"status": booking.BOOKED_CODE}):
                code = str(record.get("code") or "")
                try:
                    specs = booking.event_specs(record)
                    if not specs:
                        raise HomeAssistantError(f"Die Buchung {code} enthält keine Tage")
                    made = self.booking_created.setdefault(code, [])
                    for spec in specs:
                        if spec.start.isoformat() in made:
                            continue  # dieser Termin ist schon angelegt, ein früherer Versuch brach danach ab
                        data: dict[str, Any] = {
                            "entity_id": self.booking_calendar, "summary": spec.summary, "description": spec.description,
                            "start_date": spec.start.isoformat(), "end_date": spec.end.isoformat()}
                        if spec.location:
                            data["location"] = spec.location
                        await self.hass.services.async_call("calendar", "create_event", data, blocking=True)
                        made.append(spec.start.isoformat())
                        await self._persist()
                    try:
                        await self._register_booking_invoice(record)
                    except Exception as err:  # noqa: BLE001 - die Buchung selbst bleibt gültig, die Rechnung legst du dann von Hand an
                        _LOGGER.warning("Rechnung zur Buchung %s nicht angelegt: %s", code, err)
                        key = f"rechnung:{code}:{err}"
                        if key not in self._booking_errors:
                            self._booking_errors.add(key)
                            await self._notify(
                                "Rechnung zur Buchung nicht angelegt",
                                f"{record.get('praxis') or code}: {err}. Der Termin steht im Kalender; die Rechnung legst du in Lexware von Hand an.")
                    await self.wix.set_item_fields(
                        BOOKING_COLLECTION, str(record["_id"]),
                        {"status": booking.ENTERED, "eingetragenAm": booking.stamp(dt_util.utcnow())},
                        only_if={"status": booking.BOOKED_CODE})
                except Exception as err:  # noqa: BLE001 - die Buchung bleibt stehen, der nächste Lauf versucht es noch einmal
                    _LOGGER.warning("Buchung %s nicht in den Kalender eingetragen: %s", code, err)
                    key = f"{code}:{err}"
                    if key not in self._booking_errors:
                        self._booking_errors.add(key)
                        await self._notify(
                            "Buchung nicht im Kalender", f"{record.get('praxis') or code}: {err}. Die Tage sind belegt, "
                            "der Eintrag wird beim nächsten Abruf noch einmal versucht.")
                    continue
                done.append(code)
                days = booking.parse_days(record.get("termine"))
                span = (f"{days[0]:%d.%m.%Y}" if len(days) == 1 else f"{days[0]:%d.%m.} bis {days[-1]:%d.%m.%Y}") if days else ""
                await self._notify(
                    "Neue Terminbuchung", f"{record.get('praxis') or record.get('name') or code}, {record.get('thema') or ''}: "
                    f"{span}. Der Termin steht im Kalender.")
        if done:
            async_dispatcher_send(self.hass, SIGNAL_UPDATE)
        return done

    @property
    def booking_invoice_mode(self) -> str:
        mode = str(self._config.get(CONF_BOOKING_INVOICE) or DEFAULT_BOOKING_INVOICE)
        return mode if mode in BOOKING_INVOICE_MODES else DEFAULT_BOOKING_INVOICE

    def _quote_for_code(self, code: str) -> Any:
        return next((q for q in self.quote_book.items.values() if code and q.code == code and q.quotation_id), None)

    async def _register_booking_invoice(self, record: dict[str, Any]) -> None:
        """Legt zur Buchung die Rechnung an (Entwurf oder fertig, je nach Einstellung). Die Rechnung läuft über denselben
        Weg wie die übrigen: Testmodus, Freigabe, Mail und Übersicht gelten auch hier. Zu einem Code ohne Angebot (von Hand
        angelegt) gibt es keine Rechnung. Ein zweiter Aufruf legt nichts doppelt an."""
        if self.booking_invoice_mode == "off" or self.processor is None:
            return
        code = str(record.get("code") or "")
        quote = self._quote_for_code(code)
        if quote is None:
            _LOGGER.info("Zur Buchung %s gibt es kein Angebot, deshalb keine Rechnung", code)
            return
        offer = quote.number or quote.key
        if f"{booking_invoice.SOURCE}:{offer}" in self.ledger.entries:
            return
        inquiry = quote.inquiry or {}
        data = booking_invoice.order_data(
            offer=offer, created=dt_util.now().isoformat(timespec="seconds"),
            name=" ".join(p for p in (inquiry.get("first_name"), inquiry.get("last_name")) if p),
            company=str(inquiry.get("practice") or ""), email=str(inquiry.get("email") or ""), street=str(inquiry.get("street") or ""),
            zip_code=str(inquiry.get("zip") or ""), city=str(inquiry.get("city") or ""),
            item=", ".join(inquiry.get("topics") or ()), total=quote.total, days=booking.parse_days(record.get("termine")),
            code=code, quotation_id=quote.quotation_id, extra_km=quote.extra_km > 0, extra_stay=quote.extra_stay > 0)
        order = parse_order(data)
        entry, new = await self.processor.receive(order, data)
        if not new:
            return
        if self.booking_invoice_mode == "draft":
            entry.draft_only = True  # in Lexware prüfst und stellst du sie selbst fertig
            await self._persist()
        if entry.state == RECEIVED:
            self._schedule(entry.key)

    async def _booking_invoice_payload(self, entry: Entry) -> tuple[dict, str]:
        """Auftrag für die Rechnung zu einer Buchung und die ID des Angebots, aus dem sie entsteht."""
        info = entry.order.get("booking") or {}
        quotation_id = str(info.get("quotation_id") or "")
        if not quotation_id:
            raise HomeAssistantError("Zur Buchung gehört kein Angebot in Lexware")
        quotation = await self._lexware.get_quotation(quotation_id)
        config = self._quote_config()
        assert self.processor is not None
        payload = booking_invoice.build_booking_invoice(
            quotation, booking.parse_days(",".join(info.get("days") or [])), topic_ids=set(config.topic_articles.values()),
            km_id=str(config.article_ids.get("km") or ""), stay_id=str(config.article_ids.get("overnight") or ""),
            extra_km=bool(info.get("extra_km")), extra_stay=bool(info.get("extra_stay")), settings=self.processor.settings,
            tax_note=self.processor.settings.tax_notes.get("booking", ""), offer=str(info.get("offer") or ""),
            today=dt_util.now().date())
        return payload, quotation_id

    async def _booking_tick(self, _now: datetime | None) -> None:
        try:
            await self.async_booking_sync()
        except Exception as err:  # noqa: BLE001 - ein fehlgeschlagener Lauf darf den nächsten nicht verhindern
            _LOGGER.warning("Abruf der Buchungen fehlgeschlagen: %s", err)
            key = f"abruf:{err}"
            if key not in self._booking_errors:
                self._booking_errors.add(key)
                await self._notify("Abruf der Buchungen fehlgeschlagen", f"{err} Der nächste Abruf folgt automatisch.")

    def entry_by_key(self, key: str) -> Entry | None:
        return self.ledger.entries.get(key)


def _is_shop_order(raw: dict) -> bool:
    """Bestellungen aus Wix Stores. Ticket- und Buchungsbestellungen laufen über andere Wege."""
    apps = {(line.get("catalogReference") or {}).get("appId") for line in raw.get("lineItems") or [] if isinstance(line, dict)}
    return APP_STORES in apps
