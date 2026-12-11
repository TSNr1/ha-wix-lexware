"""Zugriff auf die Lexware-Office-API (https://api.lexware.io/v1)."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import aiohttp

from .core.articles import ArticleRef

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

    async def find_article(self, number: str) -> ArticleRef | None:
        """Der Artikel mit dieser Artikelnummer, None wenn es ihn nicht gibt.

        Leerzeichen am Rand und die Schreibweise zählen nicht. Findet der Filter von Lexware nichts (er vergleicht
        exakt), durchsucht die Integration die Artikelliste selbst. Sonst bliebe ein Leerzeichen hinter der Nummer in
        Lexware unbemerkt und die Position ohne Artikel.
        """
        def same(article: Any) -> bool:
            return isinstance(article, dict) and str(article.get("articleNumber") or "").strip().casefold() == wanted

        wanted = number.strip().casefold()
        data = await self._json("GET", "/articles", params=[("articleNumber", number)])
        content = [a for a in data.get("content", []) if same(a)]
        page = 0
        while not content and wanted:
            data = await self._json("GET", "/articles", params=[("page", str(page)), ("size", "250")])
            content = [a for a in data.get("content", []) if same(a)]
            page += 1
            if page >= min(int(data.get("totalPages") or 1), 20):
                break
        if not content:
            return None
        found = content[0]
        return _article_ref(found)

    async def list_articles(self) -> list[ArticleRef]:
        """Alle Artikel in Lexware (für die Auswahl in den Einstellungen), nach Titel sortiert."""
        found: list[dict] = []
        for page in range(20):
            data = await self._json("GET", "/articles", params=[("page", str(page)), ("size", "250")])
            found.extend(a for a in data.get("content", []) if isinstance(a, dict) and a.get("id"))
            if page + 1 >= int(data.get("totalPages") or 1):
                break
        refs = [_article_ref(a) for a in found]
        return sorted(refs, key=lambda r: r.title.casefold())

    async def get_article(self, article_id: str) -> ArticleRef:
        return _article_ref(await self._json("GET", f"/articles/{article_id}"))

    async def create_quotation(self, payload: dict, finalize: bool) -> dict:
        """Angebot anlegen. Ohne finalize entsteht ein Entwurf."""
        params = {"finalize": "true"} if finalize else None
        return await self._json("POST", "/quotations", json=payload, params=params)

    async def get_quotation(self, quotation_id: str) -> dict:
        return await self._json("GET", f"/quotations/{quotation_id}")

    async def get_quotation_pdf(self, quotation_id: str) -> bytes:
        """PDF eines fertigen Angebots. Bei Angeboten muss das Dokument erst erzeugt werden (document-file)."""
        data = await self._request("GET", f"/quotations/{quotation_id}/file", accept="application/pdf")
        if not data.startswith(b"%PDF"):
            raise LexwareError("Lexware hat kein PDF geliefert")
        return data

    async def update_article_price(self, article_id: str, amount: float, vatfree: bool) -> None:
        """Setzt den Verkaufspreis eines Artikels. Lexware verlangt dafür den ganzen Artikel samt Versionsstand."""
        article = await self._json("GET", f"/articles/{article_id}")
        price = dict(article.get("price") or {})
        rate = float(price.get("taxRate") or 0)
        factor = 1 + rate / 100
        if vatfree:
            net, gross = amount, round(amount * factor, 2)
            price["leadingPrice"] = "NET"
        else:
            net, gross = round(amount / factor, 2), amount
            price["leadingPrice"] = "GROSS"
        price["netPrice"], price["grossPrice"] = net, gross
        body = {k: v for k, v in article.items() if k not in ("id", "organizationId", "createdDate", "updatedDate")}
        body["price"] = price
        await self._json("PUT", f"/articles/{article_id}", json=body)

    async def create_article(self, payload: dict) -> str:
        created = await self._json("POST", "/articles", json=payload)
        return str(created["id"])

    async def create_invoice(self, payload: dict, finalize: bool, preceding_id: str = "") -> dict:
        # Ohne finalize entsteht ein Entwurf. Einen bestehenden Entwurf kann die API nicht fertigstellen.
        # Mit preceding_id (ID eines Angebots) ist die Rechnung die Folge dieses Belegs.
        params = {"finalize": "true"} if finalize else {}
        if preceding_id:
            params["precedingSalesVoucherId"] = preceding_id
        params = params or None
        return await self._json("POST", "/invoices", json=payload, params=params)

    async def get_invoice(self, invoice_id: str) -> dict:
        return await self._json("GET", f"/invoices/{invoice_id}")

    async def get_payment(self, voucher_id: str) -> dict:
        """Zahlungsstand eines Belegs (nur lesen): paymentStatus, openAmount, paymentItems."""
        return await self._json("GET", f"/payments/{voucher_id}")

    async def list_event_subscriptions(self) -> list[dict]:
        data = await self._json("GET", "/event-subscriptions")
        return [s for s in data.get("content", []) if isinstance(s, dict)]

    async def create_event_subscription(self, event_type: str, callback_url: str) -> str:
        created = await self._json("POST", "/event-subscriptions", json={"eventType": event_type, "callbackUrl": callback_url})
        return str(created.get("id") or "")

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


def _article_ref(found: dict) -> ArticleRef:
    price = found.get("price") or {}
    amount = price.get("grossPrice") if price.get("grossPrice") is not None else price.get("netPrice")
    net = price.get("netPrice")
    rate = price.get("taxRate")
    return ArticleRef(
        id=str(found["id"]), type=str(found.get("type") or "").upper(), title=str(found.get("title") or "").strip(),
        description=str(found.get("description") or "").strip(), price=float(amount) if amount is not None else None,
        net=float(net) if net is not None else None, tax_rate=float(rate) if rate is not None else None,
        unit=str(found.get("unitName") or "").strip(), number=str(found.get("articleNumber") or "").strip(),
        note=str(found.get("note") or "").strip())
