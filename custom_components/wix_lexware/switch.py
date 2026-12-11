"""Schalter: *Testmodus* (nur Entwürfe in Lexware) und *Automatisch abrufen* (Bestellungen aus Wix holen) und *Rechnungsmails automatisch verschicken*."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, SIGNAL_UPDATE
from .core.mail import MAIL_AUTO
from .manager import WixLexwareManager


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([TestModeSwitch(entry.runtime_data, entry), AutoFetchSwitch(entry.runtime_data, entry),
                        AutoMailSwitch(entry.runtime_data, entry), QuoteTestModeSwitch(entry.runtime_data, entry),
                        CalendarTestModeSwitch(entry.runtime_data, entry)])


class TestModeSwitch(SwitchEntity):
    __test__ = False  # kein pytest-Testfall, trotz des Namens
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "test_mode"

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_test_mode"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Wix → Lexware", entry_type=DeviceEntryType.SERVICE)

    @property
    def is_on(self) -> bool:
        return self._manager.test_mode

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._manager.async_set_test_mode(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._manager.async_set_test_mode(False)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_UPDATE, self._refresh))

    @callback
    def _refresh(self) -> None:
        self.async_write_ha_state()


class AutoFetchSwitch(TestModeSwitch):
    """An: Die Integration holt Bestellungen aus Wix im eingestellten Abstand selbst. Aus: nur per Button oder Webhook."""
    __test__ = False
    _attr_translation_key = "auto_fetch"

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry) -> None:
        super().__init__(manager, entry)
        self._attr_unique_id = f"{entry.entry_id}_auto_fetch"

    @property
    def is_on(self) -> bool:
        return self._manager.auto_fetch

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._manager.async_set_auto_fetch(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._manager.async_set_auto_fetch(False)


class AutoMailSwitch(TestModeSwitch):
    """An: Rechnungsmails gehen gleich nach dem Fertigstellen raus. Aus: sie warten auf den Button *Rechnungsmails verschicken*.
    Bei der Einstellung *keine Mail* lässt sich der Schalter nicht einschalten."""
    __test__ = False
    _attr_translation_key = "auto_mail"

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry) -> None:
        super().__init__(manager, entry)
        self._attr_unique_id = f"{entry.entry_id}_auto_mail"

    @property
    def is_on(self) -> bool:
        return self._manager.mail_mode == MAIL_AUTO

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._manager.async_set_mail_auto(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._manager.async_set_mail_auto(False)


class QuoteTestModeSwitch(TestModeSwitch):
    """Testmodus der Angebote: nur Entwürfe in Lexware und keine Mail an Kunden. Unabhängig vom Testmodus der Rechnungen."""
    __test__ = False
    _attr_translation_key = "quote_test_mode"

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry) -> None:
        super().__init__(manager, entry)
        self._attr_unique_id = f"{entry.entry_id}_quote_test_mode"

    @property
    def is_on(self) -> bool:
        return self._manager.quote_test_mode

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._manager.async_set_quote_test_mode(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._manager.async_set_quote_test_mode(False)


class CalendarTestModeSwitch(TestModeSwitch):
    """Testmodus des Kalenderabgleichs: nur Vorschau, geschrieben wird erst auf Knopfdruck. Aus: der Abgleich sperrt und gibt selbst frei."""
    __test__ = False
    _attr_translation_key = "calendar_test_mode"

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry) -> None:
        super().__init__(manager, entry)
        self._attr_unique_id = f"{entry.entry_id}_calendar_test_mode"

    @property
    def is_on(self) -> bool:
        return self._manager.calendar_test_mode

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._manager.async_set_calendar_test_mode(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._manager.async_set_calendar_test_mode(False)
