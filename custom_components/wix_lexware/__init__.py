"""Wix → Lexware: neue Buchungen und Bestellungen aus Wix werden zu Rechnungen in Lexware Office."""
from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .manager import WixLexwareManager

PLATFORMS = ["sensor", "switch"]
SERVICE_APPROVE = "approve_order"
SERVICE_REJECT = "reject_order"
SERVICE_RETRY = "retry_order"
SERVICE_SCHEMA = vol.Schema({vol.Required("order"): cv.string})

type WixLexwareConfigEntry = ConfigEntry[WixLexwareManager]


async def async_setup_entry(hass: HomeAssistant, entry: WixLexwareConfigEntry) -> bool:
    manager = WixLexwareManager(hass, entry)
    await manager.async_setup()
    entry.runtime_data = manager
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    _register_services(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: WixLexwareConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    entry.runtime_data.async_unload()
    for service in (SERVICE_APPROVE, SERVICE_REJECT, SERVICE_RETRY):
        hass.services.async_remove(DOMAIN, service)
    return True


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
