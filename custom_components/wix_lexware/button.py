"""Buttons: Bestellungen aus Wix sofort abrufen, auch wenn der automatische Abruf aus ist."""
from __future__ import annotations

from homeassistant.components import persistent_notification
from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .manager import WixLexwareManager

BUTTONS = (("fetch_events", "events", "Tickets"), ("fetch_shop", "shop", "Shop"), ("fetch_quotes", "quotes", "Anfragen"))


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    manager: WixLexwareManager = entry.runtime_data
    async_add_entities([*(FetchButton(manager, entry, *button) for button in BUTTONS), SyncPaymentsButton(manager, entry), SendMailsButton(manager, entry), SendQuoteMailsButton(manager, entry),
                        SelectedMailButton(manager, entry, "mark_selected_mail", "mark", "als verschickt markiert"),
                        SelectedMailButton(manager, entry, "send_selected_mail", "send", "verschickt"),
                        PaymentButton(manager, entry, "confirm_selected_payment", False),
                        PaymentButton(manager, entry, "confirm_all_payments", True),
                        SelectedQuoteButton(manager, entry, "approve_selected_quote", "approve", "freigegeben, das Angebot entsteht"),
                        SelectedQuoteButton(manager, entry, "retry_selected_quote", "retry", "neu erstellt"),
                        SelectedQuoteButton(manager, entry, "reject_selected_quote", "reject", "abgelehnt"),
                        CalendarButton(manager, entry, "sync_calendar", None), CalendarButton(manager, entry, "apply_calendar", True),
                        BookingButton(manager, entry)])


class FetchButton(ButtonEntity):
    _attr_has_entity_name = True

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry, key: str, source: str, label: str) -> None:
        self._manager = manager
        self._source = source
        self._label = label
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Wix → Lexware", entry_type=DeviceEntryType.SERVICE)

    async def async_press(self) -> None:
        report = await self._manager.async_fetch(self._source)
        new = sum(1 for r in report if r["result"] == "angenommen")
        known = sum(1 for r in report if r["result"] == "schon bekannt")
        other = len(report) - new - known
        text = f"{new} neu übernommen, {known} schon bekannt" + (f", {other} übersprungen oder abgewiesen" if other else "")
        persistent_notification.async_create(
            self.hass, text, title=f"Abruf {self._label}", notification_id=f"{DOMAIN}_fetch_{self._source}")


class SyncPaymentsButton(ButtonEntity):
    """Fragt bei Lexware ab, welche Rechnungen bezahlt sind, und gibt sie je nach Einstellung an Wix weiter."""
    _attr_has_entity_name = True
    _attr_translation_key = "sync_payments"

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_sync_payments"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Wix → Lexware", entry_type=DeviceEntryType.SERVICE)

    async def async_press(self) -> None:
        handled = await self._manager.async_sync_payments()
        text = f"{len(handled)} bezahlte Rechnung(en) gefunden" if handled else "Keine neu bezahlten Rechnungen"
        persistent_notification.async_create(
            self.hass, text, title="Zahlungen abgleichen", notification_id=f"{DOMAIN}_sync_payments")


class SendMailsButton(ButtonEntity):
    """Schickt alle Rechnungsmails, die auf Bestätigung warten oder gescheitert sind."""
    _attr_has_entity_name = True
    _attr_translation_key = "send_mails"

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_send_mails"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Wix → Lexware", entry_type=DeviceEntryType.SERVICE)

    async def async_press(self) -> None:
        result = await self._manager.async_send_pending_mails()
        if not any(result.values()):
            text = "Keine Rechnungsmails, die auf den Versand warten."
        else:
            text = f"{len(result['sent'])} verschickt"
            if result["failed"]:
                text += f", {len(result['failed'])} fehlgeschlagen (Einzelheiten in den Meldungen)"
            if result["skipped"]:
                text += f", {len(result['skipped'])} übersprungen (zum Beispiel ohne Adresse)"
        persistent_notification.async_create(
            self.hass, text, title="Rechnungsmails verschicken", notification_id=f"{DOMAIN}_send_mails")


class SelectedMailButton(ButtonEntity):
    """Wirkt auf die Rechnung, die in der Auswahl *Wartende Mail* gewählt ist: als verschickt markieren oder jetzt verschicken."""
    _attr_has_entity_name = True

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry, key: str, action: str, done: str) -> None:
        self._manager = manager
        self._action = action
        self._done = done
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Wix → Lexware", entry_type=DeviceEntryType.SERVICE)

    async def async_press(self) -> None:
        label = await self._manager.async_selected_mail(self._action)
        persistent_notification.async_create(
            self.hass, f"{label}: {self._done}.", title="Rechnungsmail", notification_id=f"{DOMAIN}_selected_mail")


class PaymentButton(ButtonEntity):
    """Meldet die gewählte Zahlung (oder alle wartenden) an Wix als bezahlt."""
    _attr_has_entity_name = True

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry, key: str, everything: bool) -> None:
        self._manager = manager
        self._everything = everything
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Wix → Lexware", entry_type=DeviceEntryType.SERVICE)

    async def async_press(self) -> None:
        if self._everything:
            result = await self._manager.async_confirm_all_payments()
            if not any(result.values()):
                text = "Keine Zahlungen, die auf die Meldung an Wix warten."
            else:
                text = f"{len(result['done'])} in Wix als bezahlt markiert"
                if result["failed"]:
                    text += f", {len(result['failed'])} fehlgeschlagen (Einzelheiten in den Meldungen)"
        else:
            text = f"{await self._manager.async_selected_payment()}: in Wix als bezahlt markiert."
        persistent_notification.async_create(
            self.hass, text, title="Zahlungen an Wix melden", notification_id=f"{DOMAIN}_payments_to_wix")


class SendQuoteMailsButton(ButtonEntity):
    """Schickt alle Angebotsmails, die auf Bestätigung warten oder gescheitert sind."""
    _attr_has_entity_name = True
    _attr_translation_key = "send_quote_mails"

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_send_quote_mails"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Wix → Lexware", entry_type=DeviceEntryType.SERVICE)

    async def async_press(self) -> None:
        result = await self._manager.async_send_quote_mails()
        text = (f"{len(result['sent'])} verschickt, {len(result['failed'])} fehlgeschlagen, {len(result['skipped'])} übersprungen"
                if any(result.values()) else "Keine Angebotsmails, die auf den Versand warten.")
        persistent_notification.async_create(
            self.hass, text, title="Angebotsmails", notification_id=f"{DOMAIN}_send_quote_mails")


class SelectedQuoteButton(ButtonEntity):
    """Wirkt auf die Anfrage, die in der Auswahl *Anfrage* gewählt ist: freigeben, neu erstellen oder ablehnen."""
    _attr_has_entity_name = True

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry, key: str, action: str, done: str) -> None:
        self._manager = manager
        self._action = action
        self._done = done
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Wix → Lexware", entry_type=DeviceEntryType.SERVICE)

    async def async_press(self) -> None:
        label = await self._manager.async_selected_quote(self._action)
        persistent_notification.async_create(
            self.hass, f"{label}: {self._done}.", title="Angebotsanfrage", notification_id=f"{DOMAIN}_selected_quote")


class CalendarButton(ButtonEntity):
    """*Kalender abgleichen* prüft und schreibt nur bei ausgeschaltetem Testmodus. *Vorschau übernehmen* schreibt immer."""
    _attr_has_entity_name = True

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry, key: str, apply: bool | None) -> None:
        self._manager = manager
        self._apply = apply
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Wix → Lexware", entry_type=DeviceEntryType.SERVICE)

    async def async_press(self) -> None:
        await self._manager.async_calendar_sync(self._apply)
        persistent_notification.async_create(
            self.hass, self._manager.calendar_result, title="Kalenderabgleich", notification_id=f"{DOMAIN}_calendar_sync")


class BookingButton(ButtonEntity):
    """*Buchungen abrufen*: sieht sofort in Wix nach neuen Buchungen und trägt sie in den Kalender ein."""
    _attr_has_entity_name = True

    def __init__(self, manager: WixLexwareManager, entry: ConfigEntry) -> None:
        self._manager = manager
        self._attr_translation_key = "fetch_bookings"
        self._attr_unique_id = f"{entry.entry_id}_fetch_bookings"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Wix → Lexware", entry_type=DeviceEntryType.SERVICE)

    async def async_press(self) -> None:
        done = await self._manager.async_booking_sync()
        persistent_notification.async_create(
            self.hass, f"{len(done)} neue Buchung(en) in den Kalender eingetragen." if done else "Keine neuen Buchungen.",
            title="Terminbuchung", notification_id=f"{DOMAIN}_booking_sync")
