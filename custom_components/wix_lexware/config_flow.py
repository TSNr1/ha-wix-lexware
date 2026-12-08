"""Einrichtung und Optionen der Wix-Lexware-Integration."""
from __future__ import annotations

import secrets
from typing import Any

import voluptuous as vol

from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError
from homeassistant.util import dt as dt_util

from .const import (
    CONF_API_KEY, CONF_CLOSING_TEXT, CONF_MODE, CONF_PAID_SYNC,
    CONF_MAIL_BCC, CONF_MAIL_BODY, CONF_COMPANY_NAME, CONF_COMPANY_OWNER, CONF_COMPANY_ADDRESS, CONF_COMPANY_PHONE, CONF_COMPANY_EMAIL, CONF_COMPANY_WEB, CONF_COMPANY_TAX_ID, CONF_COMPANY_BANK, CONF_COMPANY_SIGNATURE, CONF_MAIL_FROM, CONF_MAIL_MODE, CONF_MAIL_SUBJECT, CONF_SMTP_HOST, CONF_SMTP_PASSWORD,
    CONF_SMTP_PORT, CONF_SMTP_SECURITY, CONF_SMTP_USER, SMTP_SECURITIES, SMTP_STARTTLS, CONF_NOTIFY, CONF_DASHBOARD_URL, CONF_PAYMENT_DAYS, CONF_SECRET, CONF_START_DATE, CONF_WIX_API_KEY, CONF_WIX_SITE_ID, CONF_TEST_FROM, CONF_TEST_TO, CONF_VATFREE, CONF_SYNC_PRICES, CONF_POLL_MINUTES,
    CONF_POLL_MINUTES, CONF_PDF_KEEP_DAYS, CONF_WEBHOOK_ID, DEFAULT_PAYMENT_DAYS, DEFAULT_PDF_KEEP_DAYS, DEFAULT_POLL_MINUTES, DOMAIN, TAX_NOTES,
)
from .core.mail import DEFAULT_BODY, DEFAULT_SUBJECT, MAIL_APPROVE, MAIL_MODES
from .core.paid import PAID_APPROVE, PAID_MODES
from .core.processor import MODE_APPROVE, MODES
from .lexware_client import LexwareAuthError, LexwareClient, LexwareError
from .wix_client import WixAuthError, WixClient, WixError


def _notify_services(hass: HomeAssistant) -> list[str]:
    services = hass.services.async_services_for_domain("notify")
    return sorted(name for name in services if name.startswith("mobile_app_"))


def _webhook_url(hass: HomeAssistant, webhook_id: str) -> str:
    try:
        return webhook.async_generate_url(hass, webhook_id)
    except NoURLAvailableError:
        return f"/api/webhook/{webhook_id}"


def _settings_schema(hass: HomeAssistant, with_key: bool) -> vol.Schema:
    fields: dict[Any, Any] = {}
    if with_key:
        fields[vol.Required(CONF_API_KEY)] = selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))
    # Wix-Schlüssel: nötig, damit die Integration Bestellungen selbst abholen kann. Leer = nur Webhook.
    fields[vol.Optional(CONF_WIX_API_KEY)] = selector.TextSelector(
        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))
    fields[vol.Optional(CONF_WIX_SITE_ID)] = selector.TextSelector()
    # Vorbelegt mit heute: Bestellungen von früheren Tagen bleiben unberührt, bis du das Datum bewusst änderst.
    fields[vol.Required(CONF_START_DATE, default=dt_util.now().date().isoformat())] = selector.DateSelector()
    fields[vol.Optional(CONF_TEST_FROM)] = selector.DateSelector()
    fields[vol.Optional(CONF_TEST_TO)] = selector.DateSelector()
    fields[vol.Required(CONF_MODE, default=MODE_APPROVE)] = selector.SelectSelector(
        selector.SelectSelectorConfig(options=list(MODES), translation_key="mode",
                                      mode=selector.SelectSelectorMode.LIST))
    fields[vol.Required(CONF_PAID_SYNC, default=PAID_APPROVE)] = selector.SelectSelector(
        selector.SelectSelectorConfig(options=list(PAID_MODES), translation_key="paid_sync",
                                      mode=selector.SelectSelectorMode.LIST))
    fields[vol.Required(CONF_MAIL_MODE, default=MAIL_APPROVE)] = selector.SelectSelector(
        selector.SelectSelectorConfig(options=list(MAIL_MODES), translation_key="mail_mode",
                                      mode=selector.SelectSelectorMode.LIST))
    fields[vol.Optional(CONF_SMTP_HOST)] = selector.TextSelector()
    fields[vol.Required(CONF_SMTP_PORT, default=587)] = selector.NumberSelector(
        selector.NumberSelectorConfig(min=1, max=65535, step=1, mode=selector.NumberSelectorMode.BOX))
    fields[vol.Required(CONF_SMTP_SECURITY, default=SMTP_STARTTLS)] = selector.SelectSelector(
        selector.SelectSelectorConfig(options=list(SMTP_SECURITIES), translation_key="smtp_security",
                                      mode=selector.SelectSelectorMode.LIST))
    fields[vol.Optional(CONF_SMTP_USER)] = selector.TextSelector()
    fields[vol.Optional(CONF_SMTP_PASSWORD)] = selector.TextSelector(
        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))
    fields[vol.Optional(CONF_MAIL_FROM)] = selector.TextSelector()
    fields[vol.Optional(CONF_MAIL_BCC)] = selector.TextSelector()
    fields[vol.Optional(CONF_MAIL_SUBJECT, default=DEFAULT_SUBJECT)] = selector.TextSelector()
    fields[vol.Optional(CONF_MAIL_BODY, default=DEFAULT_BODY)] = selector.TextSelector(selector.TextSelectorConfig(multiline=True))
    for c in (CONF_COMPANY_NAME, CONF_COMPANY_OWNER, CONF_COMPANY_PHONE, CONF_COMPANY_EMAIL, CONF_COMPANY_WEB, CONF_COMPANY_TAX_ID):
        fields[vol.Optional(c)] = selector.TextSelector()
    for c in (CONF_COMPANY_ADDRESS, CONF_COMPANY_BANK):
        fields[vol.Optional(c)] = selector.TextSelector(selector.TextSelectorConfig(multiline=True))
    fields[vol.Optional(CONF_COMPANY_SIGNATURE)] = selector.TextSelector(selector.TextSelectorConfig(multiline=True))
    fields[vol.Required(CONF_PAYMENT_DAYS, default=DEFAULT_PAYMENT_DAYS)] = selector.NumberSelector(
        selector.NumberSelectorConfig(min=1, max=90, step=1, mode=selector.NumberSelectorMode.BOX))
    fields[vol.Required(CONF_VATFREE, default=True)] = selector.BooleanSelector()
    fields[vol.Required(CONF_SYNC_PRICES, default=False)] = selector.BooleanSelector()
    fields[vol.Required(CONF_POLL_MINUTES, default=DEFAULT_POLL_MINUTES)] = selector.NumberSelector(
        selector.NumberSelectorConfig(min=5, max=1440, step=5, unit_of_measurement="min", mode=selector.NumberSelectorMode.BOX))
    fields[vol.Required(CONF_PDF_KEEP_DAYS, default=DEFAULT_PDF_KEEP_DAYS)] = selector.NumberSelector(
        selector.NumberSelectorConfig(min=0, max=365, step=1, unit_of_measurement="d", mode=selector.NumberSelectorMode.BOX))
    for key, default in TAX_NOTES.values():
        fields[vol.Optional(key, default=default)] = selector.TextSelector()
    fields[vol.Optional(CONF_CLOSING_TEXT, default="")] = selector.TextSelector(selector.TextSelectorConfig(multiline=True))
    notify = _notify_services(hass)
    if notify:
        fields[vol.Optional(CONF_NOTIFY)] = selector.SelectSelector(
            selector.SelectSelectorConfig(options=notify, mode=selector.SelectSelectorMode.DROPDOWN))
        fields[vol.Optional(CONF_DASHBOARD_URL)] = selector.TextSelector()
    return vol.Schema(fields)


async def _check_wix(hass: HomeAssistant, data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Prüft den optionalen Wix-Schlüssel und trägt die gefundene Website-ID ein. Gibt (Daten, Fehler) zurück."""
    data = dict(data)
    key = (data.get(CONF_WIX_API_KEY) or "").strip()
    data.pop(CONF_WIX_API_KEY, None)
    site = (data.pop(CONF_WIX_SITE_ID, None) or "").strip()
    if not key:
        return data, {}
    client = WixClient(async_get_clientsession(hass), key, site)
    try:
        site = await client.check()
    except WixAuthError:
        return data, {"base": "invalid_wix_auth"}
    except WixError as err:
        # Mehrere Websites: die ID wird dann von Hand gebraucht.
        return data, {"base": "wix_site_unknown" if "Website-ID" in str(err) else "cannot_connect_wix"}
    return {**data, CONF_WIX_API_KEY: key, CONF_WIX_SITE_ID: site}, {}


class WixLexwareConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            client = LexwareClient(async_get_clientsession(self.hass), user_input[CONF_API_KEY].strip())
            try:
                await client.profile()
            except LexwareAuthError:
                errors["base"] = "invalid_auth"
            except LexwareError:
                errors["base"] = "cannot_connect"
            else:
                checked, errors = await _check_wix(self.hass, user_input)
            if not errors:
                user_input = checked
                self._data = {**user_input, CONF_API_KEY: user_input[CONF_API_KEY].strip(),
                              CONF_PAYMENT_DAYS: int(user_input[CONF_PAYMENT_DAYS]),
                              CONF_WEBHOOK_ID: webhook.async_generate_id(), CONF_SECRET: secrets.token_urlsafe(32)}
                return await self.async_step_webhook()
        return self.async_show_form(
            step_id="user", data_schema=self.add_suggested_values_to_schema(
                _settings_schema(self.hass, with_key=True), user_input), errors=errors)

    async def async_step_webhook(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Zeigt Adresse und Geheimnis einmal an, damit sie in Wix eingetragen werden können."""
        if user_input is not None:
            return self.async_create_entry(title="Wix → Lexware", data=self._data)
        return self.async_show_form(
            step_id="webhook", data_schema=vol.Schema({}),
            description_placeholders={
                "url": _webhook_url(self.hass, self._data[CONF_WEBHOOK_ID]), "secret": self._data[CONF_SECRET]})

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return WixLexwareOptionsFlow()


class WixLexwareOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        current = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None:
            checked, errors = await _check_wix(self.hass, user_input)
            if not errors:
                return self.async_create_entry(data={**checked, CONF_PAYMENT_DAYS: int(checked[CONF_PAYMENT_DAYS])})
            current = {**current, **user_input}
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(_settings_schema(self.hass, with_key=False), current),
            errors=errors,
            description_placeholders={
                "url": _webhook_url(self.hass, self.config_entry.data[CONF_WEBHOOK_ID]),
                "secret": self.config_entry.data[CONF_SECRET]})
