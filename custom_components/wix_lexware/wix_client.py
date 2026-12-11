"""Zugriff auf die Wix-API (https://www.wixapis.com), bis auf den Tagesstatus in der CMS-Sammlung nur lesend.

Alle Bestellungen aus Stores, Bookings und Events, die über Wix eCommerce laufen, kommen über denselben Endpunkt.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

API_URL = "https://www.wixapis.com"
TIMEOUT = aiohttp.ClientTimeout(total=30)
PAGE_SIZE = 100
MAX_PAGES = 50  # Obergrenze, damit eine kaputte Antwort nie zur Endlosschleife wird

# Kennungen der Wix-Apps in catalogReference.appId (siehe Wix-Dokumentation "Apps created by Wix").
APP_STORES = "215238eb-22a5-4c36-9e7b-e7c08025e04e"
APP_BOOKINGS = "13d21c63-b5ec-5912-8397-c3a5ddb27a97"
APP_EVENTS = "140603ad-af8d-84a5-2c80-a0f60cb47351"
FORMS_NAMESPACE = "wix.form_app.form"
OPEN_PAYMENT = ("PENDING", "PENDING_MERCHANT", "UNDEFINED", "")  # Zahlungsstatus in Wix, der noch auf Geld wartet
APP_SOURCES = {APP_STORES: "shop", APP_BOOKINGS: "booking", APP_EVENTS: "events"}


class WixError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class WixAuthError(WixError):
    """Der API-Schlüssel wurde abgelehnt oder hat keine Berechtigung."""


class WixClient:
    def __init__(self, session: aiohttp.ClientSession, api_key: str, site_id: str = "") -> None:
        self._session = session
        self._api_key = api_key
        self.site_id = site_id

    async def detect_site(self) -> str:
        """Website-ID bestimmen: die eingetragene, sonst die einzige Website des Kontos."""
        if self.site_id:
            return self.site_id
        data = await self._json("POST", "/site-list/v2/sites/query", json={}, site=False)
        sites = [s for s in data.get("sites", []) if isinstance(s, dict) and s.get("id")]
        if len(sites) != 1:
            raise WixError("Das Konto hat mehrere Websites oder keine, bitte die Website-ID eintragen")
        self.site_id = str(sites[0]["id"])
        return self.site_id

    async def check(self) -> str:
        """Prüft Schlüssel und Website. Gibt die Website-ID zurück."""
        site = await self.detect_site()
        # Geprüft wird mit genau dem Zugriff, den die Integration braucht: Bestellungen lesen. Die Website-
        # Eigenschaften würden eine zusätzliche Berechtigung verlangen, die wir gar nicht benötigen.
        await self.search_orders(datetime.now(timezone.utc) - timedelta(days=1), limit=1)
        return site

    async def search_orders(self, since: datetime, until: datetime | None = None, *, limit: int | None = None) -> list[dict]:
        """Bestellungen nach Kaufdatum, älteste zuerst. Stornierte Bestellungen werden mitgeliefert (Status prüfen)."""
        conditions: list[dict] = [{"purchasedDate": {"$gte": _utc(since)}}]
        if until is not None:
            conditions.append({"purchasedDate": {"$lt": _utc(until)}})
        body: dict[str, Any] = {
            "search": {
                # Wix verlangt für $and mindestens zwei Bedingungen; mit nur einer steht sie allein im Filter.
                "filter": conditions[0] if len(conditions) == 1 else {"$and": conditions},
                "sort": [{"fieldName": "purchasedDate", "order": "ASC"}],
                "cursorPaging": {"limit": min(PAGE_SIZE, limit) if limit else PAGE_SIZE},
            }
        }
        orders: list[dict] = []
        for _ in range(MAX_PAGES):
            data = await self._json("POST", "/ecom/v1/orders/search", json=body)
            orders.extend(o for o in data.get("orders", []) if isinstance(o, dict))
            if limit and len(orders) >= limit:
                return orders[:limit]
            meta = data.get("metadata") or {}
            cursor = (meta.get("cursors") or {}).get("next")
            if not meta.get("hasNext") or not cursor:
                return orders
            # Der Cursor trägt Filter und Sortierung der ersten Anfrage bereits in sich.
            body = {"search": {"cursorPaging": {"limit": body["search"]["cursorPaging"]["limit"], "cursor": cursor}}}
        raise WixError("Zu viele Seiten bei der Abfrage der Bestellungen")

    async def list_event_orders(
        self, since: datetime, until: datetime | None = None, *, limit: int | None = None
    ) -> list[dict]:
        """Ticketbestellungen aus Wix Events (eigene Schnittstelle), älteste zuerst.

        Die Schnittstelle kann nicht nach Datum filtern. Wir lesen deshalb die neuesten zuerst
        und hören auf, sobald die Bestellungen älter sind als der gewünschte Zeitraum.
        """
        found: list[dict] = []
        offset = 0
        for _ in range(MAX_PAGES):
            params = [("fieldset", f) for f in ("DETAILS", "INVOICE", "FORM", "TICKETS")]
            params += [("sort", "created:desc"), ("limit", str(PAGE_SIZE)), ("offset", str(offset))]
            data = await self._json("GET", "/events/v1/orders", params=params)
            page = [o for o in data.get("orders", []) if isinstance(o, dict)]
            reached_older = False
            for order in page:
                created = _parse_time(order.get("created"))
                if created is None:
                    continue
                if created < since:
                    reached_older = True
                elif until is None or created < until:
                    found.append(order)
            if reached_older or len(page) < PAGE_SIZE:
                break
            offset += len(page)
        else:
            raise WixError("Zu viele Seiten bei der Abfrage der Ticketbestellungen")
        found.sort(key=lambda o: o.get("created") or "")
        return found[:limit] if limit else found

    async def list_payments(self, order_ids: list[str]) -> dict[str, list[dict]]:
        """Zahlungen je Bestellung (Wix eCommerce Order Transactions). Die Zahlart steht nicht in der Bestellung selbst."""
        result: dict[str, list[dict]] = {}
        for start in range(0, len(order_ids), 50):
            data = await self._json("POST", "/ecom/v1/payments/list-by-ids", json={"orderIds": order_ids[start:start + 50]})
            for entry in data.get("orderTransactions", []):
                if isinstance(entry, dict) and entry.get("orderId"):
                    result[str(entry["orderId"])] = [p for p in entry.get("payments", []) if isinstance(p, dict)]
        return result

    async def locate_event_order(self, order_number: str, created: str) -> str:
        """Kennung der Veranstaltung zu einer Ticketbestellung (für Bestellungen, bei denen sie nicht gespeichert ist)."""
        day = _parse_time(created)
        if day is None:
            return ""
        for order in await self.list_event_orders(day - timedelta(days=1), day + timedelta(days=2)):
            if str(order.get("orderNumber")) == order_number:
                return str(order.get("eventId") or "")
        return ""

    async def locate_shop_order(self, number: str, created: str) -> str:
        """Kennung einer Shop-Bestellung in Wix zur Bestellnummer."""
        day = _parse_time(created)
        if day is None:
            return ""
        for order in await self.search_orders(day - timedelta(days=1), day + timedelta(days=2)):
            if str(order.get("number")) == number:
                return str(order.get("id") or "")
        return ""

    async def mark_event_order_paid(self, event_id: str, order_number: str) -> None:
        """Ticketbestellung (Vorkasse, "OFFLINE_PENDING") in Wix Events als bezahlt markieren."""
        await self._json("POST", f"/events/v1/events/{event_id}/orders/confirm", json={"orderNumber": [order_number]})

    async def mark_shop_order_paid(self, order_id: str) -> None:
        """Offene Zahlung einer Shop-Bestellung in Wix eCommerce auf "genehmigt" setzen (bucht kein Geld, ändert nur den Eintrag)."""
        payments = (await self.list_payments([order_id])).get(order_id, [])
        if not payments:
            raise WixError("Zur Bestellung gibt es in Wix keine Zahlung")
        status = [str((p.get("regularPaymentDetails") or {}).get("status") or "") for p in payments]
        if "APPROVED" in status and not any(s in OPEN_PAYMENT for s in status):
            return  # in Wix schon bezahlt
        opened = [p for p, s in zip(payments, status) if s in OPEN_PAYMENT and p.get("id")]
        if not opened:
            raise WixError("Keine offene Zahlung an der Bestellung")
        for payment in opened:
            await self._json(
                "POST", f"/ecom/v1/payments/{payment['id']}/orders/{order_id}/update-payment-transaction-status",
                json={"status": "APPROVED"})

    async def get_event(self, event_id: str) -> dict | None:
        """Veranstaltung mit Titel und Termin. None, wenn Wix sie nicht liefert (die Bestellung wird dann zum Entwurf)."""
        try:
            return await self._json("GET", f"/events/v3/events/{event_id}", params=[("fieldset", "DETAILS")])
        except WixAuthError:
            raise
        except WixError as err:
            _LOGGER.warning("Veranstaltung %s nicht lesbar: %s", event_id, err)
            return None

    async def list_forms(self) -> list[dict]:
        """Formulare der Website (Wix Forms), für die Zuordnung in den Einstellungen."""
        body = {"query": {"cursorPaging": {"limit": PAGE_SIZE}}, "namespace": FORMS_NAMESPACE}
        data = await self._json("POST", "/form-schema-service/v4/forms/query", json=body)
        return [f for f in data.get("forms", []) if isinstance(f, dict)]

    async def list_submissions(self, form_id: str, since: datetime | None = None, *, limit: int | None = None) -> list[dict]:
        """Einsendungen eines Formulars, neueste zuerst. Mit `since` nur Einsendungen ab diesem Zeitpunkt."""
        conditions: dict[str, Any] = {"namespace": {"$eq": FORMS_NAMESPACE}, "formId": {"$eq": form_id}}
        if since is not None:
            conditions["createdDate"] = {"$gte": _utc(since)}
        body: dict[str, Any] = {"query": {"filter": conditions, "sort": [{"fieldName": "createdDate", "order": "DESC"}],
                                          "cursorPaging": {"limit": min(PAGE_SIZE, limit) if limit else PAGE_SIZE}}}
        found: list[dict] = []
        for _ in range(MAX_PAGES):
            data = await self._json("POST", "/form-submission-service/v4/submissions/namespace/query", json=body)
            found.extend(s for s in data.get("submissions", []) if isinstance(s, dict))
            if limit and len(found) >= limit:
                return found[:limit]
            meta = data.get("pagingMetadata") or data.get("metadata") or {}
            cursor = (meta.get("cursors") or {}).get("next")
            if not meta.get("hasNext") or not cursor:
                return found
            body = {"query": {"cursorPaging": {"limit": PAGE_SIZE, "cursor": cursor}}}
        raise WixError("Zu viele Seiten bei der Abfrage der Formulareinsendungen")

    async def query_items(self, collection: str, filter_: dict | None = None) -> list[dict]:
        """Alle Einträge einer CMS-Sammlung (Wix Data), jeweils die Felder des Eintrags samt `_id`."""
        found: list[dict] = []
        body: dict[str, Any] = {"dataCollectionId": collection, "query": {"cursorPaging": {"limit": 1000}}}
        if filter_:
            body["query"]["filter"] = filter_
        for _ in range(MAX_PAGES):
            data = await self._json("POST", "/wix-data/v2/items/query", json=body)
            for item in data.get("dataItems", []):
                if isinstance(item, dict) and isinstance(item.get("data"), dict):
                    found.append({**item["data"], "_id": item.get("id") or item["data"].get("_id")})
            meta = data.get("pagingMetadata") or {}
            cursor = (meta.get("cursors") or {}).get("next")
            if not meta.get("hasNext") or not cursor:
                return found
            body = {"dataCollectionId": collection, "query": {"cursorPaging": {"limit": 1000, "cursor": cursor}}}
        raise WixError(f"Zu viele Seiten bei der Abfrage der Sammlung {collection}")

    async def set_item_fields(self, collection: str, item_id: str, fields: dict[str, Any], *, only_if: dict | None = None) -> bool:
        """Setzt einzelne Felder eines Eintrags, alle anderen bleiben unverändert (PATCH, kein Ersetzen).

        Mit `only_if` (ein Filter, etwa {"status": "frei"}) wird nur geschrieben, wenn der Eintrag noch so aussieht;
        so überschreibt der Abgleich keine Buchung, die gerade eingegangen ist. Gibt zurück, ob geschrieben wurde.
        """
        body: dict[str, Any] = {
            "dataCollectionId": collection,
            "patch": {"dataItemId": item_id, "fieldModifications": [
                {"fieldPath": name, "action": "SET_FIELD", "setFieldOptions": {"value": value}}
                for name, value in fields.items()]}}
        if only_if:
            body["condition"] = {"filter": only_if}
        try:
            await self._json("PATCH", f"/wix-data/v2/items/{item_id}", json=body)
        except WixError as err:
            if only_if and err.status in (400, 404, 409, 412):  # Bedingung nicht erfüllt: der Eintrag hat sich inzwischen geändert
                return False
            raise
        return True

    async def insert_item(self, collection: str, data: dict[str, Any]) -> str:
        """Legt einen Eintrag in einer CMS-Sammlung an und gibt seine ID zurück."""
        body = {"dataCollectionId": collection, "dataItem": {"data": data}}
        result = await self._json("POST", "/wix-data/v2/items", json=body)
        item = result.get("dataItem") if isinstance(result.get("dataItem"), dict) else {}
        return str(item.get("id") or (item.get("data") or {}).get("_id") or "")

    async def list_services(self) -> list[dict]:
        """Buchungsservices (Wix Bookings) mit Name und Dauer, für die Zuordnung der Themen."""
        found: list[dict] = []
        body: dict[str, Any] = {"query": {"cursorPaging": {"limit": PAGE_SIZE}}}
        for _ in range(MAX_PAGES):
            data = await self._json("POST", "/bookings/v2/services/query", json=body)
            found.extend(s for s in data.get("services", []) if isinstance(s, dict))
            meta = data.get("pagingMetadata") or {}
            cursor = (meta.get("cursors") or {}).get("next")
            if not meta.get("hasNext") or not cursor:
                break
            body = {"query": {"cursorPaging": {"limit": PAGE_SIZE, "cursor": cursor}}}
        return found

    async def _json(self, method: str, path: str, *, site: bool = True, **kwargs: Any) -> dict:
        headers = {"Authorization": self._api_key, "Accept": "application/json"}
        if site and self.site_id:
            headers["wix-site-id"] = self.site_id
        try:
            async with self._session.request(
                method, f"{API_URL}{path}", headers=headers, timeout=TIMEOUT, **kwargs
            ) as response:
                body = await response.read()
                status = response.status
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise WixError(f"Wix nicht erreichbar: {type(err).__name__}") from err
        if status >= 400:
            detail = body[:300].decode("utf-8", "replace")
            # Die Antwort enthält nie den Schlüssel; sie sagt aber, welche Berechtigung oder welche Website fehlt.
            _LOGGER.warning("Wix lehnt %s %s ab (Status %s): %s", method, path, status, detail)
            if status in (401, 403):
                raise WixAuthError(f"Wix verweigert den Zugriff auf {path} (Status {status}): {detail}", status)
            raise WixError(f"Wix meldet Fehler {status}: {detail}", status)
        try:
            return json.loads(body) if body else {}
        except ValueError as err:
            raise WixError("Wix hat keine gültige Antwort geliefert") from err


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _utc(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("Zeitpunkt braucht eine Zeitzone")
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
