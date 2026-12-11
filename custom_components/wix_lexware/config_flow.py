"""Einrichtung (Assistent) und Einstellungen (Menü) der Wix-Lexware-Integration."""
from __future__ import annotations

import re
import secrets
from pathlib import Path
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
    ATTACH_DIR, CONF_ATTACH_EVENTS, CONF_ATTACH_QUOTES, CONF_ATTACH_SHOP,
    CONF_API_KEY, CONF_CLOSING_TEXT, CONF_MODE, CONF_PAID_SYNC,
    CONF_MAIL_BCC, CONF_MAIL_BODY, CONF_COMPANY_NAME, CONF_COMPANY_OWNER, CONF_COMPANY_ADDRESS, CONF_COMPANY_PHONE, CONF_COMPANY_EMAIL, CONF_COMPANY_WEB, CONF_COMPANY_TAX_ID, CONF_COMPANY_BANK, CONF_COMPANY_SIGNATURE, CONF_MAIL_FROM, CONF_MAIL_MODE, CONF_MAIL_SUBJECT, CONF_SMTP_HOST, CONF_SMTP_PASSWORD,
    CONF_SMTP_PORT, CONF_SMTP_SECURITY, CONF_SMTP_USER, SMTP_SECURITIES, SMTP_SSL, SMTP_STARTTLS, CONF_NOTIFY, CONF_DASHBOARD_URL, CONF_PAYMENT_DAYS, CONF_SECRET, CONF_START_DATE, CONF_WIX_API_KEY, CONF_WIX_SITE_ID, CONF_TEST_FROM, CONF_TEST_TO, CONF_VATFREE, CONF_SYNC_PRICES, CONF_POLL_MINUTES,
    CONF_QUOTE_MODE, CONF_QUOTE_MAIL_MODE, CONF_QUOTE_START, CONF_QUOTE_FORM, CONF_QUOTE_FIELDS, CONF_QUOTE_MAP, CONF_QUOTE_NIGHTS,
    CONF_QUOTE_UE_DAY, CONF_QUOTE_MINUTES_UE, CONF_QUOTE_KM_A, CONF_QUOTE_KM_B, CONF_QUOTE_KM_C, CONF_QUOTE_KM_MAX, CONF_QUOTE_VALID_DAYS,
    CONF_QUOTE_TRAVEL, CONF_QUOTE_ORIGIN, CONF_QUOTE_SUBJECT, CONF_QUOTE_BODY, CONF_QUOTE_DOODLE, QUOTE_ARTICLE_KEYS,
    CONF_CAL_ENTITIES, CONF_CAL_MINUTES, DEFAULT_CAL_MINUTES, CONF_BOOKING_URL, CONF_BOOKING_CALENDAR, CONF_BOOKING_MINUTES,
    DEFAULT_BOOKING_MINUTES, CONF_BOOKING_INVOICE, BOOKING_INVOICE_MODES, DEFAULT_BOOKING_INVOICE,
    CONF_PDF_KEEP_DAYS, CONF_WEBHOOK_ID, DEFAULT_PAYMENT_DAYS, DEFAULT_PDF_KEEP_DAYS, DEFAULT_POLL_MINUTES, DOMAIN, TAX_NOTES,
)
from .core.attachments import names_of
from .core.mail import DEFAULT_BODY, DEFAULT_SUBJECT, MAIL_APPROVE, MAIL_MODES, MAIL_OFF
from .core.inhouse import field_map_from, norm as norm_topic
from .core.articles import ArticleRef
from .core.mapping import TopicRow, form_options, rows_from, suggest_roles, suggest_rows, usable_services
from .core.paid import PAID_APPROVE, PAID_MODES
from .core.processor import MODE_APPROVE, MODES
from .core.quotes import DEFAULT_BODY as QUOTE_BODY, DEFAULT_SUBJECT as QUOTE_SUBJECT, MODES as QUOTE_MODES
from .lexware_client import LexwareAuthError, LexwareClient, LexwareError
from .smtp_check import check_smtp
from .wix_client import WixAuthError, WixClient, WixError

CONF_SMTP_CHECK = "smtp_check"  # nur im Dialog: Mailkonto beim Speichern prüfen, wird nicht gespeichert
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_NUMBERS = (CONF_PAYMENT_DAYS, CONF_SMTP_PORT, CONF_POLL_MINUTES, CONF_PDF_KEEP_DAYS, CONF_QUOTE_UE_DAY, CONF_QUOTE_MINUTES_UE,
            CONF_QUOTE_KM_A, CONF_QUOTE_KM_B, CONF_QUOTE_KM_C, CONF_QUOTE_KM_MAX, CONF_QUOTE_VALID_DAYS, CONF_CAL_MINUTES, CONF_BOOKING_MINUTES)
_MULTILINE = (CONF_MAIL_BODY, CONF_COMPANY_SIGNATURE, CONF_CLOSING_TEXT, CONF_COMPANY_ADDRESS, CONF_COMPANY_BANK,
              CONF_QUOTE_FIELDS, CONF_QUOTE_MAP, CONF_QUOTE_NIGHTS, CONF_QUOTE_BODY)
_OBSOLETE_OPTIONS = ("quote_topics", "quote_article_hours")  # 0.16.0/0.16.1: ersetzt durch die Zuordnung je Thema
_NOT_OPTIONS = (CONF_API_KEY, CONF_WEBHOOK_ID, CONF_SECRET)  # liegen in den Daten, nicht in den Einstellungen


def _notify_services(hass: HomeAssistant) -> list[str]:
    services = hass.services.async_services_for_domain("notify")
    return sorted(name for name in services if name.startswith("mobile_app_"))


def _text(multiline: bool = False, password: bool = False) -> selector.TextSelector:
    if password:
        return selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))
    return selector.TextSelector(selector.TextSelectorConfig(multiline=multiline))


def _number(minimum: int, maximum: int, step: int = 1, unit: str | None = None) -> selector.NumberSelector:
    config: dict[str, Any] = {"min": minimum, "max": maximum, "step": step, "mode": selector.NumberSelectorMode.BOX}
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(selector.NumberSelectorConfig(**config))


def _choice(options, key: str) -> selector.SelectSelector:
    return selector.SelectSelector(selector.SelectSelectorConfig(
        options=list(options), translation_key=key, mode=selector.SelectSelectorMode.LIST))


# Bereiche der Einrichtung und der Einstellungen. Jeder liefert seine Felder; die Texte stehen in den Übersetzungen.
def _pick(options: list[tuple[str, str]], current: set[str] | None = None) -> selector.SelectSelector:
    """Auswahl mit Beschriftung, damit auch im geschlossenen Feld der Name steht und nicht die ID.

    Eigene Eingabe gibt es nur, wenn die Liste nicht geladen werden konnte. Ein gespeicherter Wert, der nicht (mehr)
    in der Liste steht, bleibt als Eintrag erhalten und wird nicht stillschweigend verworfen.
    """
    options = list(options)
    if options:
        known = {value for value, _ in options}
        options += [(value, f"{value} (nicht in der Liste)") for value in sorted(current or ()) if value and value not in known]
    return selector.SelectSelector(selector.SelectSelectorConfig(
        options=[selector.SelectOptionDict(value=v, label=label) for v, label in options], custom_value=not options,
        mode=selector.SelectSelectorMode.DROPDOWN))


def _files(options: list[tuple[str, str]], current: set[str] | None = None) -> selector.SelectSelector:
    """Mehrfachauswahl der Dateien im Anhänge-Ordner. Ein gewählter Name, der nicht (mehr) im Ordner liegt, bleibt als
    Eintrag erhalten und wird nicht stillschweigend verworfen."""
    options = list(options)
    known = {value for value, _ in options}
    options += [(value, f"{value} (nicht im Ordner)") for value in sorted(current or ()) if value and value not in known]
    return selector.SelectSelector(selector.SelectSelectorConfig(
        options=[selector.SelectOptionDict(value=v, label=label) for v, label in options], multiple=True,
        custom_value=not options, mode=selector.SelectSelectorMode.DROPDOWN))


def attachment_files(hass: HomeAssistant) -> list[tuple[str, str]]:
    """Dateien im Ordner für feste Mail-Anhänge (blockierend, im Executor aufrufen)."""
    folder = Path(hass.config.path(*ATTACH_DIR))
    if not folder.is_dir():
        return []
    return [(p.name, p.name) for p in sorted(folder.iterdir()) if p.is_file() and not p.name.startswith(".")]


def _travel_entries(hass: HomeAssistant) -> list[tuple[str, str]]:
    return [(e.entry_id, f"{e.domain}: {e.title}") for domain in ("google_travel_time", "waze_travel_time")
            for e in hass.config_entries.async_entries(domain)]


def _fields(step: str, hass: HomeAssistant, extra: dict[str, list[tuple[str, str]]] | None = None) -> dict[Any, Any]:
    extra = extra or {}
    def current(kind: str) -> set[str]:
        """Gespeicherte Werte dieser Auswahl (Art, Wert), damit sie auch dann erhalten bleiben, wenn die Liste sie nicht kennt."""
        return {value for name, value in extra.get("current", []) if name == kind}

    f: dict[Any, Any] = {}
    if step in ("user", "connections"):
        f[vol.Required(CONF_API_KEY)] = _text(password=True)
        f[vol.Optional(CONF_WIX_API_KEY)] = _text(password=True)
        f[vol.Optional(CONF_WIX_SITE_ID)] = _text()
        # Vorbelegt mit heute: Bestellungen von früheren Tagen bleiben unberührt, bis du das Datum bewusst änderst.
        f[vol.Required(CONF_START_DATE, default=dt_util.now().date().isoformat())] = selector.DateSelector()
    elif step == "workflow":
        f[vol.Required(CONF_MODE, default=MODE_APPROVE)] = _choice(MODES, "mode")
        f[vol.Required(CONF_PAID_SYNC, default=PAID_APPROVE)] = _choice(PAID_MODES, "paid_sync")
        f[vol.Required(CONF_MAIL_MODE, default=MAIL_APPROVE)] = _choice(MAIL_MODES, "mail_mode")
        f[vol.Required(CONF_POLL_MINUTES, default=DEFAULT_POLL_MINUTES)] = _number(5, 1440, 5, "min")
    elif step == "invoice":
        f[vol.Required(CONF_PAYMENT_DAYS, default=DEFAULT_PAYMENT_DAYS)] = _number(1, 90)
        f[vol.Required(CONF_VATFREE, default=True)] = selector.BooleanSelector()
        f[vol.Required(CONF_SYNC_PRICES, default=False)] = selector.BooleanSelector()
        for key, _default in TAX_NOTES.values():  # keine Vorgabe: den Hinweis legt der Nutzer mit seinem Steuerberater fest
            f[vol.Optional(key)] = _text()
        f[vol.Optional(CONF_CLOSING_TEXT, default="")] = _text(multiline=True)
    elif step == "mail":
        f[vol.Optional(CONF_SMTP_HOST)] = _text()
        f[vol.Required(CONF_SMTP_SECURITY, default=SMTP_STARTTLS)] = _choice(SMTP_SECURITIES, "smtp_security")
        f[vol.Required(CONF_SMTP_PORT, default=587)] = _number(1, 65535)
        f[vol.Optional(CONF_SMTP_USER)] = _text()
        f[vol.Optional(CONF_SMTP_PASSWORD)] = _text(password=True)
        f[vol.Optional(CONF_MAIL_FROM)] = _text()
        f[vol.Optional(CONF_MAIL_BCC)] = _text()
        f[vol.Optional(CONF_MAIL_SUBJECT, default=DEFAULT_SUBJECT)] = _text()
        f[vol.Optional(CONF_MAIL_BODY, default=DEFAULT_BODY)] = _text(multiline=True)
        if "files" in extra:
            f[vol.Optional(CONF_ATTACH_EVENTS)] = _files(extra["files"], current("files"))
            f[vol.Optional(CONF_ATTACH_SHOP)] = _files(extra["files"], current("files"))
        f[vol.Required(CONF_SMTP_CHECK, default=True)] = selector.BooleanSelector()
    elif step == "company":
        for c in (CONF_COMPANY_NAME, CONF_COMPANY_OWNER, CONF_COMPANY_PHONE, CONF_COMPANY_EMAIL, CONF_COMPANY_WEB, CONF_COMPANY_TAX_ID):
            f[vol.Optional(c)] = _text()
        for c in (CONF_COMPANY_ADDRESS, CONF_COMPANY_BANK, CONF_COMPANY_SIGNATURE):
            f[vol.Optional(c)] = _text(multiline=True)
    elif step == "notify":
        notify = _notify_services(hass)
        if notify:
            f[vol.Optional(CONF_NOTIFY)] = selector.SelectSelector(
                selector.SelectSelectorConfig(options=notify, mode=selector.SelectSelectorMode.DROPDOWN))
            f[vol.Optional(CONF_DASHBOARD_URL)] = _text()
    elif step == "test":
        f[vol.Optional(CONF_TEST_FROM)] = selector.DateSelector()
        f[vol.Optional(CONF_TEST_TO)] = selector.DateSelector()
    elif step == "cleanup":
        f[vol.Required(CONF_PDF_KEEP_DAYS, default=DEFAULT_PDF_KEEP_DAYS)] = _number(0, 365, 1, "d")
    elif step == "quotes":
        f[vol.Required(CONF_QUOTE_MODE, default="off")] = _choice(QUOTE_MODES, "quote_mode")
        f[vol.Required(CONF_QUOTE_MAIL_MODE, default="off")] = _choice(QUOTE_MODES, "quote_mode")
        f[vol.Optional(CONF_QUOTE_START)] = selector.DateSelector()
        f[vol.Optional(CONF_QUOTE_FORM)] = _pick(extra.get("forms", []), current("forms"))
        f[vol.Optional(CONF_QUOTE_FIELDS)] = _text(multiline=True)
        f[vol.Optional(CONF_QUOTE_NIGHTS)] = _text(multiline=True)
        for key in QUOTE_ARTICLE_KEYS.values():
            f[vol.Optional(key)] = _pick(extra.get("articles", []), current("articles"))
        f[vol.Required(CONF_QUOTE_VALID_DAYS, default=30)] = _number(1, 365, 1, "d")
        f[vol.Optional(CONF_QUOTE_DOODLE)] = _text()
        f[vol.Optional(CONF_QUOTE_SUBJECT, default=QUOTE_SUBJECT)] = _text()
        f[vol.Optional(CONF_QUOTE_BODY, default=QUOTE_BODY)] = _text(multiline=True)
        if "files" in extra:
            f[vol.Optional(CONF_ATTACH_QUOTES)] = _files(extra["files"], current("files"))
    elif step == "calendar":
        f[vol.Optional(CONF_CAL_ENTITIES)] = selector.EntitySelector(
            selector.EntitySelectorConfig(domain="calendar", multiple=True))
        f[vol.Required(CONF_CAL_MINUTES, default=DEFAULT_CAL_MINUTES)] = _number(5, 1440, 5, "min")
    elif step == "booking":
        f[vol.Optional(CONF_BOOKING_URL)] = _text()
        f[vol.Optional(CONF_BOOKING_CALENDAR)] = selector.EntitySelector(selector.EntitySelectorConfig(domain="calendar"))
        f[vol.Required(CONF_BOOKING_MINUTES, default=DEFAULT_BOOKING_MINUTES)] = _number(1, 60, 1, "min")
        f[vol.Required(CONF_BOOKING_INVOICE, default=DEFAULT_BOOKING_INVOICE)] = _choice(BOOKING_INVOICE_MODES, "booking_invoice")
    elif step == "quote_topic":
        f[vol.Optional("service")] = _pick(extra.get("services", []), current("services"))
        f[vol.Optional("article")] = _pick(extra.get("articles", []), current("articles"))
    elif step == "quote_rules":
        f[vol.Required(CONF_QUOTE_UE_DAY, default=8)] = _number(1, 24)
        f[vol.Required(CONF_QUOTE_MINUTES_UE, default=60)] = _number(1, 600, 1, "min")
        f[vol.Required(CONF_QUOTE_KM_A, default=0)] = _number(0, 2000, 1, "km")
        f[vol.Required(CONF_QUOTE_KM_B, default=0)] = _number(0, 2000, 1, "km")
        f[vol.Required(CONF_QUOTE_KM_C, default=0)] = _number(0, 2000, 1, "km")
        f[vol.Required(CONF_QUOTE_KM_MAX, default=600)] = _number(1, 5000, 1, "km")
        travel = _travel_entries(hass)
        if travel:
            f[vol.Optional(CONF_QUOTE_TRAVEL)] = _pick(travel, current("travel"))
        f[vol.Optional(CONF_QUOTE_ORIGIN)] = _text()
    return f


def _schema(hass: HomeAssistant, step: str, extra: dict[str, list[tuple[str, str]]] | None = None) -> vol.Schema:
    return vol.Schema(_fields(step, hass, extra))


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


async def _check_mail(hass: HomeAssistant, data: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    """Prüft die Mailangaben. Gibt (Fehler, Platzhalter für die Fehlertexte) zurück."""
    errors: dict[str, str] = {}
    for key in (CONF_SMTP_HOST, CONF_SMTP_USER, CONF_SMTP_PASSWORD):
        if not str(data.get(key) or "").strip():
            errors[key] = "required_for_mail"
    for key in (CONF_MAIL_FROM, CONF_MAIL_BCC):
        value = str(data.get(key) or "").strip()
        if value and not _EMAIL.match(value):
            errors[key] = "invalid_email"
    port, security = int(data.get(CONF_SMTP_PORT) or 0), data.get(CONF_SMTP_SECURITY)
    if not errors and ((security == SMTP_SSL and port == 587) or (security != SMTP_SSL and port == 465)):
        errors[CONF_SMTP_PORT] = "port_mismatch"
    placeholders = {"detail": ""}
    if not errors and data.get(CONF_SMTP_CHECK):
        password = "".join(str(data[CONF_SMTP_PASSWORD]).split())  # Google zeigt App-Passwörter mit Leerzeichen
        problem = await hass.async_add_executor_job(
            check_smtp, str(data[CONF_SMTP_HOST]).strip(), port, str(security), str(data[CONF_SMTP_USER]).strip(), password)
        if problem:
            errors["base"], placeholders["detail"] = problem
    return errors, placeholders


def _clean(step: str, user_input: dict[str, Any]) -> dict[str, Any]:
    """Zahlen als ganze Zahlen, Texte ohne Rand; leere Felder fehlen."""
    out: dict[str, Any] = {}
    for key, value in user_input.items():
        if key in _NUMBERS and value not in (None, ""):
            value = int(value)
        elif isinstance(value, str) and key not in _MULTILINE:
            value = value.strip()
        if value not in (None, "", []):
            out[key] = value
    if step == "invoice":  # leer gespeichert, damit der alte Standardtext nicht wieder einspringt
        for key, _default in TAX_NOTES.values():
            out.setdefault(key, "")
    return out


_LINKS = {
    "lexware_url": "https://app.lexware.de/addons/public-api",
    "wix_url": "https://manage.wix.com/account/api-keys?referralInfo=sidebar",
}


class _Steps:
    def async_show_form(self, **kwargs: Any) -> Any:
        """Links gehören als Platzhalter in die Texte (hassfest erlaubt keine URLs in Übersetzungen)."""
        kwargs["description_placeholders"] = {**_LINKS, **(kwargs.get("description_placeholders") or {})}
        return super().async_show_form(**kwargs)

    """Gemeinsame Prüfungen der Seiten für Einrichtung und Einstellungen."""

    hass: HomeAssistant

    async def _validate(self, step: str, user_input: dict[str, Any], mail_mode: str) -> tuple[dict[str, Any], dict[str, str], dict[str, str]]:
        """Gibt (bereinigte Eingabe, Fehler, Platzhalter) zurück."""
        placeholders = {"detail": ""}
        data = _clean(step, user_input)
        errors: dict[str, str] = {}
        if step in ("user", "connections"):
            data, errors = await _check_wix(self.hass, data)
        elif step == "mail":
            if mail_mode != MAIL_OFF:
                errors, placeholders = await _check_mail(self.hass, {**user_input, **data})
            data.pop(CONF_SMTP_CHECK, None)
        return data, errors, placeholders


class WixLexwareConfigFlow(_Steps, ConfigFlow, domain=DOMAIN):
    """Einrichtung in mehreren Seiten: Verbindungen, Ablauf, Rechnung, Mail, Firma, Meldungen, Webhook."""
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    def _form(self, step: str, errors: dict[str, str] | None = None, current: dict[str, Any] | None = None,
              placeholders: dict[str, str] | None = None) -> ConfigFlowResult:
        schema = _schema(self.hass, step)
        if current:
            schema = self.add_suggested_values_to_schema(schema, current)
        return self.async_show_form(
            step_id=step, data_schema=schema, errors=errors or {},
            description_placeholders=placeholders or {"detail": ""})

    async def _page(self, step: str, user_input: dict[str, Any] | None, following: str) -> ConfigFlowResult:
        if user_input is None:
            return self._form(step)
        data, errors, placeholders = await self._validate(step, user_input, str(self._data.get(CONF_MAIL_MODE) or ""))
        if errors:
            return self._form(step, errors, user_input, placeholders)
        self._data.update(data)
        return await getattr(self, f"async_step_{following}")()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            key = user_input[CONF_API_KEY].strip()
            client = LexwareClient(async_get_clientsession(self.hass), key)
            try:
                await client.profile()
            except LexwareAuthError:
                errors["base"] = "invalid_auth"
            except LexwareError:
                errors["base"] = "cannot_connect"
            else:
                data, errors, _ = await self._validate("user", user_input, "")
            if not errors:
                self._data.update({**data, CONF_API_KEY: key, CONF_WEBHOOK_ID: webhook.async_generate_id(),
                                   CONF_SECRET: secrets.token_urlsafe(32)})
                return await self.async_step_workflow()
            return self._form("user", errors, user_input)
        return self._form("user")

    async def async_step_workflow(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._data.update(_clean("workflow", user_input))
            return await self.async_step_invoice()
        return self._form("workflow")

    async def async_step_invoice(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._data.update(_clean("invoice", user_input))
            return await self.async_step_mail() if self._data.get(CONF_MAIL_MODE) != MAIL_OFF else await self.async_step_company()
        return self._form("invoice")

    async def async_step_mail(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._page("mail", user_input, "company")

    async def async_step_company(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._data.update(_clean("company", user_input))
            return await self.async_step_notify()
        return self._form("company")

    async def async_step_notify(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None and not _fields("notify", self.hass):
            return self.async_create_entry(title="Wix → Lexware", data=self._data)  # kein Handy mit der Companion-App bekannt
        if user_input is not None:
            self._data.update(_clean("notify", user_input))
            return self.async_create_entry(title="Wix → Lexware", data=self._data)
        return self._form("notify")

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return WixLexwareOptionsFlow()


class WixLexwareOptionsFlow(_Steps, OptionsFlow):
    """Einstellungen als Menü: ein Bereich nach dem anderen, gespeichert wird beim Klick auf *Fertig*."""

    def __init__(self) -> None:
        self._values: dict[str, Any] | None = None
        self._new_key: str | None = None  # neuer Lexware-Schlüssel, gespeichert erst mit *Fertig*
        self._extra: dict[str, list[tuple[str, str]]] = {}  # Listen aus Lexware und Wix für die Auswahl
        self._articles: list[ArticleRef] = []  # Artikel aus Lexware samt Notiz, Grundlage der Vorschläge
        self._services: dict[str, Any] = {}  # Buchungsservices aus Wix (mit Dauer), nach Namen
        self._options: list[str] = []  # Optionen des Themenfelds im gewählten Formular
        self._topic_rows: list[TopicRow] = []
        self._topic_index = 0

    @property
    def _api_key(self) -> str:
        return self._new_key if self._new_key is not None else str(self.config_entry.data.get(CONF_API_KEY) or "")

    @_api_key.setter
    def _api_key(self, value: str) -> None:
        self._new_key = value

    @property
    def values(self) -> dict[str, Any]:
        if self._values is None:
            merged = {**self.config_entry.data, **self.config_entry.options}
            self._values = {k: v for k, v in merged.items() if k not in _NOT_OPTIONS}
            for obsolete in _OBSOLETE_OPTIONS:  # Felder früherer Versionen, die es nicht mehr gibt
                self._values.pop(obsolete, None)
            for key, default in TAX_NOTES.values():  # ältere Installationen: der bisher geltende Text bleibt sichtbar und erhalten
                self._values.setdefault(key, default)
        return self._values

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        menu = ["connections", "workflow", "invoice"]
        if self.values.get(CONF_MAIL_MODE, MAIL_APPROVE) != MAIL_OFF:
            menu.append("mail")
        menu.append("company")
        if _fields("notify", self.hass):
            menu.append("notify")
        menu += ["quotes", "quote_topics", "quote_rules", "calendar", "booking", "test", "cleanup", "finish"]
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def _edit(self, step: str, user_input: dict[str, Any] | None,
                    suggest: dict[str, Any] | None = None) -> ConfigFlowResult:
        article_keys = (*QUOTE_ARTICLE_KEYS.values(),)
        stored = {**(suggest or {}), **self.values}
        self._extra["current"] = [("forms", str(stored.get(CONF_QUOTE_FORM) or "")), ("travel", str(stored.get(CONF_QUOTE_TRAVEL) or "")),
                                  *(("articles", str(stored.get(key) or "")) for key in article_keys)]
        if step in ("mail", "quotes"):
            self._extra["files"] = await self.hass.async_add_executor_job(attachment_files, self.hass)
            self._extra["current"] += [("files", name) for key in (CONF_ATTACH_EVENTS, CONF_ATTACH_SHOP, CONF_ATTACH_QUOTES)
                                       for name in names_of(stored.get(key))]
        names = {str(key) for key in _fields(step, self.hass, self._extra)}
        if user_input is not None:
            data, errors, placeholders = await self._validate(
                step, user_input, str(self.values.get(CONF_MAIL_MODE, MAIL_APPROVE)))
            if not errors:
                for name in names - {CONF_SMTP_CHECK, CONF_API_KEY}:
                    if name in data:
                        self.values[name] = data[name]
                    else:
                        self.values.pop(name, None)
                        if name in self.config_entry.data:  # ein leeres Feld soll auch den Wert aus der Einrichtung überdecken
                            self.values[name] = ""
                return await self.async_step_init()
            return self.async_show_form(
                step_id=step, data_schema=self.add_suggested_values_to_schema(
                    _schema(self.hass, step, self._extra), {**(suggest or {}), **self.values, **user_input}),
                errors=errors, description_placeholders=placeholders)
        return self.async_show_form(
            step_id=step, data_schema=self.add_suggested_values_to_schema(
                _schema(self.hass, step, self._extra), {**(suggest or {}), **self.values}),
            description_placeholders={"detail": ""})

    async def async_step_connections(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="connections", data_schema=self.add_suggested_values_to_schema(
                    _schema(self.hass, "connections"), {**self.values, CONF_API_KEY: self._api_key}),
                description_placeholders={"detail": ""})
        key = str(user_input.get(CONF_API_KEY) or "").strip()
        errors: dict[str, str] = {}
        if key != self._api_key:  # geändert: erst bei Lexware prüfen
            try:
                await LexwareClient(async_get_clientsession(self.hass), key).profile()
            except LexwareAuthError:
                errors["base"] = "invalid_auth"
            except LexwareError:
                errors["base"] = "cannot_connect"
        rest = {k: v for k, v in user_input.items() if k != CONF_API_KEY}
        if not errors:
            result = await self._edit("connections", rest)
            if result.get("errors"):
                return self.async_show_form(
                    step_id="connections", data_schema=self.add_suggested_values_to_schema(
                        _schema(self.hass, "connections"), {**self.values, **user_input}),
                    errors=result["errors"], description_placeholders={"detail": ""})
            self._api_key = key
            return result
        return self.async_show_form(
            step_id="connections", data_schema=self.add_suggested_values_to_schema(
                _schema(self.hass, "connections"), {**self.values, **user_input}),
            errors=errors, description_placeholders={"detail": ""})

    async def async_step_workflow(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._edit("workflow", user_input)

    async def async_step_invoice(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._edit("invoice", user_input)

    async def async_step_mail(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._edit("mail", user_input)

    async def async_step_company(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._edit("company", user_input)

    async def async_step_notify(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._edit("notify", user_input)

    async def async_step_quotes(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            await self._load_lists()
        # Artikel für Handout, Kilometer und Spesen aus der Notiz (Zeile „Rolle: …“) vorschlagen; Gespeichertes gewinnt
        suggest = {QUOTE_ARTICLE_KEYS[role]: article_id for role, article_id in suggest_roles(self._articles).items()}
        return await self._edit("quotes", user_input, suggest)

    async def async_step_quote_rules(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._edit("quote_rules", user_input)

    async def _load_lists(self) -> None:
        """Artikel aus Lexware, Formulare, Buchungsservices und Themen aus Wix für die Auswahl. Fehler sind kein Drama:
        eigene Eingabe geht immer."""
        session = async_get_clientsession(self.hass)
        try:
            self._articles = await LexwareClient(session, self._api_key).list_articles()
            self._extra["articles"] = [
                (a.id, " – ".join(part for part in (a.number, f"{a.title} ({a.unit or 'Stück'})") if part)) for a in self._articles]
        except Exception:  # noqa: BLE001
            self._extra.setdefault("articles", [])
        key = str(self.values.get(CONF_WIX_API_KEY) or "")
        if not key:
            return
        wix = WixClient(session, key, str(self.values.get(CONF_WIX_SITE_ID) or ""))
        try:
            forms = await wix.list_forms()
            self._extra["forms"] = [(str(f["id"]), str(f.get("name") or f["id"])) for f in forms if f.get("id")]
            topics_key = field_map_from(str(self.values.get(CONF_QUOTE_FIELDS) or "")).get("topics", "")
            chosen = next((f for f in forms if str(f.get("id")) == str(self.values.get(CONF_QUOTE_FORM) or "")), None)
            self._options = form_options(chosen, topics_key) if chosen and topics_key else []
        except Exception:  # noqa: BLE001
            self._extra.setdefault("forms", [])
        try:
            self._services = dict(usable_services(await wix.list_services()))
            self._extra["services"] = [(name, name) for name in self._services]
        except Exception:  # noqa: BLE001
            self._extra.setdefault("services", [])

    async def async_step_quote_topics(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Je Thema des Formulars ein Buchungsservice und ein Artikel; vorbelegt aus den Notizen der Lexware-Artikel."""
        if user_input is not None:  # nur nach der Fehlermeldung unten
            return await self.async_step_init()
        await self._load_lists()
        if not self._options:
            return self.async_show_form(step_id="quote_topics", data_schema=vol.Schema({}), errors={"base": "no_topics"})
        self._topic_rows = suggest_rows(self._options, self._services, self._articles, rows_from(self.values.get(CONF_QUOTE_MAP)))
        self._topic_index = 0
        return await self.async_step_quote_topic()

    async def async_step_quote_topic(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            row = self._topic_rows[self._topic_index]
            row = TopicRow(row.topic, str(user_input.get("service") or "").strip(), str(user_input.get("article") or "").strip())
            stored = {norm_topic(r.topic): r for r in rows_from(self.values.get(CONF_QUOTE_MAP))}
            stored[norm_topic(row.topic)] = row
            self.values[CONF_QUOTE_MAP] = [r.dump() for r in stored.values()]
            self._topic_index += 1
            if self._topic_index >= len(self._topic_rows):
                return await self.async_step_init()
        row = self._topic_rows[self._topic_index]
        self._extra["current"] = [("services", row.service), ("articles", row.article)]
        return self.async_show_form(
            step_id="quote_topic",
            data_schema=self.add_suggested_values_to_schema(
                _schema(self.hass, "quote_topic", self._extra), {"service": row.service, "article": row.article}),
            description_placeholders={"topic": row.topic, "position": f"{self._topic_index + 1} / {len(self._topic_rows)}"})

    async def async_step_calendar(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._edit("calendar", user_input)

    async def async_step_booking(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._edit("booking", user_input)

    async def async_step_test(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._edit("test", user_input)

    async def async_step_cleanup(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._edit("cleanup", user_input)

    async def async_step_finish(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._new_key and self._new_key != self.config_entry.data.get(CONF_API_KEY):
            self.hass.config_entries.async_update_entry(
                self.config_entry, data={**self.config_entry.data, CONF_API_KEY: self._new_key})
        return self.async_create_entry(data=dict(self.values))
