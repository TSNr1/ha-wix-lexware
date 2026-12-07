"""Zugriff auf die Lexware-Office-API (https://api.lexware.io/v1)."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

API_URL = "https://api.lexware.io/v1"
MIN_INTERVAL = 0.55  # die API erlaubt höchstens 2 Anfragen pro Sekunde
MAX_RETRIES = 3
TIMEOUT = aiohttp.ClientTimeout(total=30)


class LexwareError(Exception):
    """Lexware hat die Anfrage abgelehnt oder war nicht erreichbar."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class LexwareAuthError(LexwareError):
    """Der API-Schlüssel wurde abgelehnt."""


class LexwareClient:
    def __init__(self, session: aiohttp.ClientSession, api_key: str) -> None:
        self._session = session
        self._api_key = api_key
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def profile(self) -> dict:
        """Firmenprofil. Taugt zum Prüfen des API-Schlüssels."""
        return await self._json("GET", "/profile")

    async def find_customers(self, *, email: str = "", name: str = "") -> list[dict]:
        """Kunden in Lexware nach E-Mail oder Name. Lexware sucht nach Teilstücken (mindestens 3 Zeichen),
        die genaue Prüfung macht der Aufrufer."""
        params = [("customer", "true")]
        if email:
            params.append(("email", email))
        if name:
            params.append(("name", name))
        found: list[dict] = []
        for page in range(3):
            data = await self._json("GET", "/contacts", params=[*params, ("page", str(page))])
            found.extend(item for item in data.get("content", []) if isinstance(item, dict) and not item.get("archived"))
            if data.get("last", True):
                break
        return found

    async def get_contact(self, contact_id: str) -> dict:
        return await self._json("GET", f"/contacts/{contact_id}")

    async def create_contact(self, payload: dict) -> str:
        created = await self._json("POST", "/contacts", json=payload)
        return str(created["id"])

    async def find_article(self, number: str) -> tuple[str, str, str, str]:
        """(ID, Typ, Bezeichnung, Beschreibung) des Artikels mit dieser Artikelnummer, leer wenn es ihn nicht gibt.
        Typ ist SERVICE oder PRODUCT."""
        data = await self._json("GET", "/articles", params=[("articleNumber", number)])
        content = [a for a in data.get("content", []) if isinstance(a, dict) and a.get("articleNumber") == number]
        if not content:
            return "", "", "", ""
        found = content[0]
        return (str(found["id"]), str(found.get("type") or "").upper(),
                str(found.get("title") or "").strip(), str(found.get("description") or "").strip())

    async def create_article(self, payload: dict) -> str:
        created = await self._json("POST", "/articles", json=payload)
        return str(created["id"])

    async def create_invoice(self, payload: dict, finalize: bool) -> dict:
        # Ohne finalize entsteht ein Entwurf. Einen bestehenden Entwurf kann die API nicht fertigstellen.
        params = {"finalize": "true"} if finalize else None
        return await self._json("POST", "/invoices", json=payload, params=params)

    async def get_invoice(self, invoice_id: str) -> dict:
        return await self._json("GET", f"/invoices/{invoice_id}")

    async def get_invoice_pdf(self, invoice_id: str) -> bytes:
        data = await self._request("GET", f"/invoices/{invoice_id}/file", accept="application/pdf")
        if not data.startswith(b"%PDF"):
            raise LexwareError("Lexware hat kein PDF geliefert")
        return data

    async def _json(self, method: str, path: str, **kwargs: Any) -> dict:
        import json

        data = await self._request(method, path, accept="application/json", **kwargs)
        try:
            return json.loads(data)
        except ValueError as err:
            raise LexwareError("Lexware hat keine gültige Antwort geliefert") from err

    async def _request(self, method: str, path: str, *, accept: str, **kwargs: Any) -> bytes:
        headers = {"Authorization": f"Bearer {self._api_key}", "Accept": accept}
        for attempt in range(1, MAX_RETRIES + 1):
            async with self._lock:  # Abstand halten, auch wenn mehrere Bestellungen gleichzeitig ankommen
                wait = MIN_INTERVAL - (time.monotonic() - self._last)
                if wait > 0:
                    await asyncio.sleep(wait)
                try:
                    async with self._session.request(
                        method, f"{API_URL}{path}", headers=headers, timeout=TIMEOUT, **kwargs
                    ) as response:
                        self._last = time.monotonic()
                        body = await response.read()
                        status = response.status
                        retry_after = response.headers.get("Retry-After")
                except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                    self._last = time.monotonic()
                    raise LexwareError(f"Lexware nicht erreichbar: {type(err).__name__}") from err
            if status == 429 and attempt < MAX_RETRIES:
                await asyncio.sleep(float(retry_after) if retry_after and retry_after.isdigit() else 1.0)
                continue
            if status in (401, 403):
                raise LexwareAuthError("Der API-Schlüssel wurde abgelehnt", status)
            if status >= 400:
                raise LexwareError(f"Lexware meldet Fehler {status}: {body[:300].decode('utf-8', 'replace')}", status)
            return body
        raise LexwareError("Lexware ist überlastet (zu viele Anfragen)", 429)
