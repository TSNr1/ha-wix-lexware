"""Ende-zu-Ende-Test in einer echten Home-Assistant-Instanz. Lexware wird nachgestellt."""
import copy
import sys
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from samples import BOOKING_PREPAYMENT, SHOP_PAYPAL  # noqa: E402

from custom_components.wix_lexware.const import DOMAIN  # noqa: E402

SECRET = "geheim-geheim-geheim"
WEBHOOK_ID = "wix-test-hook"
API = "https://api.lexware.io/v1"
PDF = b"%PDF-1.7 Rechnung"


def _entry(mode: str) -> MockConfigEntry:
    return MockConfigEntry(domain=DOMAIN, data={
        "api_key": "key", "mode": mode, "payment_term_days": 14, "vatfree_when_zero": False,
        "webhook_id": WEBHOOK_ID, "secret": SECRET})


def _lexware(aioclient_mock):
    aioclient_mock.post(f"{API}/invoices?finalize=true", json={"id": "inv-1"})
    aioclient_mock.post(f"{API}/invoices", json={"id": "draft-1"})
    aioclient_mock.get(f"{API}/invoices/inv-1", json={"voucherNumber": "RE0001"})
    aioclient_mock.get(f"{API}/invoices/inv-1/file", content=PDF)


def _state(hass, entry, key):
    """Sensor über seine feste ID suchen, denn der Anzeigename hängt von der Sprache ab."""
    from homeassistant.helpers import entity_registry as er

    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{key}")
    assert entity_id, key
    return hass.states.get(entity_id)


async def _post(client, payload, secret=SECRET):
    headers = {"X-Webhook-Secret": secret} if secret is not None else {}
    return await client.post(f"/api/webhook/{WEBHOOK_ID}", json=payload, headers=headers)


@pytest.fixture(autouse=True)
def _no_throttle(monkeypatch):
    monkeypatch.setattr("custom_components.wix_lexware.lexware_client.MIN_INTERVAL", 0)


async def test_config_flow_checks_key_and_shows_webhook(hass, aioclient_mock):
    aioclient_mock.get(f"{API}/profile", status=401)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    form = {"api_key": "falsch", "mode": "approve", "payment_term_days": 14, "vatfree_when_zero": False}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], form)
    assert result["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/profile", json={"companyName": "FIEOM"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**form, "api_key": "richtig"})
    assert result["step_id"] == "webhook"
    assert len(result["description_placeholders"]["secret"]) >= 32
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] == "create_entry"
    assert result["data"]["api_key"] == "richtig"
    assert result["data"]["webhook_id"] and result["data"]["secret"]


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
    invoice_calls = [c for c in aioclient_mock.mock_calls if c[0] == "POST"]
    assert len(invoice_calls) == 1
    body = invoice_calls[0][2]
    assert body["taxConditions"] == {"taxType": "gross"}
    assert body["lineItems"][0]["unitPrice"]["grossAmount"] == 11.9
    assert invoice_calls[0][1].query_string == "finalize=true"
    assert Path(hass.config.path("wix_lexware", "rechnungen", "RE0001.pdf")).read_bytes() == PDF


async def test_auto_mode_runs_in_background_and_failed_pdf_can_be_retried(hass, hass_client_no_auth, aioclient_mock):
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
    assert [c for c in aioclient_mock.mock_calls if c[0] == "POST"] == []  # keine zweite Rechnung


async def test_draft_mode_creates_only_a_draft(hass, hass_client_no_auth, aioclient_mock):
    _lexware(aioclient_mock)
    entry = _entry("draft")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    client = await hass_client_no_auth()
    await _post(client, SHOP_PAYPAL)
    await hass.async_block_till_done(wait_background_tasks=True)
    posts = [c for c in aioclient_mock.mock_calls if c[0] == "POST"]
    assert len(posts) == 1 and posts[0][1].query_string == ""
    assert [c for c in aioclient_mock.mock_calls if c[0] == "GET"] == []


async def test_services_report_unknown_orders(hass, aioclient_mock):
    from homeassistant.exceptions import ServiceValidationError

    entry = _entry("approve")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "approve_order", {"order": "shop:gibt-es-nicht"}, blocking=True)
