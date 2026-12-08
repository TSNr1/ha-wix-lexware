"""Wix → Lexware: neue Buchungen und Bestellungen aus Wix werden zu Rechnungen in Lexware Office."""
from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from datetime import datetime, time, timedelta

from pathlib import Path

from homeassistant.components import frontend
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.util import dt as dt_util
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .lexware_client import LexwareError
from .manager import WixLexwareManager
from .wix_client import WixError

PLATFORMS = ["button", "select", "sensor", "switch"]
SERVICE_APPROVE = "approve_order"
SERVICE_REJECT = "reject_order"
SERVICE_RETRY = "retry_order"
SERVICE_CONFIRM_PAYMENT = "confirm_payment"
SERVICE_SYNC_PAYMENTS = "sync_payments"
SERVICE_SEND_MAIL = "send_invoice_mail"
SERVICE_MARK_MAIL = "mark_mail_sent"
SERVICE_SHOW_INVOICE = "show_lexware_invoice"
SERVICE_APPROVE_QUOTE = "approve_quote"
SERVICE_REJECT_QUOTE = "reject_quote"
SERVICE_RETRY_QUOTE = "retry_quote"
SERVICE_SEND_QUOTE_MAILS = "send_quote_mails"
SERVICE_SHOW_WIX_FORM = "show_wix_form"
SERVICE_SCHEMA = vol.Schema({vol.Required("order"): cv.string})
SERVICE_FETCH_WIX = "fetch_wix_orders"
SERVICE_IMPORT_WIX = "import_wix_orders"
FETCH_WIX_SCHEMA = vol.Schema({
    vol.Required("since"): cv.date,
    vol.Optional("until"): cv.date,
    vol.Optional("source", default="shop"): vol.In(["shop", "events"]),
    vol.Optional("summary", default=False): cv.boolean,
    vol.Optional("limit", default=5): vol.All(vol.Coerce(int), vol.Range(min=1, max=200)),
})

IMPORT_WIX_SCHEMA = vol.Schema({
    vol.Required("since"): cv.date,
    vol.Optional("until"): cv.date,
    vol.Optional("source", default="all"): vol.In(["all", "events", "shop", "quotes"]),
})

type WixLexwareConfigEntry = ConfigEntry[WixLexwareManager]


async def async_setup_entry(hass: HomeAssistant, entry: WixLexwareConfigEntry) -> bool:
    manager = WixLexwareManager(hass, entry)
    await manager.async_setup()
    entry.runtime_data = manager
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    _register_services(hass)
    await _register_dashboard_strategy(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: WixLexwareConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    entry.runtime_data.async_unload()
    for service in (SERVICE_APPROVE, SERVICE_REJECT, SERVICE_RETRY, SERVICE_FETCH_WIX, SERVICE_IMPORT_WIX,
                    SERVICE_CONFIRM_PAYMENT, SERVICE_SYNC_PAYMENTS, SERVICE_SEND_MAIL, SERVICE_MARK_MAIL, SERVICE_SHOW_INVOICE,
                    SERVICE_APPROVE_QUOTE, SERVICE_REJECT_QUOTE, SERVICE_RETRY_QUOTE, SERVICE_SEND_QUOTE_MAILS, SERVICE_SHOW_WIX_FORM):
        hass.services.async_remove(DOMAIN, service)
    return True


STRATEGY_URL = f"/{DOMAIN}/wix-lexware-strategy.js"


async def _register_dashboard_strategy(hass: HomeAssistant) -> None:
    """Stellt die Dashboard-Strategie bereit: ein neues Dashboard wählt als Strategie *Wix → Lexware*."""
    if hass.data.get(f"{DOMAIN}_strategy"):
        return
    hass.data[f"{DOMAIN}_strategy"] = True
    path = Path(__file__).parent / "frontend" / "wix-lexware-strategy.js"
    await hass.http.async_register_static_paths([StaticPathConfig(STRATEGY_URL, str(path), False)])
    version = (await hass.async_add_executor_job(_manifest_version))
    frontend.add_extra_js_url(hass, f"{STRATEGY_URL}?v={version}")


def _manifest_version() -> str:
    import json
    return json.loads((Path(__file__).parent / "manifest.json").read_text()).get("version", "0")


async def _reload(hass: HomeAssistant, entry: WixLexwareConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _register_services(hass: HomeAssistant) -> None:
    def manager() -> WixLexwareManager:
        for entry in hass.config_entries.async_entries(DOMAIN):
            if getattr(entry, "runtime_data", None) is not None:
                return entry.runtime_data
        raise ServiceValidationError("Wix → Lexware ist nicht eingerichtet")

    def make(action: str):
        async def handler(call: ServiceCall) -> None:
            processor = manager().processor
            try:
                await getattr(processor, action)(call.data["order"])
            except (KeyError, ValueError) as err:
                raise ServiceValidationError(str(err).strip("'\"")) from err

        return handler

    for service, action in ((SERVICE_APPROVE, "approve"), (SERVICE_REJECT, "reject"), (SERVICE_RETRY, "retry")):
        hass.services.async_register(DOMAIN, service, make(action), schema=SERVICE_SCHEMA)

    async def fetch_wix_orders(call: ServiceCall) -> dict:
        """Zeigt Bestellungen aus Wix unverändert an (nur lesen). Zum Prüfen der Verbindung und zum Testen."""
        wix = manager().wix
        if wix is None:
            raise ServiceValidationError("Es ist kein Wix-Schlüssel eingetragen (Einstellungen der Integration)")
        zone = dt_util.get_default_time_zone()
        since = datetime.combine(call.data["since"], time.min, tzinfo=zone)
        until = call.data.get("until")
        until_dt = datetime.combine(until + timedelta(days=1), time.min, tzinfo=zone) if until else None
        try:
            if call.data["source"] == "events":
                orders = await wix.list_event_orders(since, until_dt, limit=call.data["limit"])
            else:
                orders = await wix.search_orders(since, until_dt, limit=call.data["limit"])
        except WixError as err:
            raise ServiceValidationError(str(err)) from err
        if call.data["summary"]:
            orders = [_summary(o) for o in orders]
        return {"count": len(orders), "orders": orders}

    async def import_wix_orders(call: ServiceCall) -> dict:
        """Holt Ticket- und Shop-Bestellungen aus Wix und verarbeitet sie wie Bestellungen aus dem Webhook (Testmodus beachtet)."""
        current = manager()
        if current.wix is None:
            raise ServiceValidationError("Es ist kein Wix-Schlüssel eingetragen (Einstellungen der Integration)")
        zone = dt_util.get_default_time_zone()
        since = datetime.combine(call.data["since"], time.min, tzinfo=zone)
        until = call.data.get("until")
        until_dt = datetime.combine(until + timedelta(days=1), time.min, tzinfo=zone) if until else None
        try:
            report = []
            if call.data["source"] in ("all", "events"):
                report += await current.async_import_wix_events(since, until_dt)
            if call.data["source"] in ("all", "shop"):
                report += await current.async_import_wix_shop(since, until_dt)
            if call.data["source"] in ("all", "quotes"):
                report += await current.async_import_quotes(since, until_dt)
        except WixError as err:
            raise ServiceValidationError(str(err)) from err
        return {"test_mode": current.test_mode, "count": len(report), "orders": report}

    async def confirm_payment(call: ServiceCall) -> None:
        """Markiert die Bestellung in Wix als bezahlt, nachdem Lexware die Rechnung als bezahlt führt."""
        try:
            await manager().async_confirm_payment(call.data["order"])
        except (KeyError, ValueError) as err:
            raise ServiceValidationError(str(err).strip("'\"")) from err

    async def send_invoice_mail(call: ServiceCall) -> None:
        """Schickt die fertige Rechnung als PDF per Mail an den Kunden (nach Bestätigung, nach einem Fehler oder noch einmal)."""
        try:
            await manager().async_send_invoice_mail(call.data["order"])
        except (KeyError, ValueError) as err:
            raise ServiceValidationError(str(err).strip("'\"")) from err

    async def mark_mail_sent(call: ServiceCall) -> None:
        """Merkt sich, dass die Rechnung von Hand verschickt wurde. Es geht keine Mail raus."""
        try:
            await manager().async_mark_mail_sent(call.data["order"])
        except (KeyError, ValueError) as err:
            raise ServiceValidationError(str(err).strip("'\"")) from err

    async def show_lexware_invoice(call: ServiceCall) -> dict:
        """Zeigt, was Lexware zur Rechnung einer Bestellung liefert (Rechnung und Kunde), zum Prüfen und Fehlersuchen."""
        try:
            return await manager().async_show_invoice(call.data["order"])
        except (KeyError, ValueError) as err:
            raise ServiceValidationError(str(err).strip("'\"")) from err
        except LexwareError as err:
            raise HomeAssistantError(str(err)) from err

    def make_quote(action: str):
        async def handler(call: ServiceCall) -> None:
            try:
                await manager().async_approve_quote(action, call.data["order"])
            except (KeyError, ValueError) as err:
                raise ServiceValidationError(str(err).strip("'\"")) from err

        return handler

    async def send_quote_mails(call: ServiceCall) -> dict:
        return await manager().async_send_quote_mails()

    async def show_wix_form(call: ServiceCall) -> dict:
        """Zeigt, was Wix zu Formularen, Buchungsservices und Einsendungen liefert (zum Einrichten der Angebote)."""
        return await manager().async_describe_wix_form(call.data.get("form", ""))

    for service, action in ((SERVICE_APPROVE_QUOTE, "approve"), (SERVICE_REJECT_QUOTE, "reject"), (SERVICE_RETRY_QUOTE, "retry")):
        hass.services.async_register(DOMAIN, service, make_quote(action), schema=SERVICE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SEND_QUOTE_MAILS, send_quote_mails, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(
        DOMAIN, SERVICE_SHOW_WIX_FORM, show_wix_form, schema=vol.Schema({vol.Optional("form"): cv.string}),
        supports_response=SupportsResponse.ONLY)

    async def sync_payments(call: ServiceCall) -> dict:
        handled = await manager().async_sync_payments()
        return {"orders": handled}

    hass.services.async_register(DOMAIN, SERVICE_SEND_MAIL, send_invoice_mail, schema=SERVICE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_MARK_MAIL, mark_mail_sent, schema=SERVICE_SCHEMA)
    hass.services.async_register(
        DOMAIN, SERVICE_SHOW_INVOICE, show_lexware_invoice, schema=SERVICE_SCHEMA, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, SERVICE_CONFIRM_PAYMENT, confirm_payment, schema=SERVICE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SYNC_PAYMENTS, sync_payments, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(
        DOMAIN, SERVICE_IMPORT_WIX, import_wix_orders, schema=IMPORT_WIX_SCHEMA, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(
        DOMAIN, SERVICE_FETCH_WIX, fetch_wix_orders, schema=FETCH_WIX_SCHEMA, supports_response=SupportsResponse.ONLY)


def _summary(order: dict) -> dict:
    """Kurzfassung einer Wix-Bestellung ohne personenbezogene Daten: zum Prüfen von Zahlart, Status und Beträgen."""
    if "orderNumber" in order:  # Wix Events
        items = [i.get("name") for i in (order.get("invoice") or {}).get("items", [])]
        return {"source": "events", "number": order.get("orderNumber"), "created": order.get("created"),
                "status": order.get("status"), "method": order.get("method"),
                "total": (order.get("totalPrice") or {}).get("amount"), "items": items}
    items = [(i.get("productName") or {}).get("original") for i in order.get("lineItems", [])]
    return {"source": "shop", "number": order.get("number"), "created": order.get("purchasedDate"),
            "status": order.get("paymentStatus"), "total": ((order.get("priceSummary") or {}).get("total") or {}).get("amount"),
            "items": items}
