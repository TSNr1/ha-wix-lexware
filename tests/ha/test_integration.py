"""Ende-zu-Ende-Test in einer echten Home-Assistant-Instanz. Lexware wird nachgestellt."""
import copy
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import re

import pytest
import voluptuous as vol
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from samples import BOOKING_PREPAYMENT, SHOP_PAYPAL  # noqa: E402

from custom_components.wix_lexware.const import DOMAIN  # noqa: E402

SECRET = "geheim-geheim-geheim"
WEBHOOK_ID = "wix-test-hook"
API = "https://api.lexware.io/v1"
PDF = b"%PDF-1.7 Rechnung"


def _entry(mode: str, start_date: str | None = None, **extra) -> MockConfigEntry:
    data = {"api_key": "key", "mode": mode, "payment_term_days": 14, "vatfree_when_zero": False,
            "webhook_id": WEBHOOK_ID, "secret": SECRET}
    if start_date:
        data["start_date"] = start_date
    return MockConfigEntry(domain=DOMAIN, data={**data, **extra})


def _customers(aioclient_mock, found=None):
    """Kundensuche in Lexware: ohne Treffer, neue Kunden bekommen die ID c-new."""
    aioclient_mock.get(f"{API}/contacts", json={"content": found or [], "last": True})
    aioclient_mock.post(f"{API}/contacts", json={"id": "c-new"})
    aioclient_mock.get(f"{API}/articles", json={"content": [], "last": True})
    aioclient_mock.post(f"{API}/articles", json={"id": "a-new"})


def _lexware(aioclient_mock):
    _customers(aioclient_mock)
    aioclient_mock.post(f"{API}/invoices?finalize=true", json={"id": "inv-1"})
    aioclient_mock.post(f"{API}/invoices", json={"id": "draft-1"})
    aioclient_mock.get(f"{API}/invoices/inv-1", json={"voucherNumber": "RE0001"})
    aioclient_mock.get(f"{API}/invoices/inv-1/file", content=PDF)


def _entity_id(hass, entry, key, platform="sensor"):
    """Entität über ihre feste ID suchen, denn der Anzeigename hängt von der Sprache ab."""
    from homeassistant.helpers import entity_registry as er

    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{entry.entry_id}_{key}")
    assert entity_id, key
    return entity_id


def _state(hass, entry, key, platform="sensor"):
    return hass.states.get(_entity_id(hass, entry, key, platform))


STORAGE = "wix_lexware.orders"


def _set_test_mode(hass_storage, on):
    hass_storage[STORAGE] = {"version": 1, "minor_version": 1, "key": STORAGE,
                             "data": {"orders": {}, "test_mode": on}}


async def _post(client, payload, secret=SECRET):
    headers = {"X-Webhook-Secret": secret} if secret is not None else {}
    return await client.post(f"/api/webhook/{WEBHOOK_ID}", json=payload, headers=headers)


@pytest.fixture(autouse=True)
def _live_by_default(hass_storage):
    """Die meisten Tests prüfen den echten Betrieb, also Testmodus aus."""
    _set_test_mode(hass_storage, False)


@pytest.fixture(autouse=True)
def _no_throttle(monkeypatch):
    monkeypatch.setattr("custom_components.wix_lexware.lexware_client.MIN_INTERVAL", 0)


async def _finish_setup(hass, result, **answers):
    """Geht die weiteren Seiten der Einrichtung durch: ohne Angabe mit den Vorgaben, Mailversand aus."""
    answers.setdefault("workflow", {"mail_mode": "off"})
    while result["type"] == "form":
        result = await hass.config_entries.flow.async_configure(result["flow_id"], answers.get(result["step_id"], {}))
    return result


async def test_config_flow_checks_key_and_walks_through_the_pages(hass, aioclient_mock):
    aioclient_mock.get(f"{API}/profile", status=401)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    form = {"api_key": "falsch", "start_date": "2026-12-08"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert result["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/profile", json={"companyName": "FIEOM"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**form, "api_key": "richtig"})
    assert result["step_id"] == "workflow"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"mode": "auto", "mail_mode": "off"})
    assert result["step_id"] == "invoice"  # keine Mailseite, wenn der Mailversand aus ist
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"payment_term_days": 10})
    assert result["step_id"] == "company"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"company_name": "FIEOM"})
    assert result["type"] == "create_entry"
    data = result["data"]
    assert (data["api_key"], data["start_date"], data["mode"], data["payment_term_days"], data["company_name"]) == (
        "richtig", "2026-12-08", "auto", 10, "FIEOM")
    assert data["webhook_id"] and data["secret"]
    # keine Steuerhinweise vorbelegt: leer gespeichert, damit der alte Standardtext nicht einspringt
    assert (data["tax_note_booking"], data["tax_note_events"], data["tax_note_shop"]) == ("", "", "")


async def test_start_date_defaults_to_today(hass, aioclient_mock):
    from homeassistant.util import dt as dt_util

    aioclient_mock.get(f"{API}/profile", json={})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"api_key": "k"})
    result = await _finish_setup(hass, result)
    assert result["data"]["start_date"] == dt_util.now().date().isoformat()


async def test_mail_page_checks_the_account_before_it_is_saved(hass, aioclient_mock, monkeypatch):
    aioclient_mock.get(f"{API}/profile", json={})
    answers = []

    def fake(host, port, security, user, password):
        answers.append((host, port, security, user, password))
        return ("smtp_auth", "Fehler 535") if password == "falsch" else None

    monkeypatch.setattr("custom_components.wix_lexware.config_flow.check_smtp", fake)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"api_key": "k"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"mail_mode": "approve"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "mail"
    mail = {"smtp_host": "smtp.example.org", "smtp_user": "info@example.org", "smtp_password": "falsch"}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})  # nichts eingetragen
    assert result["errors"] == {"smtp_host": "required_for_mail", "smtp_user": "required_for_mail", "smtp_password": "required_for_mail"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**mail, "mail_from": "kein-mail"})
    assert result["errors"] == {"mail_from": "invalid_email"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**mail, "smtp_security": "ssl"})
    assert result["errors"] == {"smtp_port": "port_mismatch"}  # SSL/TLS mit dem Port von STARTTLS
    result = await hass.config_entries.flow.async_configure(result["flow_id"], mail)
    assert result["errors"] == {"base": "smtp_auth"} and result["description_placeholders"]["detail"] == "Fehler 535"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**mail, "smtp_password": "ab cd ef"})  # Leerzeichen im App-Passwort zählen nicht
    assert result["step_id"] == "company" and answers[-1][4] == "abcdef"
    result = await _finish_setup(hass, result)
    assert result["data"]["smtp_host"] == "smtp.example.org" and "smtp_check" not in result["data"]


async def test_mail_account_check_can_be_switched_off(hass, aioclient_mock, monkeypatch):
    aioclient_mock.get(f"{API}/profile", json={})
    monkeypatch.setattr("custom_components.wix_lexware.config_flow.check_smtp",
                        lambda *a: pytest.fail("darf nicht geprüft werden"))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"api_key": "k"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"mail_mode": "auto"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "smtp_host": "h", "smtp_user": "u", "smtp_password": "p", "smtp_check": False})
    assert result["step_id"] == "company"


async def test_webhook_rejects_wrong_secret_and_bad_orders(hass, hass_client_no_auth, aioclient_mock):
    entry = _entry("approve")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    client = await hass_client_no_auth()

    assert (await _post(client, SHOP_PAYPAL, secret="falsch")).status == 401
    assert (await _post(client, SHOP_PAYPAL, secret=None)).status == 401
    broken = copy.deepcopy(SHOP_PAYPAL)
    broken["items"] = []
    response = await _post(client, broken)
    assert response.status == 422
    assert "Position" in (await response.json())["error"]
    assert aioclient_mock.call_count == 0


async def test_approval_flow_creates_invoice_and_pdf(hass, hass_client_no_auth, aioclient_mock):
    _lexware(aioclient_mock)
    entry = _entry("approve")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    client = await hass_client_no_auth()

    response = await _post(client, SHOP_PAYPAL)
    assert response.status == 200
    assert await response.json() == {"status": "pending_approval", "duplicate": False}
    assert aioclient_mock.call_count == 0
    assert _state(hass, entry, "pending_orders").state == "1"
    assert _state(hass, entry, "pending_orders").attributes["orders"] == ["shop:10001"]

    # Dieselbe Bestellung noch einmal: erkannt, nichts doppelt.
    assert await (await _post(client, SHOP_PAYPAL)).json() == {"status": "pending_approval", "duplicate": True}

    await hass.services.async_call(DOMAIN, "approve_order", {"order": "shop:10001"}, blocking=True)
    assert _state(hass, entry, "pending_orders").state == "0"
    assert _state(hass, entry, "last_invoice").state == "RE0001"
    invoice_calls = [c for c in aioclient_mock.mock_calls if c[0] == "POST" and "/invoices" in str(c[1])]
    assert len(invoice_calls) == 1
    body = invoice_calls[0][2]
    assert body["taxConditions"] == {"taxType": "gross"}
    assert body["lineItems"][0]["unitPrice"]["grossAmount"] == 11.9
    assert invoice_calls[0][1].query_string == "finalize=true"
    assert Path(hass.config.path("wix_lexware", "rechnungen", "RE0001.pdf")).read_bytes() == PDF


async def test_auto_mode_runs_in_background_and_failed_pdf_can_be_retried(hass, hass_client_no_auth, aioclient_mock):
    _customers(aioclient_mock)
    aioclient_mock.post(f"{API}/invoices?finalize=true", json={"id": "inv-1"})
    aioclient_mock.get(f"{API}/invoices/inv-1", json={"voucherNumber": "RE0001"})
    aioclient_mock.get(f"{API}/invoices/inv-1/file", status=500, text="kaputt")
    entry = _entry("auto")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    client = await hass_client_no_auth()

    assert (await _post(client, BOOKING_PREPAYMENT)).status == 200
    await hass.async_block_till_done(wait_background_tasks=True)
    errors = _state(hass, entry, "error_orders")
    assert errors.state == "1"
    assert "500" in errors.attributes["orders"]["booking:b-77"]

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/invoices/inv-1/file", content=PDF)
    await hass.services.async_call(DOMAIN, "retry_order", {"order": "booking:b-77"}, blocking=True)
    assert _state(hass, entry, "error_orders").state == "0"
    assert [c for c in aioclient_mock.mock_calls if c[0] == "POST" and "/invoices" in str(c[1])] == []  # keine zweite Rechnung


async def test_test_mode_creates_only_a_draft_and_ignores_start_date(hass, hass_client_no_auth, aioclient_mock, hass_storage):
    _set_test_mode(hass_storage, True)
    _lexware(aioclient_mock)
    entry = _entry("approve", start_date="2026-12-08")  # SHOP_PAYPAL ist vom 7.12., dazu Freigabe-Ablauf
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert _state(hass, entry, "test_mode", "switch").state == "on"
    client = await hass_client_no_auth()
    await _post(client, SHOP_PAYPAL)
    await hass.async_block_till_done(wait_background_tasks=True)
    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST" and "/invoices" in str(c[1])]
    assert len(posts) == 1 and "finalize" not in str(posts[0][1])  # Entwurf
    assert [c for c in aioclient_mock.mock_calls if c[0] == "GET" and "/invoices" in str(c[1])] == []  # keine Nummer, kein PDF


async def test_test_period_skips_orders_outside_it(hass, hass_client_no_auth, aioclient_mock, hass_storage):
    _set_test_mode(hass_storage, True)
    _lexware(aioclient_mock)
    entry = _entry("auto", test_from="2026-12-08")  # SHOP_PAYPAL ist vom 7.12.
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    client = await hass_client_no_auth()
    assert (await (await _post(client, SHOP_PAYPAL)).json())["status"] == "skipped"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [c for c in aioclient_mock.mock_calls if c[0] == "POST" and "/invoices" in str(c[1])] == []


async def test_test_mode_is_on_by_default(hass, hass_storage, aioclient_mock):
    hass_storage.pop(STORAGE, None)  # frische Installation
    entry = _entry("auto")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert _state(hass, entry, "test_mode", "switch").state == "on"


async def test_switching_test_mode_off_goes_live_and_forgets_test_orders(hass, hass_client_no_auth, aioclient_mock, hass_storage):
    _set_test_mode(hass_storage, True)
    _lexware(aioclient_mock)
    entry = _entry("auto")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    client = await hass_client_no_auth()
    await _post(client, SHOP_PAYPAL)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass_storage[STORAGE]["data"]["orders"]["shop:10001"]["test"] is True

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": _entity_id(hass, entry, "test_mode", "switch")}, blocking=True)
    assert _state(hass, entry, "test_mode", "switch").state == "off"
    assert hass_storage[STORAGE]["data"]["orders"] == {}
    assert hass_storage[STORAGE]["data"]["test_mode"] is False

    aioclient_mock.clear_requests()
    _lexware(aioclient_mock)
    assert (await (await _post(client, SHOP_PAYPAL)).json())["duplicate"] is False
    await hass.async_block_till_done(wait_background_tasks=True)
    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST" and "/invoices" in str(c[1])]
    assert len(posts) == 1 and "finalize=true" in str(posts[0][1])


async def test_orders_before_the_start_date_are_ignored(hass, hass_client_no_auth, aioclient_mock):
    _lexware(aioclient_mock)
    entry = _entry("auto", start_date="2026-12-08")  # SHOP_PAYPAL ist vom 7.12.
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    client = await hass_client_no_auth()

    response = await _post(client, SHOP_PAYPAL)
    assert response.status == 200  # 200, damit Wix die Meldung nicht wiederholt
    assert await response.json() == {"status": "skipped", "duplicate": False}
    assert await (await _post(client, SHOP_PAYPAL)).json() == {"status": "skipped", "duplicate": True}
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 0
    assert _state(hass, entry, "pending_orders").state == "0"
    assert _state(hass, entry, "error_orders").state == "0"

    # Eine Bestellung ab dem Startdatum läuft normal durch.
    newer = copy.deepcopy(SHOP_PAYPAL)
    newer.update(order_id="10002", created="2026-12-08T09:00:00+01:00")
    assert (await (await _post(client, newer)).json())["status"] in ("received", "working", "invoiced")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len([c for c in aioclient_mock.mock_calls if c[0] == "POST" and "/invoices" in str(c[1])]) == 1


async def test_services_report_unknown_orders(hass, aioclient_mock):
    from homeassistant.exceptions import ServiceValidationError

    entry = _entry("approve")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "approve_order", {"order": "shop:gibt-es-nicht"}, blocking=True)


WIX = "https://www.wixapis.com"


async def test_config_flow_checks_wix_key_and_finds_the_site(hass, aioclient_mock):
    aioclient_mock.get(f"{API}/profile", json={})
    aioclient_mock.post(f"{WIX}/site-list/v2/sites/query", json={"sites": [{"id": "site-1", "name": "FIEOM"}]})
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json={"orders": [], "metadata": {"hasNext": False}})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"api_key": "k", "wix_api_key": "wix-key"})
    assert result["step_id"] == "workflow"
    result = await _finish_setup(hass, result)
    assert (result["data"]["wix_api_key"], result["data"]["wix_site_id"]) == ("wix-key", "site-1")
    # Der Schlüssel geht nur als Authorization-Kopf an Wix, die Website als eigener Kopf.
    search = [c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/orders/search")][0]
    assert search[3]["Authorization"] == "wix-key" and search[3]["wix-site-id"] == "site-1"
    assert not [c for c in aioclient_mock.mock_calls if "site-properties" in str(c[1])]  # keine Zusatzberechtigung nötig


async def test_config_flow_rejects_bad_wix_key_and_several_sites(hass, aioclient_mock):
    aioclient_mock.get(f"{API}/profile", json={})
    aioclient_mock.post(f"{WIX}/site-list/v2/sites/query", status=403)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    form = {"api_key": "k", "wix_api_key": "x"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert result["errors"] == {"base": "invalid_wix_auth"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/profile", json={})
    aioclient_mock.post(f"{WIX}/site-list/v2/sites/query", json={"sites": [{"id": "a"}, {"id": "b"}]})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert result["errors"] == {"base": "wix_site_unknown"}


async def test_fetch_wix_orders_service_sends_the_period_and_site(hass, aioclient_mock):
    first = {"orders": [{"number": "1"}, {"number": "2"}],
             "metadata": {"hasNext": True, "cursors": {"next": "CUR"}}}
    second = {"orders": [{"number": "3"}], "metadata": {"hasNext": False}}
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json=first)
    await hass.config.async_set_time_zone("Europe/Berlin")
    entry = _entry("auto", wix_api_key="wix-key", wix_site_id="site-1")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)

    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json=first)
    result = await hass.services.async_call(
        DOMAIN, "fetch_wix_orders", {"since": "2026-11-15", "until": "2026-12-07", "limit": 2},
        blocking=True, return_response=True)
    assert result["count"] == 2
    call = aioclient_mock.mock_calls[0]
    body = call[2]["search"]
    assert body["filter"]["$and"][0]["purchasedDate"]["$gte"] == "2026-11-14T23:00:00Z"  # Mitternacht Berlin
    assert body["filter"]["$and"][1]["purchasedDate"]["$lt"] == "2026-12-07T23:00:00Z"   # Tag nach "bis"
    assert call[3]["wix-site-id"] == "site-1"


async def test_fetch_wix_orders_needs_a_key(hass, aioclient_mock):
    from homeassistant.exceptions import ServiceValidationError

    entry = _entry("auto")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "fetch_wix_orders", {"since": "2026-11-15"}, blocking=True, return_response=True)


async def test_config_flow_with_site_id_accepts_key_that_may_read_orders(hass, aioclient_mock):
    aioclient_mock.get(f"{API}/profile", json={})
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json={"orders": [], "metadata": {"hasNext": False}})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "api_key": "k", "wix_api_key": "wix-key", "wix_site_id": "site-9"})
    assert result["step_id"] == "workflow"  # kein Aufruf der Websiteliste, keine Website-Eigenschaften
    assert not [c for c in aioclient_mock.mock_calls if "site-list" in str(c[1]) or "site-properties" in str(c[1])]


async def test_fetch_wix_orders_without_end_date_sends_a_single_condition(hass, aioclient_mock):
    """Wix lehnt $and mit nur einer Bedingung ab (400), also darf es dann kein $and geben."""
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json={"orders": [{"number": "1"}], "metadata": {"hasNext": False}})
    entry = _entry("auto", wix_api_key="wix-key", wix_site_id="site-1")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json={"orders": [{"number": "1"}], "metadata": {"hasNext": False}})
    await hass.services.async_call(DOMAIN, "fetch_wix_orders", {"since": "2026-11-15"}, blocking=True, return_response=True)
    search = aioclient_mock.mock_calls[0][2]["search"]
    assert "$and" not in search["filter"] and "purchasedDate" in search["filter"]


async def test_fetch_wix_orders_events_stops_at_the_start_date(hass, aioclient_mock):
    entry = _entry("auto", wix_api_key="wix-key", wix_site_id="site-1")
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json={"orders": [], "metadata": {"hasNext": False}})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.config.async_set_time_zone("Europe/Berlin")
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{WIX}/events/v1/orders", json={"orders": [
        {"orderNumber": "C", "created": "2026-12-05T10:00:00Z"},
        {"orderNumber": "B", "created": "2026-11-27T10:00:00Z"},
        {"orderNumber": "A", "created": "2026-11-20T10:00:00Z"},
    ]})
    result = await hass.services.async_call(
        DOMAIN, "fetch_wix_orders", {"since": "2026-11-26", "source": "events", "limit": 10},
        blocking=True, return_response=True)
    assert [o["orderNumber"] for o in result["orders"]] == ["B", "C"]  # älteste zuerst, A liegt vor dem Start
    assert len(aioclient_mock.mock_calls) == 1


EVENT_ORDERS = {"orders": [
    {"orderNumber": "OK1", "eventId": "ev1", "created": "2026-12-01T11:00:00Z", "firstName": "Erika", "lastName": "Muster",
     "email": "erika@example.org", "status": "PAID", "method": "payPal", "totalPrice": {"amount": "460.00"},
     "tickets": [{"guestDetails": {"form": {"inputValues": [
         {"inputName": "address", "value": "", "values": ["Musterweg 1", "Teststadt", "Bayern", "Deutschland", "80331"]}]}}}],
     "invoice": {"items": [{"name": "Early Bird", "quantity": 1, "price": {"amount": "460.00"}}], "grandTotal": {"amount": "460.00"}}},
    {"orderNumber": "GONE", "eventId": "ev1", "created": "2026-12-02T11:00:00Z", "status": "CANCELED", "method": "",
     "totalPrice": {"amount": "480.00"}, "invoice": {"items": [{"name": "x", "price": {"amount": "480.00"}}]}},
]}
EVENT = {"event": {"title": "KGG Beispielstadt", "dateAndTimeSettings": {
    "startDate": "2027-01-14T08:00:00Z", "endDate": "2027-01-17T16:00:00Z", "timeZoneId": "Europe/Berlin"}}}


async def test_import_wix_orders_in_test_mode_creates_only_drafts_and_skips_canceled(hass, aioclient_mock, hass_storage):
    _set_test_mode(hass_storage, True)
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json={"orders": [], "metadata": {"hasNext": False}})
    entry = _entry("auto", wix_api_key="wix-key", wix_site_id="site-1")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.config.async_set_time_zone("Europe/Berlin")
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{WIX}/events/v1/orders", json=EVENT_ORDERS)
    aioclient_mock.get(f"{WIX}/events/v3/events/ev1", json=EVENT)
    aioclient_mock.post(f"{API}/invoices", json={"id": "inv-1"})
    _customers(aioclient_mock)

    result = await hass.services.async_call(DOMAIN, "import_wix_orders", {"since": "2026-11-26", "source": "events"}, blocking=True, return_response=True)
    await hass.async_block_till_done()

    assert result["test_mode"] is True and result["count"] == 2
    assert [o["result"] for o in result["orders"]] == ["angenommen", "übersprungen: Status CANCELED"]
    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST" and str(c[1]).endswith("/invoices")]
    assert len(posts) == 1 and "finalize" not in str(posts[0][1])
    line = posts[0][2]["lineItems"][0]
    assert line["name"] == "KGG Beispielstadt" and "14.01.2027" in line["description"]
    assert line["type"] == "custom"  # im Testmodus entstehen keine Artikel
    assert not [c for c in aioclient_mock.mock_calls if c[0] == "POST" and str(c[1]).endswith("/articles")]
    assert posts[0][2]["shippingConditions"]["shippingType"] == "service"

    again = await hass.services.async_call(DOMAIN, "import_wix_orders", {"since": "2026-11-26", "source": "events"}, blocking=True, return_response=True)
    assert again["orders"][0]["result"] == "schon bekannt"
    await hass.async_block_till_done()
    assert len([c for c in aioclient_mock.mock_calls if c[0] == "POST" and str(c[1]).endswith("/invoices")]) == 1


async def test_fetch_summary_hides_personal_data(hass, aioclient_mock):
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json={"orders": [], "metadata": {"hasNext": False}})
    entry = _entry("auto", wix_api_key="wix-key", wix_site_id="site-1")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.config.async_set_time_zone("Europe/Berlin")
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{WIX}/events/v1/orders", json=EVENT_ORDERS)
    result = await hass.services.async_call(
        DOMAIN, "fetch_wix_orders", {"since": "2026-11-26", "source": "events", "summary": True, "limit": 5},
        blocking=True, return_response=True)
    assert result["orders"][0] == {"source": "events", "number": "OK1", "created": "2026-12-01T11:00:00Z",
                                   "status": "PAID", "method": "payPal", "total": "460.00", "items": ["Early Bird"]}


async def test_existing_lexware_customer_is_used_instead_of_a_new_one(hass, hass_client_no_auth, aioclient_mock):
    known = {"id": "c-known", "roles": {"customer": {}}, "person": {"lastName": "Muster"},
             "emailAddresses": {"business": ["Erika.Muster@Example.org"]},
             "addresses": {"billing": [{"street": "Hauptstr. 1", "zip": "31860", "city": "Emmerthal"}]}}
    aioclient_mock.post(f"{API}/invoices?finalize=true", json={"id": "inv-1"})
    aioclient_mock.get(f"{API}/invoices/inv-1", json={"voucherNumber": "RE0001"})
    aioclient_mock.get(f"{API}/invoices/inv-1/file", content=PDF)
    _customers(aioclient_mock, found=[known])
    entry = _entry("auto")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    client = await hass_client_no_auth()
    sample = {**SHOP_PAYPAL, "customer": {**SHOP_PAYPAL["customer"], "email": "erika.muster@example.org"}}
    await _post(client, sample)
    await hass.async_block_till_done(wait_background_tasks=True)
    lookup = next(c for c in aioclient_mock.mock_calls if c[0] == "GET" and str(c[1]).startswith(f"{API}/contacts"))
    assert lookup[1].query["customer"] == "true" and lookup[1].query["email"] == "erika.muster@example.org"
    assert not [c for c in aioclient_mock.mock_calls if c[0] == "POST" and str(c[1]).endswith("/contacts")]
    invoice = next(c for c in aioclient_mock.mock_calls if c[0] == "POST" and "/invoices" in str(c[1]))
    assert invoice[2]["address"] == {"contactId": "c-known"}


SHOP_ORDER = {
    "id": "o-1", "number": "10182", "purchasedDate": "2026-12-01T07:32:45.421Z", "status": "APPROVED", "paymentStatus": "PAID",
    "lineItems": [{"productName": {"original": "THEORG DokuAssistent Basis Paket"},
                   "catalogReference": {"appId": "215238eb-22a5-4c36-9e7b-e7c08025e04e",
                                        "options": {"options": {"Mitarbeiterzahl": "1-5"}}},
                   "quantity": 1, "price": {"amount": "549.00"}, "priceBeforeDiscounts": {"amount": "549.00"},
                   "physicalProperties": {"sku": ""}, "taxInfo": {"taxAmount": {"amount": "0"}, "taxRate": "0"}}],
    "buyerInfo": {"email": "erika@example.org"},
    "billingInfo": {"address": {"country": "DE", "city": "Springe", "postalCode": "31832",
                                "streetAddress": {"number": "1", "name": "Musterstraße"}},
                    "contactDetails": {"firstName": "Erika", "lastName": "Muster"}},
    "shippingInfo": {"title": "Kostenloser Versand", "cost": {"price": {"amount": "0.00"}}},
    "priceSummary": {"total": {"amount": "549.00"}, "discount": {"amount": "0.00"}},
}
OTHER_ORDER = {"id": "o-2", "number": "77", "purchasedDate": "2026-12-01T08:00:00Z",
               "lineItems": [{"catalogReference": {"appId": "140603ad-af8d-84a5-2c80-a0f60cb47351"}}]}


async def test_import_shop_orders_in_test_mode_creates_a_draft_and_skips_other_apps(hass, aioclient_mock, hass_storage):
    _set_test_mode(hass_storage, True)
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json={"orders": [], "metadata": {"hasNext": False}})
    entry = _entry("auto", wix_api_key="wix-key", wix_site_id="site-1")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.config.async_set_time_zone("Europe/Berlin")
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json={"orders": [SHOP_ORDER, OTHER_ORDER], "metadata": {"hasNext": False}})
    aioclient_mock.post(f"{WIX}/ecom/v1/payments/list-by-ids", json={"orderTransactions": [
        {"orderId": "o-1", "payments": [{"regularPaymentDetails": {"paymentMethod": "PayPal"}}]}]})
    aioclient_mock.post(f"{API}/invoices", json={"id": "inv-1"})
    _customers(aioclient_mock)

    result = await hass.services.async_call(DOMAIN, "import_wix_orders", {"since": "2026-11-26", "source": "shop"}, blocking=True, return_response=True)
    await hass.async_block_till_done()

    assert result["count"] == 1 and result["orders"][0]["order"] == "10182"
    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST" and str(c[1]).endswith("/invoices")]
    assert len(posts) == 1 and "finalize" not in str(posts[0][1])
    assert posts[0][2]["lineItems"][0]["name"] == "THEORG DokuAssistent Basis Paket"
    ids = [c[2]["orderIds"] for c in aioclient_mock.mock_calls if str(c[1]).endswith("/payments/list-by-ids")]
    assert ids == [["o-1"]]


async def test_client_reads_article_and_updates_its_price(hass, aioclient_mock):
    from homeassistant.helpers.aiohttp_client import async_get_clientsession
    from custom_components.wix_lexware.lexware_client import LexwareClient

    article = {"id": "a-1", "type": "PRODUCT", "title": "TODAB0150 - Basis", "description": "Basis Paket",
               "articleNumber": "TODAB0150", "version": 3, "organizationId": "org", "createdDate": "x", "updatedDate": "y",
               "price": {"leadingPrice": "NET", "netPrice": 449.0, "grossPrice": 449.0, "taxRate": 0}}
    aioclient_mock.get(f"{API}/articles", json={"content": [article, dict(article, id="a-2", articleNumber="ANDERS")]})
    aioclient_mock.get(f"{API}/articles/a-1", json=article)
    aioclient_mock.put(f"{API}/articles/a-1", json={})
    client = LexwareClient(async_get_clientsession(hass), "key")

    ref = await client.find_article("TODAB0150")
    assert (ref.id, ref.type, ref.title, ref.price) == ("a-1", "PRODUCT", "TODAB0150 - Basis", 449.0)
    assert await client.find_article("NIX") is None
    assert (await client.find_article(" todab0150 ")).id == "a-1"  # Rand und Schreibweise zählen nicht

    await client.update_article_price("a-1", 499.0, True)
    put = [c for c in aioclient_mock.mock_calls if c[0] == "PUT"][0]
    assert put[2]["price"]["netPrice"] == 499.0 and put[2]["version"] == 3
    assert "id" not in put[2] and "organizationId" not in put[2]


async def test_find_article_scans_list_when_filter_finds_nothing(hass, aioclient_mock):
    """Lexware filtert exakt: Ein Leerzeichen hinter der Nummer in Lexware darf die Verknüpfung nicht verhindern."""
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    from custom_components.wix_lexware.lexware_client import LexwareClient

    article = {"id": "a-9", "type": "PRODUCT", "title": "Set", "articleNumber": "TOKLSet0150 ",
               "price": {"netPrice": 299.99}}
    aioclient_mock.get(f"{API}/articles", json={"content": [article], "totalPages": 1})
    client = LexwareClient(async_get_clientsession(hass), "key")
    assert (await client.find_article("TOKLSet0150")).id == "a-9"


async def _setup_with_wix(hass, aioclient_mock, **extra):
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json={"orders": [], "metadata": {"hasNext": False}})
    entry = _entry("auto", wix_api_key="wix-key", wix_site_id="site-1", **extra)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.config.async_set_time_zone("Europe/Berlin")
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json={"orders": [SHOP_ORDER, OTHER_ORDER], "metadata": {"hasNext": False}})
    aioclient_mock.post(f"{WIX}/ecom/v1/payments/list-by-ids", json={"orderTransactions": [
        {"orderId": "o-1", "payments": [{"regularPaymentDetails": {"paymentMethod": "PayPal"}}]}]})
    aioclient_mock.post(f"{API}/invoices", json={"id": "inv-1"})
    _customers(aioclient_mock)
    return entry


async def test_fetch_buttons_pull_only_their_source(hass, aioclient_mock, hass_storage):
    _set_test_mode(hass_storage, True)
    entry = await _setup_with_wix(hass, aioclient_mock, test_from="2026-11-26")
    shop = _entity_id(hass, entry, "fetch_shop", "button")
    await hass.services.async_call("button", "press", {"entity_id": shop}, blocking=True)
    await hass.async_block_till_done()

    searches = [c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/ecom/v1/orders/search")]
    assert len(searches) == 1
    assert not [c for c in aioclient_mock.mock_calls if "/events/v1/orders" in str(c[1])]
    assert entry.runtime_data.ledger.entries["shop:10182"].test  # Testmodus: nur Entwurf
    assert entry.runtime_data.last_fetch_at is not None


async def test_fetching_quote_requests_also_syncs_the_quotes_with_lexware(hass, aioclient_mock, hass_storage):
    _set_test_mode(hass_storage, True)
    entry = await _setup_with_wix(hass, aioclient_mock, test_from="2026-11-26")
    manager = entry.runtime_data
    with patch.object(manager, "async_import_quotes", AsyncMock(return_value=[])), \
            patch.object(manager.quotes, "sync", AsyncMock(return_value=[])) as sync:
        await manager.async_fetch("quotes")
        assert sync.await_count == 1
        await manager.async_fetch("shop")  # Shop und Tickets lassen die Angebote in Ruhe
        assert sync.await_count == 1


async def test_auto_fetch_switch_polls_and_can_be_turned_off(hass, aioclient_mock, hass_storage):
    _set_test_mode(hass_storage, True)
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    aioclient_mock.get(f"{WIX}/events/v1/orders", json={"orders": [], "hasNext": False})
    entry = await _setup_with_wix(hass, aioclient_mock, test_from="2026-11-26", poll_minutes=10)
    aioclient_mock.get(f"{WIX}/events/v1/orders", json={"orders": [], "hasNext": False})
    switch = _entity_id(hass, entry, "auto_fetch", "switch")
    assert hass.states.get(switch).state == "off"

    await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == "on" and entry.runtime_data.auto_fetch
    calls = len([c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/ecom/v1/orders/search")])
    assert calls == 1  # sofort ein erster Abruf

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=11))
    await hass.async_block_till_done()
    assert len([c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/ecom/v1/orders/search")]) == 2

    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=30))
    await hass.async_block_till_done()
    assert len([c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/ecom/v1/orders/search")]) == 2


async def test_auto_fetch_needs_a_wix_key(hass, aioclient_mock):
    from homeassistant.exceptions import HomeAssistantError

    _lexware(aioclient_mock)
    entry = _entry("auto")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    switch = _entity_id(hass, entry, "auto_fetch", "switch")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    assert hass.states.get(switch).state == "off"


async def test_live_fetch_window_starts_at_last_fetch_with_overlap(hass, aioclient_mock, hass_storage):
    from datetime import date

    _set_test_mode(hass_storage, False)
    hass_storage[STORAGE]["data"]["last_fetch"] = {"shop": "2026-12-05", "events": "2026-12-05"}
    hass_storage[STORAGE]["data"]["start_date_applied"] = "2026-12-01"
    entry = await _setup_with_wix(hass, aioclient_mock, start_date="2026-12-01")
    since, until = entry.runtime_data.fetch_window("shop")
    assert since.date() == date(2026, 12, 2) and until is None  # 3 Tage zurück
    entry.runtime_data.last_fetch["shop"] = "2026-12-02"
    assert entry.runtime_data.fetch_window("shop")[0].date() == date(2026, 12, 1)  # nie vor dem Startdatum


async def test_auto_fetch_state_survives_a_restart(hass, aioclient_mock, hass_storage):
    _set_test_mode(hass_storage, True)
    hass_storage[STORAGE]["data"]["auto_fetch"] = True
    entry = await _setup_with_wix(hass, aioclient_mock)
    assert entry.runtime_data.auto_fetch


async def test_moving_the_start_date_earlier_checks_skipped_orders_again(hass, aioclient_mock, hass_storage):
    _set_test_mode(hass_storage, False)
    data = hass_storage[STORAGE]["data"]
    data["start_date_applied"] = "2026-12-05"
    data["last_fetch"] = {"shop": "2026-12-07", "events": "2026-12-07"}
    data["orders"] = {
        "events:AAAA": {"key": "events:AAAA", "order": {}, "state": "skipped", "error": "vor dem Startdatum"},
        "events:BBBB": {"key": "events:BBBB", "order": {}, "state": "draft", "invoice_id": "d-1"},
        "events:TEST": {"key": "events:TEST", "order": {}, "state": "skipped", "test": True}}
    entry = await _setup_with_wix(hass, aioclient_mock, start_date="2026-12-01")
    manager = entry.runtime_data
    assert set(manager.ledger.entries) == {"events:BBBB", "events:TEST"}  # ausgelassene Bestellung wird neu geprüft
    assert manager.last_fetch == {"shop": "2026-12-01", "events": "2026-12-01"}
    assert hass_storage[STORAGE]["data"]["start_date_applied"] == "2026-12-01"


async def test_a_later_start_date_keeps_everything(hass, aioclient_mock, hass_storage):
    _set_test_mode(hass_storage, False)
    data = hass_storage[STORAGE]["data"]
    data["start_date_applied"] = "2026-12-01"
    data["last_fetch"] = {"shop": "2026-12-07"}
    data["orders"] = {"events:AAAA": {"key": "events:AAAA", "order": {}, "state": "skipped", "error": "x"}}
    entry = await _setup_with_wix(hass, aioclient_mock, start_date="2026-12-05")
    assert set(entry.runtime_data.ledger.entries) == {"events:AAAA"}
    assert entry.runtime_data.last_fetch == {"shop": "2026-12-07"}
    assert hass_storage[STORAGE]["data"]["start_date_applied"] == "2026-12-05"


async def test_moving_the_start_date_earlier_also_resets_the_fetch_window_without_skipped_orders(hass, aioclient_mock, hass_storage):
    _set_test_mode(hass_storage, False)
    data = hass_storage[STORAGE]["data"]
    data["start_date_applied"] = "2026-12-05"
    data["last_fetch"] = {"shop": "2026-12-07", "events": "2026-12-07"}
    entry = await _setup_with_wix(hass, aioclient_mock, start_date="2026-12-01")
    manager = entry.runtime_data
    assert manager.last_fetch == {"shop": "2026-12-01", "events": "2026-12-01"}
    since, _ = manager.fetch_window("events")
    assert since.date().isoformat() == "2026-12-01"


# --- Zahlung in Lexware → Bestellung in Wix als bezahlt markieren -------------------------------------------------

LEXWARE_HOOK = f"/api/webhook/{WEBHOOK_ID}_lexware"
WIX = "https://www.wixapis.com"


def _unpaid_invoice(hass_storage, key="events:A-1", wix=None):
    wix = wix if wix is not None else {"event_id": "ev-1", "order_number": "A-1"}
    hass_storage[STORAGE] = {"version": 1, "minor_version": 1, "key": STORAGE, "data": {"test_mode": False, "orders": {
        key: {"key": key, "state": "invoiced", "invoice_id": "inv-1", "invoice_number": "RE0001",
              "order": {"payment": {"method": "prepayment", "status": "unpaid"},
                        "customer": {"name": "Max Muster"}, "wix": wix}}}}}


def _stored_entry(hass_storage, key="events:A-1"):
    return hass_storage[STORAGE]["data"]["orders"][key]


async def test_lexware_payment_marks_the_wix_order_paid_automatically(hass, hass_client_no_auth, aioclient_mock, hass_storage):
    _unpaid_invoice(hass_storage)
    aioclient_mock.get(f"{API}/payments/inv-1", json={"paymentStatus": "balanced", "openAmount": 0})
    aioclient_mock.post(f"{WIX}/events/v1/events/ev-1/orders/confirm", json={"orders": []})
    entry = _entry("auto", wix_api_key="wix", wix_site_id="site", paid_sync="auto")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    client = await hass_client_no_auth()

    head = await client.head(LEXWARE_HOOK)
    assert head.status == 200  # so prüft Lexware beim Anlegen das Zertifikat
    response = await client.post(LEXWARE_HOOK, json={"eventType": "payment.changed", "resourceId": "inv-1"})
    assert response.status == 200
    await hass.async_block_till_done()

    posted = [c for c in aioclient_mock.mock_calls if c[0] == "POST" and str(c[1]).endswith("/orders/confirm")]
    assert len(posted) == 1 and posted[0][2] == {"orderNumber": ["A-1"]}
    assert _stored_entry(hass_storage)["paid_state"] == "done"


async def test_lexware_payment_waits_for_confirmation_in_approve_mode(hass, hass_client_no_auth, aioclient_mock, hass_storage):
    _unpaid_invoice(hass_storage, key="shop:10001", wix={"order_id": "o-1"})
    aioclient_mock.get(f"{API}/payments/inv-1", json={"paymentStatus": "balanced", "openAmount": 0})
    aioclient_mock.post(f"{WIX}/ecom/v1/payments/list-by-ids", json={"orderTransactions": [
        {"orderId": "o-1", "payments": [{"id": "p-1", "regularPaymentDetails": {"status": "PENDING"}}]}]})
    aioclient_mock.post(f"{WIX}/ecom/v1/payments/p-1/orders/o-1/update-payment-transaction-status", json={})
    entry = _entry("auto", wix_api_key="wix", wix_site_id="site", paid_sync="approve")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    client = await hass_client_no_auth()

    await client.post(LEXWARE_HOOK, json={"resourceId": "inv-1"})
    await hass.async_block_till_done()
    assert _stored_entry(hass_storage, "shop:10001")["paid_state"] == "waiting"
    assert not [c for c in aioclient_mock.mock_calls if "update-payment-transaction-status" in str(c[1])]

    await hass.services.async_call(DOMAIN, "confirm_payment", {"order": "shop:10001"}, blocking=True)
    updates = [c for c in aioclient_mock.mock_calls if "update-payment-transaction-status" in str(c[1])]
    assert len(updates) == 1 and updates[0][2] == {"status": "APPROVED"}
    assert _stored_entry(hass_storage, "shop:10001")["paid_state"] == "done"


async def test_payment_is_ignored_when_reporting_is_off(hass, hass_client_no_auth, aioclient_mock, hass_storage):
    _unpaid_invoice(hass_storage)
    aioclient_mock.get(f"{API}/payments/inv-1", json={"paymentStatus": "balanced", "openAmount": 0})
    entry = _entry("auto", wix_api_key="wix", wix_site_id="site", paid_sync="off")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    client = await hass_client_no_auth()

    await client.post(LEXWARE_HOOK, json={"resourceId": "inv-1"})
    await hass.async_block_till_done()
    assert _stored_entry(hass_storage).get("paid_state", "") == ""
    assert not [c for c in aioclient_mock.mock_calls if "/payments/inv-1" in str(c[1])]


async def test_subscription_to_payment_events_is_created_once(hass, aioclient_mock, hass_storage):
    hass.config.external_url = "https://ha.example.org"
    hass_storage[STORAGE] = {"version": 1, "minor_version": 1, "key": STORAGE, "data": {"orders": {}, "test_mode": False}}
    aioclient_mock.get(f"{API}/event-subscriptions", json={"content": []})
    aioclient_mock.post(f"{API}/event-subscriptions", json={"id": "sub-1"})
    entry = _entry("auto", wix_api_key="wix", wix_site_id="site", paid_sync="approve")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST" and str(c[1]).endswith("/event-subscriptions")]
    assert len(posts) == 1
    assert posts[0][2] == {"eventType": "payment.changed",
                           "callbackUrl": f"https://ha.example.org/api/webhook/{WEBHOOK_ID}_lexware"}


def _invoice_with_pdf(hass_storage, tmp_path, key="events:A-1", test=False):
    pdf = tmp_path / "RE0001.pdf"
    pdf.write_bytes(PDF)
    hass_storage[STORAGE] = {"version": 1, "minor_version": 1, "key": STORAGE, "data": {"test_mode": False, "orders": {
        key: {"key": key, "state": "invoiced", "invoice_id": "inv-1", "invoice_number": "RE0001", "pdf_path": str(pdf),
              "test": test, "order": {"customer": {"name": "Max Muster", "email": "max@example.org"}}}}}}


async def test_invoice_mail_is_sent_through_the_configured_server(hass, aioclient_mock, hass_storage, tmp_path):
    aioclient_mock.get(f"{API}/invoices/inv-1/file", content=PDF)
    _invoice_with_pdf(hass_storage, tmp_path)
    entry = _entry("auto", mail_mode="approve", smtp_host="smtp.example.org", smtp_port=587, smtp_security="starttls",
                   smtp_user="info@fieom.de", smtp_password="geheim", mail_bcc="info@fieom.de")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None, context=None):
            sent.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            sent.append(("starttls",))

        def login(self, user, password):
            sent.append(("login", user, password))

        def send_message(self, message, to_addrs=None):
            sent.append(("send", message["To"], message["From"], message["Subject"], to_addrs))

    with patch("custom_components.wix_lexware.manager.smtplib.SMTP", FakeSMTP):
        await hass.services.async_call(DOMAIN, "send_invoice_mail", {"order": "events:A-1"}, blocking=True)

    assert ("connect", "smtp.example.org", 587) in sent and ("starttls",) in sent
    assert ("login", "info@fieom.de", "geheim") in sent
    assert ("send", "max@example.org", "info@fieom.de", "Rechnung RE0001 zur Bestellung", ["max@example.org", "info@fieom.de"]) in sent
    stored = _stored_entry(hass_storage)
    assert (stored["mail_state"], stored["mail_to"]) == ("sent", "max@example.org")


async def test_invoice_mail_without_server_fails_and_says_why(hass, aioclient_mock, hass_storage, tmp_path):
    _invoice_with_pdf(hass_storage, tmp_path)
    entry = _entry("auto", mail_mode="approve")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "send_invoice_mail", {"order": "events:A-1"}, blocking=True)
    assert _stored_entry(hass_storage)["mail_state"] == "failed"


async def test_invoice_mail_refuses_test_orders_and_unknown_orders(hass, aioclient_mock, hass_storage, tmp_path):
    _invoice_with_pdf(hass_storage, tmp_path, test=True)
    entry = _entry("auto", mail_mode="approve")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    for key in ("events:A-1", "events:gibt-es-nicht"):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, "send_invoice_mail", {"order": key}, blocking=True)


async def test_invoice_mail_uses_the_address_of_the_lexware_customer(hass, aioclient_mock, hass_storage, tmp_path):
    aioclient_mock.get(f"{API}/invoices/inv-1/file", content=PDF)
    _invoice_with_pdf(hass_storage, tmp_path)
    hass_storage[STORAGE]["data"]["orders"]["events:A-1"]["contact_id"] = "c-1"
    aioclient_mock.get(f"{API}/contacts/c-1", json={"emailAddresses": {"business": ["rechnung@kunde.example"]},
                                                    "person": {"firstName": "Maryna", "lastName": "Kravets"}})
    aioclient_mock.get(f"{API}/invoices/inv-1", json={
        "voucherDate": "2026-11-27T00:00:00.000+01:00", "dueDate": "2026-12-11T00:00:00.000+01:00",
        "totalPrice": {"totalGrossAmount": 460}, "paymentConditions": {"paymentTermLabel": "Zahlbar bis 11.12.2026."}})
    entry = _entry("auto", mail_mode="approve", smtp_host="smtp.example.org", smtp_user="info@fieom.de",
                   mail_subject="Rechnung {number} über {total}", mail_body="Hallo {first_name} {last_name}, fällig am {due_date}. {paid}")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    recipients, texts = [], []

    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            pass

        def login(self, user, password):
            pass

        def send_message(self, message, to_addrs=None):
            recipients.append((message["To"], to_addrs))
            texts.append((message["Subject"], message.get_body().get_content().strip()))

    with patch("custom_components.wix_lexware.manager.smtplib.SMTP", FakeSMTP):
        await hass.services.async_call(DOMAIN, "send_invoice_mail", {"order": "events:A-1"}, blocking=True)
    assert texts == [("Rechnung RE0001 über 460,00 €", "Hallo Maryna Kravets, fällig am 11.12.2026. Zahlbar bis 11.12.2026.")]
    assert recipients == [("rechnung@kunde.example", ["rechnung@kunde.example"])]
    assert _stored_entry(hass_storage)["mail_to"] == "rechnung@kunde.example"


async def test_show_lexware_invoice_returns_invoice_and_contact(hass, aioclient_mock, hass_storage, tmp_path):
    _invoice_with_pdf(hass_storage, tmp_path)
    stored = hass_storage[STORAGE]["data"]["orders"]["events:A-1"]
    stored["contact_id"] = "c-1"
    aioclient_mock.get(f"{API}/invoices/inv-1", json={"id": "inv-1", "voucherNumber": "RE0001"})
    aioclient_mock.get(f"{API}/contacts/c-1", json={"id": "c-1"})
    entry = _entry("auto")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    result = await hass.services.async_call(DOMAIN, "show_lexware_invoice", {"order": "events:A-1"}, blocking=True, return_response=True)
    assert result == {"invoice": {"id": "inv-1", "voucherNumber": "RE0001"}, "contact": {"id": "c-1"}}
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "show_lexware_invoice", {"order": "events:gibt-es-nicht"}, blocking=True, return_response=True)


async def test_send_mails_button_sends_waiting_invoices(hass, aioclient_mock, hass_storage, tmp_path):
    aioclient_mock.get(f"{API}/invoices/inv-1/file", content=PDF)
    _invoice_with_pdf(hass_storage, tmp_path)
    hass_storage[STORAGE]["data"]["orders"]["events:A-1"]["mail_state"] = "waiting"
    entry = _entry("auto", mail_mode="approve", smtp_host="smtp.example.org", smtp_user="info@fieom.de")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    sent = []

    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            pass

        def login(self, user, password):
            pass

        def send_message(self, message, to_addrs=None):
            sent.append(message["To"])

    button = _entity_id(hass, entry, "send_mails", platform="button")
    with patch("custom_components.wix_lexware.manager.smtplib.SMTP", FakeSMTP):
        await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert sent == ["max@example.org"]
    assert _stored_entry(hass_storage)["mail_state"] == "sent"


def _attachments_of(sent_messages):
    class FakeSMTP:
        def __init__(self, host, port, timeout=None, context=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            pass

        def login(self, user, password):
            pass

        def send_message(self, message, to_addrs=None):
            sent_messages.append(next(message.iter_attachments()).get_payload(decode=True))

    return FakeSMTP


def _mail_entry():
    return _entry("auto", mail_mode="approve", smtp_host="smtp.example.org", smtp_port=587, smtp_security="starttls",
                  smtp_user="info@fieom.de", smtp_password="geheim")


async def test_mail_attachment_is_fetched_fresh_from_lexware(hass, aioclient_mock, hass_storage, tmp_path):
    _invoice_with_pdf(hass_storage, tmp_path)
    fresh = b"%PDF-1.7 von Hand geaendert"
    aioclient_mock.get(f"{API}/invoices/inv-1/file", content=fresh)
    entry = _mail_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    attachments = []
    with patch("custom_components.wix_lexware.manager.smtplib.SMTP", _attachments_of(attachments)):
        await hass.services.async_call(DOMAIN, "send_invoice_mail", {"order": "events:A-1"}, blocking=True)
    assert attachments == [fresh]
    assert Path(_stored_entry(hass_storage)["pdf_path"]).read_bytes() == fresh


async def test_mail_uses_the_saved_pdf_when_lexware_cannot_deliver(hass, aioclient_mock, hass_storage, tmp_path):
    _invoice_with_pdf(hass_storage, tmp_path)
    aioclient_mock.get(f"{API}/invoices/inv-1/file", status=500, text="kaputt")
    entry = _mail_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    attachments = []
    with patch("custom_components.wix_lexware.manager.smtplib.SMTP", _attachments_of(attachments)):
        await hass.services.async_call(DOMAIN, "send_invoice_mail", {"order": "events:A-1"}, blocking=True)
    assert attachments == [PDF]


async def test_auto_mail_switch_toggles_between_approval_and_automatic(hass, aioclient_mock, hass_storage):
    hass_storage[STORAGE] = {"version": 1, "minor_version": 1, "key": STORAGE, "data": {"orders": {}, "test_mode": False}}
    _lexware(aioclient_mock)
    entry = _entry("auto", mail_mode="approve")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    switch = _entity_id(hass, entry, "auto_mail", "switch")
    manager = entry.runtime_data
    assert hass.states.get(switch).state == "off" and manager.mailer.mode == "approve"

    await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    assert hass.states.get(switch).state == "on" and manager.mailer.mode == "auto"
    assert hass_storage[STORAGE]["data"]["mail_auto"] is True

    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    assert hass.states.get(switch).state == "off" and manager.mailer.mode == "approve"


async def test_auto_mail_switch_survives_a_restart_but_not_a_changed_setting(hass, aioclient_mock, hass_storage):
    hass_storage[STORAGE] = {"version": 1, "minor_version": 1, "key": STORAGE, "data": {
        "orders": {}, "test_mode": False, "mail_auto": True, "mail_auto_base": "approve"}}
    _lexware(aioclient_mock)
    entry = _entry("auto", mail_mode="approve")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.runtime_data.mail_mode == "auto"  # Schalter gilt nach dem Neustart weiter
    assert await hass.config_entries.async_unload(entry.entry_id)

    hass.config_entries.async_update_entry(entry, data={**entry.data, "mail_mode": "off"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.runtime_data.mail_mode == "off"  # geänderte Einstellung gewinnt
    switch = _entity_id(hass, entry, "auto_mail", "switch")
    from homeassistant.exceptions import HomeAssistantError
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)


async def test_waiting_mails_sensor_counts_mails_waiting_for_approval(hass, aioclient_mock, hass_storage, tmp_path):
    _invoice_with_pdf(hass_storage, tmp_path)
    hass_storage[STORAGE]["data"]["orders"]["events:A-1"]["mail_state"] = "waiting"
    entry = _entry("auto", mail_mode="approve")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    state = _state(hass, entry, "waiting_mails")
    assert state.state == "1" and state.attributes["orders"] == ["events:A-1"]
    assert _state(hass, entry, "pending_orders").state == "0"


async def test_selection_marks_or_sends_a_single_waiting_mail(hass, aioclient_mock, hass_storage, tmp_path):
    from homeassistant.exceptions import HomeAssistantError

    _invoice_with_pdf(hass_storage, tmp_path)
    hass_storage[STORAGE]["data"]["orders"]["events:A-1"]["mail_state"] = "waiting"
    entry = _mail_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    select = _entity_id(hass, entry, "waiting_mail", "select")
    mark = _entity_id(hass, entry, "mark_selected_mail", "button")
    send = _entity_id(hass, entry, "send_selected_mail", "button")
    option = "Max Muster, RE0001"
    assert hass.states.get(select).attributes["options"] == [option]

    with pytest.raises(HomeAssistantError):  # nichts gewählt
        await hass.services.async_call("button", "press", {"entity_id": mark}, blocking=True)

    await hass.services.async_call("select", "select_option", {"entity_id": select, "option": option}, blocking=True)
    attachments = []
    with patch("custom_components.wix_lexware.manager.smtplib.SMTP", _attachments_of(attachments)):
        await hass.services.async_call("button", "press", {"entity_id": mark}, blocking=True)
    assert attachments == []  # markiert, nichts verschickt
    stored = _stored_entry(hass_storage)
    assert (stored["mail_state"], stored["mail_to"]) == ("sent", "von Hand verschickt")
    assert hass.states.get(select).attributes["options"] == []


async def test_selection_rejects_a_quote_request_deleted_in_lexware(hass, aioclient_mock, hass_storage, tmp_path):
    from homeassistant.exceptions import HomeAssistantError

    _invoice_with_pdf(hass_storage, tmp_path)
    hass_storage[STORAGE]["data"]["quotes"] = {
        "inhouse:s1": {"key": "inhouse:s1", "state": "deleted", "received_at": "2026-12-09T07:00:00+00:00",
                       "inquiry": {"practice": "Praxis Muster"}},
        "inhouse:s2": {"key": "inhouse:s2", "state": "created", "received_at": "2026-12-09T08:00:00+00:00",
                       "inquiry": {"practice": "Praxis Fertig"}}}
    entry = _mail_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    select = _entity_id(hass, entry, "quote_request", "select")
    reject = _entity_id(hass, entry, "reject_selected_quote", "button")
    options = hass.states.get(select).attributes["options"]
    assert len(options) == 1 and re.fullmatch(r"Praxis Muster, In Lexware gelöscht \(\d\d\.\d\d\.2026 \d\d:\d\d\)", options[0])  # nur, wo du etwas tun kannst
    option = options[0]

    with pytest.raises(HomeAssistantError):  # nichts gewählt
        await hass.services.async_call("button", "press", {"entity_id": reject}, blocking=True)

    await hass.services.async_call("select", "select_option", {"entity_id": select, "option": option}, blocking=True)
    await hass.services.async_call("button", "press", {"entity_id": reject}, blocking=True)
    assert hass_storage[STORAGE]["data"]["quotes"]["inhouse:s1"]["state"] == "rejected"
    assert hass.states.get(select).attributes["options"] == []


async def test_selection_keeps_equal_quote_requests_apart(hass, aioclient_mock, hass_storage, tmp_path):
    _invoice_with_pdf(hass_storage, tmp_path)
    same = {"state": "deleted", "received_at": "2026-12-09T07:17:00+00:00", "inquiry": {"practice": "Praxis Muster"}}
    hass_storage[STORAGE]["data"]["quotes"] = {"inhouse:a": {"key": "inhouse:a", **same}, "inhouse:b": {"key": "inhouse:b", **same}}
    entry = _mail_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    select = _entity_id(hass, entry, "quote_request", "select")
    assert len(hass.states.get(select).attributes["options"]) == 2  # beide stehen zur Wahl


async def test_selection_can_send_just_the_chosen_mail(hass, aioclient_mock, hass_storage, tmp_path):
    _invoice_with_pdf(hass_storage, tmp_path)
    hass_storage[STORAGE]["data"]["orders"]["events:A-1"]["mail_state"] = "waiting"
    aioclient_mock.get(f"{API}/invoices/inv-1/file", content=PDF)
    entry = _mail_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    select = _entity_id(hass, entry, "waiting_mail", "select")
    send = _entity_id(hass, entry, "send_selected_mail", "button")
    await hass.services.async_call("select", "select_option", {"entity_id": select, "option": "Max Muster, RE0001"}, blocking=True)
    attachments = []
    with patch("custom_components.wix_lexware.manager.smtplib.SMTP", _attachments_of(attachments)):
        await hass.services.async_call("button", "press", {"entity_id": send}, blocking=True)
    assert attachments == [PDF]
    assert _stored_entry(hass_storage)["mail_state"] == "sent"


async def test_mark_mail_sent_service(hass, aioclient_mock, hass_storage, tmp_path):
    _invoice_with_pdf(hass_storage, tmp_path)
    hass_storage[STORAGE]["data"]["orders"]["events:A-1"]["mail_state"] = "waiting"
    entry = _mail_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.services.async_call(DOMAIN, "mark_mail_sent", {"order": "events:A-1"}, blocking=True)
    assert _stored_entry(hass_storage)["mail_state"] == "sent"


def _aged(path, days):
    import os
    import time
    old = time.time() - days * 86400
    os.utime(path, (old, old))


async def test_old_pdf_copies_are_cleaned_up_unless_a_mail_still_waits(hass, aioclient_mock, hass_storage, tmp_path):
    done, waiting, young = tmp_path / "RE1.pdf", tmp_path / "RE2.pdf", tmp_path / "RE3.pdf"
    for f in (done, waiting, young):
        f.write_bytes(PDF)
    for f in (done, waiting):
        _aged(f, 10)
    order = {"customer": {"name": "Max Muster", "email": "max@example.org"}}
    hass_storage[STORAGE] = {"version": 1, "minor_version": 1, "key": STORAGE, "data": {"test_mode": False, "orders": {
        key: {"key": key, "state": "invoiced", "invoice_id": "inv-" + key, "invoice_number": key, "pdf_path": str(path),
              "mail_state": state, "order": order}
        for key, path, state in (("a", done, "sent"), ("b", waiting, "waiting"), ("c", young, "sent"))}}}
    entry = _entry("auto", mail_mode="approve")  # Vorgabe: 3 Tage
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert (done.exists(), waiting.exists(), young.exists()) == (False, True, True)


async def test_pdf_cleanup_can_be_switched_off_with_zero(hass, aioclient_mock, hass_storage, tmp_path):
    old = tmp_path / "RE1.pdf"
    old.write_bytes(PDF)
    _aged(old, 400)
    hass_storage[STORAGE] = {"version": 1, "minor_version": 1, "key": STORAGE, "data": {"test_mode": False, "orders": {
        "a": {"key": "a", "state": "invoiced", "invoice_id": "inv-a", "invoice_number": "a", "pdf_path": str(old),
              "mail_state": "sent", "order": {}}}}}
    entry = _entry("auto", mail_mode="approve", pdf_keep_days=0)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert old.exists()


async def test_mail_after_cleanup_fetches_the_pdf_and_does_not_recreate_the_copy(hass, aioclient_mock, hass_storage, tmp_path):
    _invoice_with_pdf(hass_storage, tmp_path)
    (tmp_path / "RE0001.pdf").unlink()  # Kopie schon aufgeräumt
    fresh = b"%PDF-1.7 frisch"
    aioclient_mock.get(f"{API}/invoices/inv-1/file", content=fresh)
    entry = _mail_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    attachments = []
    with patch("custom_components.wix_lexware.manager.smtplib.SMTP", _attachments_of(attachments)):
        await hass.services.async_call(DOMAIN, "send_invoice_mail", {"order": "events:A-1"}, blocking=True)
    assert attachments == [fresh]
    assert not (tmp_path / "RE0001.pdf").exists()


def _paid_entry(hass_storage, tmp_path):
    _invoice_with_pdf(hass_storage, tmp_path)
    order = hass_storage[STORAGE]["data"]["orders"]["events:A-1"]
    order["paid_state"] = "waiting"
    order["order"]["payment"] = {"status": "unpaid"}
    order["order"]["wix"] = {"event_id": "ev-1", "order_number": "A-1"}


async def test_selected_payment_is_reported_to_wix(hass, aioclient_mock, hass_storage, tmp_path):
    _paid_entry(hass_storage, tmp_path)
    aioclient_mock.post(f"{WIX}/events/v1/events/ev-1/orders/confirm", json={})
    entry = _entry("auto", mail_mode="approve", paid_sync="approve", wix_api_key="wix", wix_site_id="site")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    select = _entity_id(hass, entry, "waiting_payment", "select")
    button = _entity_id(hass, entry, "confirm_selected_payment", "button")
    assert hass.states.get(select).attributes["options"] == ["Max Muster, RE0001"]
    await hass.services.async_call("select", "select_option", {"entity_id": select, "option": "Max Muster, RE0001"}, blocking=True)
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert _stored_entry(hass_storage)["paid_state"] == "done"
    assert hass.states.get(select).attributes["options"] == []


async def test_all_waiting_payments_can_be_reported_at_once(hass, aioclient_mock, hass_storage, tmp_path):
    _paid_entry(hass_storage, tmp_path)
    aioclient_mock.post(f"{WIX}/events/v1/events/ev-1/orders/confirm", json={})
    entry = _entry("auto", mail_mode="approve", paid_sync="approve", wix_api_key="wix", wix_site_id="site")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    button = _entity_id(hass, entry, "confirm_all_payments", "button")
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert _stored_entry(hass_storage)["paid_state"] == "done"


async def test_dashboard_strategy_is_served_and_registered(hass, hass_client_no_auth, aioclient_mock):
    entry = _entry("auto")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = await hass_client_no_auth()
    response = await client.get("/wix_lexware/wix-lexware-strategy.js")
    assert response.status == 200
    assert "custom:wix-lexware" in await response.text()
    from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
    assert any(url.startswith("/wix_lexware/wix-lexware-strategy.js?v=") for url in hass.data[DATA_EXTRA_MODULE_URL].urls)


async def _notified(hass, **extra):
    from homeassistant.core import callback
    calls = []

    @callback
    def record(call):
        calls.append(dict(call.data))

    hass.services.async_register("notify", "mobil", record)
    entry = _entry("auto", notify_service="mobil", **extra)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await entry.runtime_data._notify("Titel", "Text")
    return calls


async def test_phone_notification_opens_the_dashboard(hass):
    calls = await _notified(hass, dashboard_url="dashboard-wix/uebersicht")
    assert calls == [{"title": "Titel", "message": "Text", "data": {"url": "/dashboard-wix/uebersicht", "clickAction": "/dashboard-wix/uebersicht"}}]


async def test_phone_notification_accepts_a_full_address_and_works_without_one(hass):
    full = await _notified(hass, dashboard_url="https://ha.example.de/dashboard-wix/uebersicht")
    assert full[0]["data"]["url"] == "/dashboard-wix/uebersicht"


async def test_phone_notification_without_dashboard_is_unchanged(hass):
    assert await _notified(hass) == [{"title": "Titel", "message": "Text"}]


async def _options_menu(hass, **extra):
    entry = _entry("auto", mail_mode="approve", smtp_host="smtp.example.org", smtp_user="info@example.org",
                   smtp_password="geheim", company_name="FIEOM", **extra)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "menu"
    return entry, result


async def test_options_are_a_menu_and_save_only_on_done(hass, aioclient_mock):
    entry, result = await _options_menu(hass)
    assert result["menu_options"] == ["connections", "workflow", "invoice", "mail", "company", "quotes", "quote_topics", "quote_rules", "calendar", "booking", "test", "cleanup", "finish"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "invoice"})
    assert result["step_id"] == "invoice"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"payment_term_days": 21})
    assert result["type"] == "menu"
    assert entry.options == {}  # noch nichts gespeichert
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "finish"})
    assert result["type"] == "create_entry"
    assert entry.options["payment_term_days"] == 21
    assert entry.options["company_name"] == "FIEOM" and entry.options["smtp_host"] == "smtp.example.org"
    assert "api_key" not in entry.options and "webhook_id" not in entry.options and "secret" not in entry.options


async def test_options_hide_the_mail_page_when_mail_is_off_and_show_it_again_after_switching_on(hass, aioclient_mock):
    entry, result = await _options_menu(hass)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "workflow"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"mail_mode": "off"})
    assert "mail" not in result["menu_options"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "workflow"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"mail_mode": "auto"})
    assert "mail" in result["menu_options"]


async def test_options_mail_page_checks_the_account_and_company_page_can_clear_fields(hass, aioclient_mock, monkeypatch):
    monkeypatch.setattr("custom_components.wix_lexware.config_flow.check_smtp",
                        lambda *a: ("smtp_connect", "TimeoutError: timed out"))
    entry, result = await _options_menu(hass)
    mail = {"smtp_host": "smtp.example.org", "smtp_user": "info@example.org", "smtp_password": "geheim"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "mail"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], mail)
    assert result["errors"] == {"base": "smtp_connect"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**mail, "smtp_check": False})
    assert result["type"] == "menu"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "company"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})  # Firmenname geleert
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "finish"})
    assert entry.options["company_name"] == ""  # überdeckt den Wert aus der Einrichtung
    assert entry.options["smtp_host"] == "smtp.example.org"


async def test_options_can_change_the_lexware_key_after_checking_it(hass, aioclient_mock):
    entry, result = await _options_menu(hass)
    aioclient_mock.get(f"{API}/profile", status=401)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "connections"})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"api_key": "falsch", "start_date": "2026-12-08"})
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data["api_key"] == "key"

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/profile", json={})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"api_key": "neu", "start_date": "2026-12-08"})
    assert result["type"] == "menu"
    assert entry.data["api_key"] == "key"  # erst mit *Fertig* gespeichert
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "finish"})
    assert result["type"] == "create_entry"
    assert entry.data["api_key"] == "neu"
    assert "api_key" not in entry.options and entry.options["start_date"] == "2026-12-08"


async def test_options_unchanged_lexware_key_is_not_asked_again(hass, aioclient_mock):
    entry, result = await _options_menu(hass)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "connections"})
    aioclient_mock.clear_requests()
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"api_key": "key", "start_date": "2026-12-08"})
    assert result["type"] == "menu" and not aioclient_mock.mock_calls


async def test_options_invoice_page_has_no_preset_tax_notes_and_keeps_them_empty(hass, aioclient_mock):
    entry, result = await _options_menu(hass)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "invoice"})
    defaults = {str(k): k.default() for k in result["data_schema"].schema if k.default is not vol.UNDEFINED}
    assert not any(key.startswith("tax_note") for key in defaults)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"payment_term_days": 14, "vatfree_when_zero": True, "sync_prices": False})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "finish"})
    assert (result["data"]["tax_note_booking"], result["data"]["tax_note_shop"]) == ("", "")


async def test_options_keep_the_old_tax_notes_of_existing_installations(hass, aioclient_mock):
    entry, result = await _options_menu(hass)
    assert entry.data.get("tax_note_shop") is None
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "finish"})
    assert "§ 19 UStG" in result["data"]["tax_note_shop"] and "§ 4 Nr. 21" in result["data"]["tax_note_booking"]


async def test_inhouse_request_becomes_a_draft_quote_in_test_mode(hass, aioclient_mock):
    from homeassistant.core import SupportsResponse

    async def travel(call):
        return {"routes": [{"distance_meters": 55007, "duration": 3000}]}

    hass.services.async_register("google_travel_time", "get_travel_times", travel, supports_response=SupportsResponse.ONLY)
    travel_entry = MockConfigEntry(domain="google_travel_time", title="Fahrt")
    travel_entry.add_to_hass(hass)
    submission = {"id": "sub-1", "createdDate": "2026-12-08T10:00:00Z", "submissions": {
        "nachname": "Muster", "vorname": "Max", "mail": "max@praxis.de", "praxis": "Praxis X",
        "strasse": "Weg 1", "plz": "30159", "ort": "Hannover", "anzahl": "8", "thema": ["Zertifikat KGG"]}}
    fields = "\n".join(f"{role} = {key}" for role, key in (
        ("last_name", "nachname"), ("first_name", "vorname"), ("email", "mail"), ("practice", "praxis"), ("street", "strasse"),
        ("zip", "plz"), ("city", "ort"), ("participants", "anzahl"), ("topics", "thema")))
    aioclient_mock.post(f"{WIX}/bookings/v2/services/query", json={"services": [], "pagingMetadata": {"hasNext": False}})
    entry = await _setup_with_wix(
        hass, aioclient_mock, quote_mode="auto", quote_mail_mode="auto", quote_form_id="form-1", quote_fields=fields,
        quote_topic_map=[{"topic": "Zertifikat KGG", "service": "KGG-Zertifikat", "article": "art-h"}],
        quote_ue_per_day=10, quote_overnight_multi_km=100,
        quote_travel_entry=travel_entry.entry_id, quote_origin="Emmerthal")
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{WIX}/form-submission-service/v4/submissions/namespace/query", json={
        "submissions": [submission], "pagingMetadata": {"hasNext": False}})
    aioclient_mock.post(f"{WIX}/bookings/v2/services/query", json={
        "services": [{"name": "KGG-Zertifikat", "schedule": {"availabilityConstraints": {"sessionDurations": [2400]}}}],
        "pagingMetadata": {"hasNext": False}})
    aioclient_mock.get(f"{API}/articles/art-h", json={
        "id": "art-h", "type": "SERVICE", "title": "Schulung", "unitName": "UE",
        "price": {"netPrice": 100, "grossPrice": 100, "taxRate": 0}})
    aioclient_mock.get(f"{API}/contacts", json={"content": [], "last": True})
    aioclient_mock.post(f"{API}/quotations", json={"id": "q-1"})

    await hass.services.async_call(DOMAIN, "import_wix_orders", {"since": "2026-12-01", "source": "quotes"},
                                   blocking=True, return_response=True)
    await hass.async_block_till_done()

    quote = entry.runtime_data.quote_book.items["inhouse:sub-1"]
    assert quote.test and quote.state == "draft" and quote.quotation_id == "q-1"
    created = [c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/quotations")]
    assert len(created) == 1 and "finalize" not in str(created[0][1])
    lines = created[0][2]["lineItems"]
    assert lines[0]["quantity"] == 40.0 and lines[0]["id"] == "art-h"
    assert not [c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/contacts") and c[0] == "POST"]  # Testmodus legt keine Kunden an
    assert _state(hass, entry, "quote_test_mode", "switch").state == "on"


TOPIC_A = "Screening in Therapie und Training - 10 UE"
TOPIC_B = "KGG Zertifikat - 40 UE"


def _service(name, minutes):
    return {"name": name, "schedule": {"availabilityConstraints": {"sessionDurations": [minutes] if minutes else []}}}


async def test_options_suggest_topic_mapping_from_article_notes(hass, aioclient_mock):
    entry, result = await _options_menu(
        hass, wix_api_key="wix-key", wix_site_id="site-1", quote_form_id="form-1", quote_fields="topics = thema")
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/articles", json={"totalPages": 1, "content": [
        {"id": "a-scr", "type": "SERVICE", "title": "Screening", "articleNumber": "INH-SCREEN", "unitName": "UE",
         "note": f"Formular: {TOPIC_A}\nBuchungsservice: Inhouse - Screening", "price": {"netPrice": 100, "taxRate": 0}},
        {"id": "a-kgg", "type": "SERVICE", "title": "KGG", "articleNumber": "INH-KGG", "unitName": "UE",
         "note": f"Formular: {TOPIC_B}", "price": {"netPrice": 100, "taxRate": 0}},
        {"id": "a-km", "type": "SERVICE", "title": "Fahrt", "unitName": "km", "note": "Rolle: Kilometer",
         "price": {"netPrice": 0.5, "taxRate": 0}}]})
    aioclient_mock.post(f"{WIX}/form-schema-service/v4/forms/query", json={"forms": [{"id": "form-1", "name": "Anfrage", "fields": [
        {"target": "thema", "view": {"options": [{"label": TOPIC_A, "value": TOPIC_A}, {"label": TOPIC_B, "value": TOPIC_B}]}}]}]})
    aioclient_mock.post(f"{WIX}/bookings/v2/services/query", json={"services": [
        _service("Inhouse - Screening", 600), _service("Inhouse - Screening", 0), _service("Inhouse - KGG-Zertifikat", 2400),
        _service("Inhouse - Ghost", 0)], "pagingMetadata": {"hasNext": False}})

    # Handout, Kilometer, Spesen: Vorschlag aus der Notiz „Rolle: …“
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "quotes"})
    suggested = {str(k): k.description["suggested_value"] for k in result["data_schema"].schema if k.description}
    assert suggested["quote_article_km"] == "a-km"

    # Ein Schritt je Thema des Formulars, vorbelegt aus den Notizen
    result = await hass.config_entries.options.async_configure(  # Seite verlassen, Vorschlag übernehmen
        result["flow_id"], {"quote_form_id": "form-1", "quote_fields": "topics = thema", "quote_article_km": "a-km"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "quote_topics"})
    assert result["step_id"] == "quote_topic" and result["description_placeholders"]["topic"] == TOPIC_A
    assert result["description_placeholders"]["position"] == "1 / 2"
    suggested = {str(k): k.description["suggested_value"] for k in result["data_schema"].schema if k.description}
    assert suggested == {"service": "Inhouse - Screening", "article": "a-scr"}
    services = [o["value"] for o in next(iter(result["data_schema"].schema.values())).config["options"]]
    assert services == ["Inhouse - Screening", "Inhouse - KGG-Zertifikat"]  # Duplikate ohne Dauer fehlen

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"service": "Inhouse - Screening", "article": "a-scr"})
    assert result["step_id"] == "quote_topic" and result["description_placeholders"]["topic"] == TOPIC_B
    # Der Buchungsservice fehlt in der Notiz: bleibt leer, der Nutzer wählt von Hand
    suggested = {str(k): k.description["suggested_value"] for k in result["data_schema"].schema if k.description}
    assert suggested.get("article") == "a-kgg" and not suggested.get("service")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"service": "Inhouse - KGG-Zertifikat", "article": "a-kgg"})
    assert result["type"] == "menu"
    assert entry.options == {}  # gespeichert wird erst mit „Fertig“

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "finish"})
    assert result["data"]["quote_topic_map"] == [
        {"topic": TOPIC_A, "service": "Inhouse - Screening", "article": "a-scr"},
        {"topic": TOPIC_B, "service": "Inhouse - KGG-Zertifikat", "article": "a-kgg"}]


async def test_options_topic_mapping_keeps_stored_values_and_allows_clearing(hass, aioclient_mock):
    stored = [{"topic": TOPIC_A, "service": "Inhouse - KGG-Zertifikat", "article": "a-kgg"}]
    entry, result = await _options_menu(
        hass, wix_api_key="wix-key", wix_site_id="site-1", quote_form_id="form-1", quote_fields="topics = thema",
        quote_topic_map=stored)
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/articles", json={"totalPages": 1, "content": [
        {"id": "a-scr", "type": "SERVICE", "title": "Screening", "unitName": "UE", "note": f"Formular: {TOPIC_A}",
         "price": {"netPrice": 100, "taxRate": 0}}]})
    aioclient_mock.post(f"{WIX}/form-schema-service/v4/forms/query", json={"forms": [{"id": "form-1", "fields": [
        {"target": "thema", "view": {"options": [{"value": TOPIC_A}]}}]}]})
    aioclient_mock.post(f"{WIX}/bookings/v2/services/query", json={"services": [_service("Inhouse - KGG-Zertifikat", 2400)],
                                                                    "pagingMetadata": {"hasNext": False}})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "quote_topics"})
    suggested = {str(k): k.description["suggested_value"] for k in result["data_schema"].schema if k.description}
    assert suggested == {"service": "Inhouse - KGG-Zertifikat", "article": "a-kgg"}  # der Vorschlag a-scr überschreibt nichts
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})  # beide Felder geleert
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "finish"})
    assert result["data"]["quote_topic_map"] == [{"topic": TOPIC_A, "service": "", "article": ""}]


async def test_options_topic_mapping_without_topics_explains_and_returns_to_menu(hass, aioclient_mock):
    entry, result = await _options_menu(hass)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "quote_topics"})
    assert result["type"] == "form" and result["errors"] == {"base": "no_topics"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] == "menu"


async def test_options_pickers_show_names_and_keep_unknown_stored_values(hass, aioclient_mock):
    entry, result = await _options_menu(
        hass, wix_api_key="wix-key", wix_site_id="site-1", quote_form_id="form-1", quote_fields="topics = thema",
        quote_article_km="geloescht-id", quote_article_handout="a-km", quote_topics="alt", quote_article_hours="alt")
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/articles", json={"totalPages": 1, "content": [
        {"id": "a-km", "type": "SERVICE", "title": "Fahrt", "articleNumber": "INH-KM", "unitName": "km",
         "price": {"netPrice": 0.5, "taxRate": 0}}]})
    aioclient_mock.post(f"{WIX}/form-schema-service/v4/forms/query", json={"forms": [{"id": "form-1", "name": "Anfrage", "fields": []}]})
    aioclient_mock.post(f"{WIX}/bookings/v2/services/query", json={"services": [], "pagingMetadata": {"hasNext": False}})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "quotes"})
    selectors = {str(k): v for k, v in result["data_schema"].schema.items()}
    km = next(v for k, v in selectors.items() if k == "quote_article_km")
    assert km.config["custom_value"] is False  # Liste geladen: nur Auswahl, damit der Name statt der ID steht
    labels = {o["value"]: o["label"] for o in km.config["options"]}
    assert labels["a-km"] == "INH-KM – Fahrt (km)"
    assert "geloescht-id" in labels  # gespeicherter, nicht mehr vorhandener Wert bleibt auswählbar
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"quote_form_id": "form-1", "quote_fields": "topics = thema",
                            "quote_article_km": "geloescht-id", "quote_article_handout": "a-km"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "finish"})
    assert result["data"]["quote_article_km"] == "geloescht-id"
    assert "quote_topics" not in result["data"] and "quote_article_hours" not in result["data"]  # alte Felder weg


async def test_options_attachment_choice_lists_the_folder_and_keeps_missing_names(hass, aioclient_mock):
    folder = Path(hass.config.path("wix_lexware", "anhaenge"))
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():  # der Konfigurationsordner wird von Tests geteilt
        old.unlink()
    (folder / "AGB Tickets.pdf").write_bytes(b"%PDF")
    (folder / "Widerruf.pdf").write_bytes(b"%PDF")
    entry, result = await _options_menu(hass, attach_events=["AGB Tickets.pdf", "Alt.pdf"])
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "mail"})
    schema = {str(k): v for k, v in result["data_schema"].schema.items()}
    values = [o["value"] for o in schema["attach_events"].config["options"]]
    assert values == ["AGB Tickets.pdf", "Widerruf.pdf", "Alt.pdf"]  # Gespeichertes bleibt, auch wenn die Datei fehlt
    assert "attach_shop" in schema
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        "smtp_host": "h", "smtp_user": "u", "smtp_password": "p", "smtp_check": False,
        "attach_events": ["AGB Tickets.pdf"], "attach_shop": ["Widerruf.pdf"]})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "finish"})
    assert entry.options["attach_events"] == ["AGB Tickets.pdf"] and entry.options["attach_shop"] == ["Widerruf.pdf"]


async def test_manager_reads_attachments_and_refuses_missing_or_unsafe_ones(hass, aioclient_mock):
    from custom_components.wix_lexware.core.attachments import AttachmentError
    entry = _entry("auto", mail_mode="approve")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    manager = entry.runtime_data
    folder = Path(hass.config.path("wix_lexware", "anhaenge"))
    assert folder.is_dir()  # von der Integration angelegt
    (folder / "AGB.pdf").write_bytes(b"%PDF agb")
    assert await manager._read_attachments(("AGB.pdf",)) == [("AGB.pdf", b"%PDF agb")]
    for names in (("AGB.pdf", "fehlt.pdf"), ("../configuration.yaml",)):
        with pytest.raises(AttachmentError):
            await manager._read_attachments(names)


async def test_quote_pdf_copies_are_cleaned_up_like_invoice_copies(hass, aioclient_mock, hass_storage, tmp_path):
    done, waiting, young = tmp_path / "AN1.pdf", tmp_path / "AN2.pdf", tmp_path / "AN3.pdf"
    for f in (done, waiting, young):
        f.write_bytes(PDF)
    for f in (done, waiting):
        _aged(f, 10)
    quotes = {key: {"key": key, "state": "created", "quotation_id": "q-" + key, "number": key, "pdf_path": str(path),
                    "mail_state": state, "inquiry": {"email": "a@b.de"}}
              for key, path, state in (("a", done, "sent"), ("b", waiting, "waiting"), ("c", young, "sent"))}
    hass_storage[STORAGE] = {"version": 1, "minor_version": 1, "key": STORAGE,
                             "data": {"test_mode": False, "orders": {}, "quotes": quotes}}
    entry = _entry("auto", mail_mode="approve")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert (done.exists(), waiting.exists(), young.exists()) == (False, True, True)


async def test_quote_pdfs_are_saved_in_their_own_folder(hass, aioclient_mock):
    entry = _entry("auto", mail_mode="approve")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    manager = entry.runtime_data
    quote_path = Path(await manager._save_quote_pdf("AN0001", PDF))
    invoice_path = Path(await manager._save_pdf("RE0001", PDF))
    assert quote_path.parent.name == "angebote" and invoice_path.parent.name == "rechnungen"


# --- Kalenderabgleich -------------------------------------------------------------------------------------------------

CAL_ROWS = {"dataItems": [
    {"id": "i-1", "dataCollectionId": "kurstage", "data": {"_id": "i-1", "tag": "2099-06-29", "status": "frei"}},
    {"id": "i-2", "dataCollectionId": "kurstage", "data": {"_id": "i-2", "tag": "2099-06-30", "status": "gesperrt"}},
    {"id": "i-3", "dataCollectionId": "kurstage", "data": {"_id": "i-3", "tag": "2099-07-01", "status": "belegt"}},
    {"id": "i-4", "dataCollectionId": "kurstage", "data": {"_id": "i-4", "tag": "2099-07-02", "status": "frei"}},
    {"id": "i-5", "dataCollectionId": "kurstage", "data": {"_id": "i-5", "tag": "2000-01-01", "status": "frei"}},
], "pagingMetadata": {"hasNext": False}}


def _fake_calendars(hass, events_by_entity=None, error=None):
    from homeassistant.core import SupportsResponse

    async def handler(call):
        if error:
            raise HomeAssistantError(error)
        wanted = call.data["entity_id"]
        return {entity: {"events": events_by_entity[entity]} for entity in wanted if entity in (events_by_entity or {})}

    hass.services.async_register("calendar", "get_events", handler, supports_response=SupportsResponse.ONLY)


def _patches(aioclient_mock):
    return [c for c in aioclient_mock.mock_calls if c[0] == "PATCH"]


async def _setup_calendar(hass, aioclient_mock, hass_storage, test_mode=True, events=None, error=None):
    hass_storage["wix_lexware.orders"] = {"version": 1, "minor_version": 1, "key": "wix_lexware.orders",
                                          "data": {"orders": {}, "calendar_test_mode": test_mode}}
    _fake_calendars(hass, events if events is not None else {
        "calendar.fieom": [{"start": "2099-06-29", "end": "2099-06-30"}, {"start": "2099-07-01", "end": "2099-07-02"}],
        "calendar.urlaub": []}, error)
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json={"orders": [], "metadata": {"hasNext": False}})
    aioclient_mock.post(f"{WIX}/wix-data/v2/items/query", json=CAL_ROWS)
    aioclient_mock.patch(re.compile(rf"{WIX}/wix-data/v2/items/.+"), json={"dataItem": {}})
    entry = _entry("auto", wix_api_key="wix-key", wix_site_id="site-1",
                   calendar_entities=["calendar.fieom", "calendar.urlaub"])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.config.async_set_time_zone("Europe/Berlin")
    await hass.async_block_till_done()
    return entry


async def test_calendar_test_mode_only_previews_until_applied(hass, aioclient_mock, hass_storage):
    entry = await _setup_calendar(hass, aioclient_mock, hass_storage)
    sensor = _state(hass, entry, "calendar_changes")
    assert sensor.state == "2"  # 29.06. sperren, 02.07. nichts; 30.06. freigeben: 29.06. und 30.06.
    assert sensor.attributes["lock"] == ["2099-06-29"] and sensor.attributes["unlock"] == ["2099-06-30"]
    assert sensor.attributes["booked_days"] == 1 and sensor.attributes["test_mode"] is True
    assert _state(hass, entry, "calendar_test_mode", "switch").state == "on"
    assert not _patches(aioclient_mock)  # Testmodus schreibt nichts

    from homeassistant.helpers import entity_registry as er
    button = er.async_get(hass).async_get_entity_id("button", DOMAIN, f"{entry.entry_id}_apply_calendar")
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    await hass.async_block_till_done()

    patches = _patches(aioclient_mock)
    assert len(patches) == 2
    by_item = {str(c[1]).rsplit("/", 1)[1]: c[2] for c in patches}
    assert set(by_item) == {"i-1", "i-2"}  # belegt (i-3), frei ohne Eintrag (i-4) und Vergangenes (i-5) bleiben unberührt
    lock = by_item["i-1"]
    assert lock["patch"]["fieldModifications"] == [
        {"fieldPath": "status", "action": "SET_FIELD", "setFieldOptions": {"value": "gesperrt"}}]
    assert lock["condition"] == {"filter": {"status": "frei"}} and lock["dataCollectionId"] == "kurstage"
    assert by_item["i-2"]["condition"] == {"filter": {"status": "gesperrt"}}
    assert _state(hass, entry, "calendar_changes").state == "0"


async def test_calendar_live_mode_writes_by_itself(hass, aioclient_mock, hass_storage):
    entry = await _setup_calendar(hass, aioclient_mock, hass_storage, test_mode=False)
    assert len(_patches(aioclient_mock)) == 2
    assert _state(hass, entry, "calendar_test_mode", "switch").state == "off"
    assert "1 Tag(e) gesperrt, 1 freigegeben" in entry.runtime_data.calendar_result


async def test_unreadable_calendar_changes_nothing(hass, aioclient_mock, hass_storage):
    entry = await _setup_calendar(hass, aioclient_mock, hass_storage, test_mode=False, error="Kalender weg")
    assert not _patches(aioclient_mock)  # auch im Livebetrieb wird bei einem Lesefehler nichts freigegeben
    assert "Kalender weg" in entry.runtime_data.calendar_error
    assert _state(hass, entry, "calendar_changes").state == "unknown"


async def test_missing_calendar_answer_aborts(hass, aioclient_mock, hass_storage):
    entry = await _setup_calendar(hass, aioclient_mock, hass_storage, test_mode=False,
                                  events={"calendar.fieom": [{"start": "2099-06-29", "end": "2099-06-30"}]})
    assert not _patches(aioclient_mock)  # calendar.urlaub hat nicht geantwortet
    assert "calendar.urlaub" in entry.runtime_data.calendar_error


async def test_changed_day_is_skipped_when_wix_refuses_the_condition(hass, aioclient_mock, hass_storage):
    entry = await _setup_calendar(hass, aioclient_mock, hass_storage)
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{WIX}/wix-data/v2/items/query", json=CAL_ROWS)
    aioclient_mock.patch(f"{WIX}/wix-data/v2/items/i-1", status=412, json={"message": "condition failed"})
    aioclient_mock.patch(f"{WIX}/wix-data/v2/items/i-2", json={"dataItem": {}})
    await entry.runtime_data.async_calendar_sync(apply=True)
    assert "1 freigegeben" in entry.runtime_data.calendar_result and "1 übersprungen" in entry.runtime_data.calendar_result
    assert _state(hass, entry, "calendar_changes").state == "2"  # bleibt zur nächsten Prüfung stehen


async def test_calendar_off_without_selection(hass, aioclient_mock):
    entry = await _setup_with_wix(hass, aioclient_mock)
    assert entry.runtime_data.calendar_configured is False
    with pytest.raises(HomeAssistantError):
        await entry.runtime_data.async_calendar_sync()


async def test_options_calendar_page_saves_entities_and_interval(hass, aioclient_mock):
    entry, result = await _options_menu(hass)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "calendar"})
    assert result["step_id"] == "calendar"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"calendar_entities": ["calendar.fieom", "calendar.urlaub"], "calendar_sync_minutes": 30})
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "finish"})
    assert entry.options["calendar_entities"] == ["calendar.fieom", "calendar.urlaub"]
    assert entry.options["calendar_sync_minutes"] == 30


# --- Terminbuchung: Buchung der Wix-Seite als Kalendertermin ---------------------------------------------------------

CODE_ROW = {"dataItems": [{"id": "z-1", "dataCollectionId": "zugangscodes", "data": {
    "_id": "z-1", "code": "K7M2QX9D", "angebotsnummer": "AN0042", "kundennummer": "10005", "praxis": "Praxis Beispiel",
    "adresse": "Hauptstr. 1, 30159 Hannover", "ort": "Hannover", "thema": "KGG Schulter", "status": "gebucht",
    "termine": "2099-06-29,2099-06-30,2099-07-05", "name": "Muster"}}], "pagingMetadata": {"hasNext": False}}


async def _setup_booking(hass, aioclient_mock, hass_storage, error=None, **options):
    created, pushes = [], []

    async def create_event(call):
        if error:
            raise HomeAssistantError(error)
        created.append(dict(call.data))

    async def push(call):
        pushes.append(dict(call.data))

    hass.services.async_register("calendar", "create_event", create_event)
    hass.services.async_register("notify", "mobil", push)
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json={"orders": [], "metadata": {"hasNext": False}})
    aioclient_mock.post(f"{WIX}/wix-data/v2/items/query", json=CODE_ROW)
    aioclient_mock.patch(re.compile(rf"{WIX}/wix-data/v2/items/.+"), json={"dataItem": {}})
    entry = _entry("auto", wix_api_key="wix-key", wix_site_id="site-1", booking_calendar="calendar.fieom",
                   booking_url="https://fieom.example/buchen", booking_minutes=60, notify_service="mobil", **options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.config.async_set_time_zone("Europe/Berlin")
    await hass.async_block_till_done()
    return entry, created, pushes


async def test_booking_creates_one_all_day_event_per_block(hass, aioclient_mock, hass_storage):
    entry, created, pushes = await _setup_booking(hass, aioclient_mock, hass_storage)  # der erste Abruf läuft beim Start
    assert len(created) == 2
    first = created[0]
    assert first["entity_id"] == "calendar.fieom" and first["summary"] == "Inhouse KGG Schulter Hannover"
    assert (first["start_date"], first["end_date"]) == ("2099-06-29", "2099-07-01")  # Ende ausschließlich
    assert first["location"] == "Praxis Beispiel, Hauptstr. 1, 30159 Hannover"
    assert "Kundennummer: 10005" in first["description"] and "wix-lexware:K7M2QX9D" in first["description"]
    assert (created[1]["start_date"], created[1]["end_date"]) == ("2099-07-05", "2099-07-06")
    patch = [c for c in _patches(aioclient_mock) if str(c[1]).endswith("/z-1")][-1][2]
    fields = {m["fieldPath"]: m["setFieldOptions"]["value"] for m in patch["patch"]["fieldModifications"]}
    assert fields["status"] == "eingetragen" and "$date" in fields["eingetragenAm"]
    assert patch["condition"] == {"filter": {"status": "gebucht"}}
    assert len(pushes) == 1 and pushes[0]["title"] == "Neue Terminbuchung" and "Praxis Beispiel" in pushes[0]["message"]


async def test_booking_does_not_create_the_same_event_twice(hass, aioclient_mock, hass_storage):
    hass_storage["wix_lexware.orders"] = {"version": 1, "minor_version": 1, "key": "wix_lexware.orders", "data": {
        "orders": {}, "booking_created": {"K7M2QX9D": ["2099-06-29"]}}}  # der erste Block ist von einem abgebrochenen Lauf schon da
    entry, created, _ = await _setup_booking(hass, aioclient_mock, hass_storage)
    assert [c["start_date"] for c in created] == ["2099-07-05"]
    await entry.runtime_data.async_booking_sync()
    assert [c["start_date"] for c in created] == ["2099-07-05"]  # auch ein weiterer Abruf legt nichts doppelt an


async def test_booking_error_is_reported_once_and_retried(hass, aioclient_mock, hass_storage):
    entry, created, pushes = await _setup_booking(hass, aioclient_mock, hass_storage, error="Kalender nicht erreichbar")
    manager = entry.runtime_data
    assert await manager.async_booking_sync() == []  # (der erste Versuch lief schon beim Start)
    assert [p["title"] for p in pushes] == ["Buchung nicht im Kalender"]  # nur einmal gemeldet
    assert "Kalender nicht erreichbar" in pushes[0]["message"]
    assert not [c for c in _patches(aioclient_mock) if str(c[1]).endswith("/z-1")]  # Status bleibt "gebucht"


QUOTATION = {"id": "q-1", "address": {"contactId": "c-9", "name": "Praxis Beispiel"}, "taxConditions": {"taxType": "gross"},
             "lineItems": [
                 {"id": "a-topic", "type": "service", "name": "KGG Schulter", "quantity": 16, "unitName": "UE",
                  "unitPrice": {"currency": "EUR", "taxRatePercentage": 0, "netAmount": 90, "grossAmount": 90}, "discountPercentage": 0},
                 {"id": "a-km", "type": "service", "name": "Kilometer", "quantity": 400, "unitName": "km",
                  "unitPrice": {"currency": "EUR", "taxRatePercentage": 0, "netAmount": 0.3, "grossAmount": 0.3}, "discountPercentage": 0}]}
STORED_QUOTE = {"inhouse:s1": {
    "key": "inhouse:s1", "state": "created", "quotation_id": "q-1", "contact_id": "c-9", "number": "AN0042", "code": "K7M2QX9D",
    "code_state": "published", "days": 3, "extra_km": 120.0, "extra_stay": 0.0, "total": 1700.0, "mail_state": "sent",
    "inquiry": {"submission_id": "s1", "created": "2026-12-01T10:00:00Z", "first_name": "Anna", "last_name": "Muster",
                "email": "praxis@example.com", "practice": "Praxis Beispiel", "street": "Hauptstr. 1", "zip": "30159",
                "city": "Hannover", "participants": 10, "topics": ["KGG Schulter"], "phone": "", "notes": ""}}}


async def _setup_booking_invoice(hass, aioclient_mock, hass_storage, mode="draft", with_quote=True, **extra):
    hass_storage["wix_lexware.orders"] = {"version": 1, "minor_version": 1, "key": "wix_lexware.orders", "data": {
        "orders": {}, "test_mode": False, "quotes": STORED_QUOTE if with_quote else {}}}
    _customers(aioclient_mock)
    aioclient_mock.get(f"{API}/quotations/q-1", json=QUOTATION)
    aioclient_mock.post(f"{API}/invoices?finalize=true&precedingSalesVoucherId=q-1", json={"id": "inv-1"})
    aioclient_mock.post(f"{API}/invoices?precedingSalesVoucherId=q-1", json={"id": "draft-1"})
    aioclient_mock.get(f"{API}/invoices/inv-1", json={"voucherNumber": "RE0007"})
    aioclient_mock.get(f"{API}/invoices/inv-1/file", content=PDF)
    topics = [{"topic": "KGG Schulter", "service": "s-1", "article": "a-topic"}]
    return await _setup_booking(
        hass, aioclient_mock, hass_storage, booking_invoice=mode, quote_topic_map=topics, quote_article_km="a-km",
        quote_article_overnight="a-night", **extra)


def _invoice_posts(aioclient_mock):
    return [call for call in aioclient_mock.mock_calls if call[0] == "POST" and "/invoices" in str(call[1])]


async def test_booking_creates_a_draft_invoice_from_the_quote(hass, aioclient_mock, hass_storage):
    entry, created, pushes = await _setup_booking_invoice(hass, aioclient_mock, hass_storage)
    posts = _invoice_posts(aioclient_mock)
    assert len(posts) == 1 and "precedingSalesVoucherId=q-1" in str(posts[0][1]) and "finalize" not in str(posts[0][1])
    payload = posts[0][2]
    topic, km, extra = payload["lineItems"][0], payload["lineItems"][1], payload["lineItems"][2]
    assert topic["description"] == "Termine: 29.–30.06. und 05.07.2099"
    assert extra["name"] == "Kilometer (zusätzliche Anreise)" and extra["quantity"] == 400.0  # zwei Blöcke = eine weitere Anreise
    assert km["quantity"] == 400 and payload["address"] == {"contactId": "c-9"}
    assert payload["shippingConditions"]["shippingDate"][:10] == "2099-06-29"
    assert "sechs Wochen vor Kursbeginn" in payload["paymentConditions"]["paymentTermLabel"]
    stored = entry.runtime_data.ledger.entries["inhouse:AN0042"]
    assert (stored.state, stored.invoice_id, stored.draft_only) == ("draft_created", "draft-1", True)
    assert [p["title"] for p in pushes] == ["Neue Terminbuchung"]  # der Kalendertermin ist trotzdem eingetragen
    assert len(created) == 2


async def test_booking_creates_a_finished_invoice_when_chosen(hass, aioclient_mock, hass_storage):
    entry, _, _ = await _setup_booking_invoice(hass, aioclient_mock, hass_storage, mode="final")
    posts = _invoice_posts(aioclient_mock)
    assert len(posts) == 1 and "finalize=true" in str(posts[0][1])
    stored = entry.runtime_data.ledger.entries["inhouse:AN0042"]
    assert (stored.state, stored.invoice_number) == ("invoiced", "RE0007")
    assert stored.pdf_path
    assert not stored.paid_state  # keine Zahlungsmeldung an Wix: dort gibt es keine Bestellung


async def test_booking_invoice_is_created_only_once(hass, aioclient_mock, hass_storage):
    entry, _, _ = await _setup_booking_invoice(hass, aioclient_mock, hass_storage)
    await entry.runtime_data.async_booking_sync()
    await entry.runtime_data.async_booking_sync()
    assert len(_invoice_posts(aioclient_mock)) == 1


async def test_booking_invoice_can_be_switched_off(hass, aioclient_mock, hass_storage):
    entry, created, _ = await _setup_booking_invoice(hass, aioclient_mock, hass_storage, mode="off")
    assert _invoice_posts(aioclient_mock) == [] and len(created) == 2
    assert "inhouse:AN0042" not in entry.runtime_data.ledger.entries


async def test_booking_without_quote_has_no_invoice(hass, aioclient_mock, hass_storage):
    """Ein von Hand angelegter Code hat kein Angebot: der Termin kommt in den Kalender, eine Rechnung gibt es nicht."""
    entry, created, pushes = await _setup_booking_invoice(hass, aioclient_mock, hass_storage, with_quote=False)
    assert _invoice_posts(aioclient_mock) == [] and len(created) == 2
    assert [p["title"] for p in pushes] == ["Neue Terminbuchung"]


async def test_booking_invoice_failure_is_reported_and_can_be_retried(hass, aioclient_mock, hass_storage):
    hass_storage["wix_lexware.orders"] = {"version": 1, "minor_version": 1, "key": "wix_lexware.orders", "data": {
        "orders": {}, "test_mode": False, "quotes": STORED_QUOTE}}
    _customers(aioclient_mock)
    aioclient_mock.get(f"{API}/quotations/q-1", status=500, json={"message": "kaputt"})
    entry, _, pushes = await _setup_booking(
        hass, aioclient_mock, hass_storage, booking_invoice="draft",
        quote_topic_map=[{"topic": "KGG Schulter", "service": "s-1", "article": "a-topic"}])
    stored = entry.runtime_data.ledger.entries["inhouse:AN0042"]
    assert stored.state == "error"
    assert "Rechnung fehlgeschlagen" in [p["title"] for p in pushes]
    aioclient_mock.clear_requests()
    _customers(aioclient_mock)
    aioclient_mock.get(f"{API}/quotations/q-1", json=QUOTATION)
    aioclient_mock.post(f"{API}/invoices?precedingSalesVoucherId=q-1", json={"id": "draft-1"})
    await hass.services.async_call(DOMAIN, "retry_order", {"order": "inhouse:AN0042"}, blocking=True)
    await hass.async_block_till_done()
    assert stored.state == "draft_created" and stored.invoice_id == "draft-1"


async def test_booking_needs_calendar_and_wix(hass, aioclient_mock):
    entry = await _setup_with_wix(hass, aioclient_mock)
    assert entry.runtime_data.booking_configured is False
    with pytest.raises(HomeAssistantError):
        await entry.runtime_data.async_booking_sync()


async def test_options_booking_page_saves_settings(hass, aioclient_mock):
    entry, result = await _options_menu(hass)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "booking"})
    assert result["step_id"] == "booking"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"booking_url": "https://fieom.example/buchen", "booking_calendar": "calendar.fieom", "booking_minutes": 5,
                            "booking_invoice": "final"})
    assert result["step_id"] == "init"
    await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "finish"})
    assert entry.options["booking_calendar"] == "calendar.fieom" and entry.options["booking_minutes"] == 5
    assert entry.options["booking_invoice"] == "final"


async def test_calendar_sync_releases_a_deleted_booking(hass, aioclient_mock, hass_storage):
    rows = {"dataItems": [
        {"id": f"i-{n}", "dataCollectionId": "kurstage", "data": {
            "_id": f"i-{n}", "tag": day, "status": "belegt", "angebot": "AN0042", "name": "Muster", "email": "a@b.de"}}
        for n, day in ((1, "2099-06-29"), (2, "2099-06-30"))], "pagingMetadata": {"hasNext": False}}
    entered = {"dataItems": [{"id": "z-1", "dataCollectionId": "zugangscodes", "data": {
        **CODE_ROW["dataItems"][0]["data"], "status": "eingetragen", "termine": "2099-06-29,2099-06-30",
        "eingetragenAm": {"$date": "2020-01-01T00:00:00.000Z"}}}], "pagingMetadata": {"hasNext": False}}

    async def query(method, url, data):
        from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse
        collection = (data or {}).get("dataCollectionId")
        return AiohttpClientMockResponse(method, url, json=entered if collection == "zugangscodes" else rows)

    hass_storage["wix_lexware.orders"] = {"version": 1, "minor_version": 1, "key": "wix_lexware.orders",
                                          "data": {"orders": {}, "calendar_test_mode": False, "booking_missing": {"K7M2QX9D": 1}}}
    _fake_calendars(hass, {"calendar.fieom": [], "calendar.urlaub": []})
    aioclient_mock.post(f"{WIX}/ecom/v1/orders/search", json={"orders": [], "metadata": {"hasNext": False}})
    aioclient_mock.post(f"{WIX}/wix-data/v2/items/query", side_effect=query)
    aioclient_mock.patch(re.compile(rf"{WIX}/wix-data/v2/items/.+"), json={"dataItem": {}})
    entry = _entry("auto", wix_api_key="wix-key", wix_site_id="site-1", booking_calendar="calendar.fieom",
                   booking_url="https://fieom.example/buchen", calendar_entities=["calendar.fieom", "calendar.urlaub"])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.config.async_set_time_zone("Europe/Berlin")
    await hass.async_block_till_done()
    by_item = {str(c[1]).rsplit("/", 1)[1]: c[2] for c in _patches(aioclient_mock)}
    assert {"i-1", "i-2", "z-1"} <= set(by_item)
    freed = {m["fieldPath"]: m["setFieldOptions"].get("value") for m in by_item["i-1"]["patch"]["fieldModifications"]}
    assert freed["status"] == "frei" and not freed["name"] and not freed["angebot"]
    assert by_item["i-1"]["condition"] == {"filter": {"status": "belegt"}}
    code_fields = {m["fieldPath"]: m["setFieldOptions"].get("value") for m in by_item["z-1"]["patch"]["fieldModifications"]}
    assert code_fields["status"] == "storniert"
    assert "Buchungstag" in entry.runtime_data.calendar_result
