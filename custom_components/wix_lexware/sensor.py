"""Sensoren: wartende Bestellungen, wartende Mails, Fehler und letzte Rechnung."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SIGNAL_UPDATE
from .core.ledger import ERROR, MAIL_WAITING, PENDING
from .core.overview import overview
from .core.quotes import overview_rows
from .manager import WixLexwareManager


@dataclass(frozen=True, kw_only=True)
class WixLexwareSensorDescription(SensorEntityDescription):
    value: Callable[[WixLexwareManager], int | str | datetime | None]
    attrs: Callable[[WixLexwareManager], dict] | None = None


def _waiting_mails(manager: WixLexwareManager) -> list:
    return [e for e in manager.ledger.entries.values() if e.mail_state == MAIL_WAITING]


def _waiting_payments(manager: WixLexwareManager) -> list:
    return manager.payments.waiting() if manager.payments is not None else []


SENSORS = (
    WixLexwareSensorDescription(
        key="pending_orders", translation_key="pending_orders", state_class=SensorStateClass.MEASUREMENT,
        value=lambda m: len(m.ledger.in_state(PENDING)),
        attrs=lambda m: {"orders": [e.key for e in m.ledger.in_state(PENDING)]}),
    WixLexwareSensorDescription(
        key="waiting_mails", translation_key="waiting_mails", state_class=SensorStateClass.MEASUREMENT,
        value=lambda m: len(_waiting_mails(m)),
        attrs=lambda m: {"orders": [e.key for e in _waiting_mails(m)]}),
    WixLexwareSensorDescription(
        key="waiting_payments", translation_key="waiting_payments", state_class=SensorStateClass.MEASUREMENT,
        value=lambda m: len(_waiting_payments(m)),
        attrs=lambda m: {"orders": [e.key for e in _waiting_payments(m)]}),
    WixLexwareSensorDescription(
        key="error_orders", translation_key="error_orders", state_class=SensorStateClass.MEASUREMENT,
        value=lambda m: len(m.ledger.in_state(ERROR)),
        attrs=lambda m: {"orders": {e.key: e.error for e in m.ledger.in_state(ERROR)}}),
    WixLexwareSensorDescription(
        key="orders_overview", translation_key="orders_overview", state_class=SensorStateClass.MEASUREMENT,
        value=lambda m: len(m.ledger.entries),
        attrs=lambda m: {"orders": [*overview(list(m.ledger.entries.values())), *overview_rows(m.quote_book, tz=dt_util.get_default_time_zone())]}),
    WixLexwareSensorDescription(
        key="last_fetch", translation_key="last_fetch", device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda m: m.last_fetch_at),
    WixLexwareSensorDescription(
        key="calendar_changes", translation_key="calendar_changes", state_class=SensorStateClass.MEASUREMENT,
        value=lambda m: len(m.calendar_plan.changes) if m.calendar_plan is not None else None,
        attrs=lambda m: {
            "lock": [c.day.isoformat() for c in m.calendar_plan.to_lock] if m.calendar_plan else [],
            "unlock": [c.day.isoformat() for c in m.calendar_plan.to_unlock] if m.calendar_plan else [],
            "release": [c.day.isoformat() for c in m.calendar_plan.to_release] if m.calendar_plan else [],
            "booked_days": m.calendar_plan.booked if m.calendar_plan else 0,
            "checked_at": m.calendar_checked_at.isoformat() if m.calendar_checked_at else None,
            "result": m.calendar_result, "error": m.calendar_error,
            "test_mode": m.calendar_test_mode}),
    WixLexwareSensorDescription(
        key="last_invoice", translation_key="last_invoice",
        value=lambda m: (m.ledger.last_invoice().invoice_number if m.ledger.last_invoice() else None),
        attrs=lambda m: ({"order": m.ledger.last_invoice().key} if m.ledger.last_invoice() else {})),
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    manager: WixLexwareManager = entry.runtime_data
    async_add_entities(WixLexwareSensor(manager, entry, description) for description in SENSORS)


class WixLexwareSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _unrecorded_attributes = frozenset({"orders"})  # lange Liste, soll nicht in die Datenbank
    entity_description: WixLexwareSensorDescription

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry, description: WixLexwareSensorDescription) -> None:
        self._manager = manager
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Wix → Lexware", entry_type=DeviceEntryType.SERVICE)

    @property
    def native_value(self) -> int | str | datetime | None:
        return self.entity_description.value(self._manager)

    @property
    def extra_state_attributes(self) -> dict | None:
        attrs = self.entity_description.attrs
        return attrs(self._manager) if attrs else None

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_UPDATE, self._refresh))

    @callback
    def _refresh(self) -> None:
        self.async_write_ha_state()
