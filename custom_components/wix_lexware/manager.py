"""Verbindet Webhook, Ablaufprotokoll und Lexware-Verarbeitung mit Home Assistant."""
from __future__ import annotations

import hmac
import logging
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from aiohttp import web

from homeassistant.components import persistent_notification, webhook
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

from .const import (
    CONF_API_KEY, CONF_WIX_API_KEY, CONF_WIX_SITE_ID, CONF_MODE, CONF_NOTIFY, CONF_PAYMENT_DAYS, CONF_SECRET, CONF_START_DATE, CONF_TEST_FROM, CONF_TEST_TO, CONF_VATFREE, CONF_SYNC_PRICES,
    CONF_WEBHOOK_ID, DEFAULT_PAYMENT_DAYS, DOMAIN, PDF_DIR, SECRET_HEADER, SIGNAL_UPDATE, STORAGE_KEY, STORAGE_VERSION,
    TAX_NOTES,
)
from .core.ledger import RECEIVED, WORKING, Entry, Ledger
from .core.lexware import InvoiceSettings
from .core.models import OrderError, parse_order
from .core.wix_events import convert as convert_event_order
from .core.wix_shop import convert as convert_shop_order
from .core.processor import MODE_APPROVE, MODE_AUTO, Processor
from .lexware_client import LexwareClient
from .wix_client import APP_STORES, WixAuthError, WixClient, WixError

_LOGGER = logging.getLogger(__name__)


class WixLexwareManager:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.ledger = Ledger()
        self.processor: Processor | None = None
        self.wix: WixClient | None = None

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

    async def async_setup(self) -> None:
        config = self._config
        stored = await self._store.async_load()
        self.ledger = Ledger(stored)
        client = LexwareClient(async_get_clientsession(self.hass), config[CONF_API_KEY])
        if config.get(CONF_WIX_API_KEY):
            self.wix = WixClient(
                async_get_clientsession(self.hass), config[CONF_WIX_API_KEY], config.get(CONF_WIX_SITE_ID, ""))
        settings = InvoiceSettings(
            payment_term_days=int(config.get(CONF_PAYMENT_DAYS, DEFAULT_PAYMENT_DAYS)),
            vatfree_when_zero=bool(config.get(CONF_VATFREE, False)),
            sync_prices=bool(config.get(CONF_SYNC_PRICES, False)),
            timezone=self.hass.config.time_zone,
            tax_notes={source: config.get(key, default) for source, (key, default) in TAX_NOTES.items()})
        self.processor = Processor(
            self.ledger, client, settings, config.get(CONF_MODE, MODE_AUTO),
            persist=self._persist, save_pdf=self._save_pdf, notify=self._notify,
            start_date=date.fromisoformat(config[CONF_START_DATE]) if config.get(CONF_START_DATE) else None,
            test_mode=bool((stored or {}).get("test_mode", True)),
            test_from=date.fromisoformat(config[CONF_TEST_FROM]) if config.get(CONF_TEST_FROM) else None,
            test_to=date.fromisoformat(config[CONF_TEST_TO]) if config.get(CONF_TEST_TO) else None)
        webhook.async_register(
            self.hass, DOMAIN, "Wix → Lexware", self.webhook_id, self._handle_webhook, allowed_methods=["POST"])
        # Nach einem Neustart weitermachen, was mittendrin stehen geblieben ist (auch bereits freigegebene Bestellungen).
        for entry in [*self.ledger.in_state(RECEIVED), *self.ledger.in_state(WORKING)]:
            self._schedule(entry.key)

    def async_unload(self) -> None:
        webhook.async_unregister(self.hass, self.webhook_id)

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

    def _schedule(self, key: str) -> None:
        assert self.processor is not None
        self.entry.async_create_background_task(
            self.hass, self.processor.process(key), f"{DOMAIN}_process_{key}")

    async def _persist(self) -> None:
        await self._store.async_save({**self.ledger.dump(), "test_mode": self.test_mode})
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    async def _save_pdf(self, name: str, data: bytes) -> str:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name)
        path = Path(self.hass.config.path(*PDF_DIR, f"{safe}.pdf"))

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        await self.hass.async_add_executor_job(write)
        return str(path)

    async def _notify(self, title: str, message: str) -> None:
        persistent_notification.async_create(
            self.hass, message, title=title, notification_id=f"{DOMAIN}_{abs(hash((title, message)))}")
        service = self._config.get(CONF_NOTIFY)
        if service:
            try:
                await self.hass.services.async_call(
                    "notify", service, {"title": title, "message": message}, blocking=True)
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

    def entry_by_key(self, key: str) -> Entry | None:
        return self.ledger.entries.get(key)


def _is_shop_order(raw: dict) -> bool:
    """Bestellungen aus Wix Stores. Ticket- und Buchungsbestellungen laufen über andere Wege."""
    apps = {(line.get("catalogReference") or {}).get("appId") for line in raw.get("lineItems") or [] if isinstance(line, dict)}
    return APP_STORES in apps
