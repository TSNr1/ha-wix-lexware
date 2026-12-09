"""Auswahl *Wartende Mail*: eine Rechnung, deren Mail wartet, für die Knöpfe *Als verschickt markieren* und *Jetzt verschicken*."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, SIGNAL_UPDATE
from .manager import WixLexwareManager


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([WaitingMailSelect(entry.runtime_data, entry), WaitingPaymentSelect(entry.runtime_data, entry),
                        QuoteRequestSelect(entry.runtime_data, entry)])


class WaitingMailSelect(SelectEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "waiting_mail"

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_waiting_mail"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Wix → Lexware", entry_type=DeviceEntryType.SERVICE)

    @property
    def options(self) -> list[str]:
        return list(self._manager.mail_options())

    @property
    def current_option(self) -> str | None:
        return next((name for name, key in self._manager.mail_options().items() if key == self._manager.mail_choice), None)

    async def async_select_option(self, option: str) -> None:
        self._manager.mail_choice = self._manager.mail_options().get(option, "")
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_UPDATE, self._refresh))

    @callback
    def _refresh(self) -> None:
        self.async_write_ha_state()


class WaitingPaymentSelect(WaitingMailSelect):
    """Auswahl *Wartende Zahlung*: eine Rechnung, die in Lexware bezahlt ist und noch nicht in Wix als bezahlt gemeldet wurde."""
    _attr_translation_key = "waiting_payment"

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry) -> None:
        super().__init__(manager, entry)
        self._attr_unique_id = f"{entry.entry_id}_waiting_payment"

    @property
    def options(self) -> list[str]:
        return list(self._manager.payment_options())

    @property
    def current_option(self) -> str | None:
        return next((name for name, key in self._manager.payment_options().items() if key == self._manager.payment_choice), None)

    async def async_select_option(self, option: str) -> None:
        self._manager.payment_choice = self._manager.payment_options().get(option, "")
        self.async_write_ha_state()


class QuoteRequestSelect(WaitingMailSelect):
    """Auswahl *Anfrage*: eine Formularanfrage, die auf Freigabe wartet, fehlgeschlagen oder in Lexware gelöscht ist."""
    _attr_translation_key = "quote_request"

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry) -> None:
        super().__init__(manager, entry)
        self._attr_unique_id = f"{entry.entry_id}_quote_request"

    @property
    def options(self) -> list[str]:
        return list(self._manager.quote_options())

    @property
    def current_option(self) -> str | None:
        return next((name for name, key in self._manager.quote_options().items() if key == self._manager.quote_choice), None)

    async def async_select_option(self, option: str) -> None:
        self._manager.quote_choice = self._manager.quote_options().get(option, "")
        self.async_write_ha_state()
