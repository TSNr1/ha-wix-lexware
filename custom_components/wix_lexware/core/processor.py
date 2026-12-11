"""Verarbeitet Bestellungen Schritt für Schritt: Rechnung anlegen, Nummer lesen, PDF laden.

Jeder Schritt wird im Ablaufprotokoll festgehalten. Schlägt ein späterer Schritt fehl, legt ein erneuter
Versuch die Rechnung nicht noch einmal an, sondern macht beim fehlenden Schritt weiter.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date
from decimal import Decimal
from typing import Awaitable, Callable, Protocol

from .ledger import DELETED, DRAFT, ERROR, INVOICED, PENDING, REJECTED, SKIPPED, WORKING, Entry, Ledger
from .articles import ArticleRef, article_type, new_article
from .contacts import address_differs, company_name, emails_of, mentions_address, new_contact, norm
from .lexware import InvoiceSettings, build_invoice
from .models import Order, local_day, parse_order

_LOGGER = logging.getLogger(__name__)

MODE_AUTO = "auto"        # Rechnung sofort fertigstellen
MODE_APPROVE = "approve"  # erst in Home Assistant freigeben, dann fertigstellen
MODES = (MODE_AUTO, MODE_APPROVE)


class InvoiceClient(Protocol):
    async def create_invoice(self, payload: dict, finalize: bool, preceding_id: str = "") -> dict: ...
    async def get_invoice(self, invoice_id: str) -> dict: ...
    async def find_customers(self, *, email: str = "", name: str = "") -> list[dict]: ...
    async def get_contact(self, contact_id: str) -> dict: ...
    async def create_contact(self, payload: dict) -> str: ...
    async def find_article(self, number: str) -> ArticleRef | None: ...
    async def create_article(self, payload: dict) -> str: ...
    async def update_article_price(self, article_id: str, amount: float, vatfree: bool) -> None: ...
    async def get_invoice_pdf(self, invoice_id: str) -> bytes: ...


class Processor:
    def __init__(
        self, ledger: Ledger, client: InvoiceClient, settings: InvoiceSettings, mode: str,
        persist: Callable[[], Awaitable[None]],
        save_pdf: Callable[[str, bytes], Awaitable[str]],
        notify: Callable[[str, str], Awaitable[None]],
        start_date: date | None = None,
        test_mode: bool = False,
        test_from: date | None = None,
        test_to: date | None = None,
        after_invoice: Callable[..., Awaitable[None]] | None = None,
        booking_invoice: Callable[[Entry], Awaitable[tuple[dict, str]]] | None = None,
    ) -> None:
        self.ledger = ledger
        self.client = client
        self.settings = settings
        self.mode = mode
        self.start_date = start_date
        self.test_mode = test_mode
        self.test_from = test_from
        self.test_to = test_to
        self._persist = persist
        self._save_pdf = save_pdf
        self._notify = notify
        self._after_invoice = after_invoice  # wird aufgerufen, wenn eine echte Rechnung fertig ist (zum Beispiel für die Mail)
        self._booking_invoice = booking_invoice  # baut die Rechnung zu einer Terminbuchung: (Auftrag, ID des Angebots)
        self._lock = asyncio.Lock()

    async def receive(self, order: Order, order_data: dict) -> tuple[Entry, bool]:
        """Nimmt eine Bestellung an. Bekannte Bestellungen werden nicht noch einmal verarbeitet (neu = False)."""
        entry, new = self.ledger.register(order, order_data)
        if not new:
            return entry, False
        if self.test_mode:
            # Testmodus: nur Entwurf, ohne Freigabe und ohne Startdatum; stattdessen gilt der Testzeitraum.
            # Entwürfe lassen sich in Lexware löschen. Auch ausgelassene Bestellungen sind Testeinträge.
            entry.test = True
            day = local_day(order.created, self.settings.timezone)
            if (self.test_from and day < self.test_from) or (self.test_to and day > self.test_to):
                entry.order = {}
                entry.set(SKIPPED, f"Bestellung vom {day.isoformat()} liegt außerhalb des Testzeitraums")
            await self._persist()
            return entry, True
        day = local_day(order.created, self.settings.timezone)
        if self.start_date is not None and day < self.start_date:
            # Vor dem Startdatum: schon von Hand erledigt oder bewusst ausgelassen. Nur der Schlüssel bleibt,
            # damit eine erneute Meldung erkannt wird; die Kundendaten werden gar nicht erst gespeichert.
            entry.order = {}
            entry.set(SKIPPED, f"Bestellung vom {day.isoformat()} liegt vor dem Startdatum {self.start_date.isoformat()}")
            await self._persist()
            return entry, True
        if order.review:
            # Nicht eindeutig: nur ein Entwurf, ohne Freigabe-Schritt. Fertigstellen macht ein Mensch in Lexware.
            await self._persist()
            await self._notify(
                "Rechnungsentwurf bitte prüfen",
                f"{order.customer.name}, {order.key}: {order.review}. In Lexware liegt ein Entwurf, "
                f"den du prüfst und selbst fertigstellst.")
        elif self.mode == MODE_APPROVE:
            entry.set(PENDING)
            await self._persist()
            await self._notify(
                "Neue Bestellung wartet auf Freigabe",
                f"{order.customer.name}: {len(order.items)} Position(en), {order.key}. "
                f"Freigeben mit wix_lexware.approve_order.")
        else:
            await self._persist()
        return entry, True

    async def process(self, key: str) -> Entry:
        """Legt die Rechnung an und führt offene Schritte aus. Fehler landen im Ablaufprotokoll."""
        async with self._lock:
            entry = self._entry(key)
            if entry.state in (INVOICED, DRAFT, REJECTED, SKIPPED):
                return entry
            entry.set(WORKING)
            await self._persist()
            try:
                order = parse_order(entry.order)
                booked = order.source == "inhouse" and self._booking_invoice is not None
                # Testbestellungen und unklare Bestellungen werden nie fertiggestellt, es bleibt beim Entwurf.
                if booked:
                    # Rechnung zu einer Terminbuchung: Kunde, Positionen und Preise kommen aus dem Angebot in Lexware.
                    if not entry.invoice_id:
                        payload, preceding = await self._booking_invoice(entry)
                        created = await self.client.create_invoice(
                            payload, not (entry.test or entry.draft_only or order.review), preceding)
                        entry.invoice_id = str(created["id"])
                        await self._persist()
                elif not entry.invoice_id and not entry.contact_id:
                    # Kunden entstehen nur bei eindeutiger Bestellung: ein Mensch legt sie sonst beim Fertigstellen selbst an.
                    wish = "Der Kunde schreibt etwas zur Adresse: " + order.note.replace("\n", " ")[:200] if mentions_address(order.note) else ""
                    entry.contact_id, unclear = await self._resolve_contact(order, create=not (entry.test or order.review or wish))
                    unclear = "; ".join(x for x in (unclear, wish) if x)
                    if unclear:
                        entry.draft_only = True
                        await self._notify("Rechnungsentwurf bitte prüfen", f"{order.customer.name}, {order.key}: {unclear}. "
                                           f"In Lexware liegt ein Entwurf, den du prüfst und selbst fertigstellst.")
                    await self._persist()
                if not booked and not entry.invoice_id:
                    articles, problems = await self._resolve_articles(order, create=not entry.test)
                    if problems:
                        entry.draft_only = True
                        await self._notify("Rechnungsentwurf bitte prüfen", f"{order.customer.name}, {order.key}: {problems}. "
                                           f"In Lexware liegt ein Entwurf, den du prüfst und selbst fertigstellst.")
                    finalize = not (entry.test or entry.draft_only or order.review)
                    created = await self.client.create_invoice(
                        build_invoice(order, self.settings, entry.contact_id, articles), finalize)
                    entry.invoice_id = str(created["id"])
                    await self._persist()
                finalize = not (entry.test or entry.draft_only or order.review)
                if finalize and not entry.invoice_number:
                    invoice = await self.client.get_invoice(entry.invoice_id)
                    entry.invoice_number = str(invoice.get("voucherNumber") or "")
                    await self._persist()
                if finalize and not entry.pdf_path:
                    pdf = await self.client.get_invoice_pdf(entry.invoice_id)
                    entry.pdf_path = await self._save_pdf(entry.invoice_number or entry.invoice_id, pdf)
                entry.set(INVOICED if finalize else DRAFT)
            except Exception as err:  # noqa: BLE001 - jeder Fehler soll im Protokoll landen, nicht den Webhook zerstören
                _LOGGER.warning("Bestellung %s konnte nicht verarbeitet werden: %s", key, err)
                entry.set(ERROR, str(err))
                await self._persist()
                await self._notify("Rechnung fehlgeschlagen", f"{key}: {err}")
                return entry
            await self._persist()
            if entry.state == INVOICED and self._after_invoice is not None:
                try:
                    await self._after_invoice(entry)
                except Exception as err:  # noqa: BLE001 - was nach der Rechnung kommt, darf sie nicht ungültig machen
                    _LOGGER.warning("Schritt nach der Rechnung %s fehlgeschlagen: %s", key, err)
            return entry

    async def _resolve_articles(self, order: Order, *, create: bool) -> tuple[dict[str, ArticleRef], str]:
        """Artikel in Lexware zu den Positionen: ({Artikelnummer: Artikel}, Hinweis). Fehlende Artikel entstehen nur,
        wenn `create` gesetzt ist (nicht im Testmodus). Ohne Artikel bleibt die Position eine freie Position. Der
        Hinweis ist leer, wenn alles passt, und nennt sonst den Grund für einen Entwurf (zum Beispiel eine
        Zusatzleistung, die es in Lexware nicht gibt)."""
        found: dict[str, ArticleRef] = {}
        problems: list[str] = []
        vatfree = self.settings.vatfree_when_zero and order.tax_rate == 0
        for item in order.items:
            if item.addon_number and item.addon_number not in found:
                addon = await self.client.find_article(item.addon_number)
                if addon is None or not addon.price or addon.price <= 0:
                    problems.append(f"Artikel {item.addon_number} fehlt in Lexware oder hat keinen Preis")
                elif addon.price >= float(item.unit_gross):
                    problems.append(f"Preis in Wix ({item.unit_gross}) ist nicht höher als {item.addon_number} ({addon.price})")
                else:
                    found[item.addon_number] = addon
            if not item.article_number or item.article_number in found:
                continue
            ref = await self.client.find_article(item.article_number)
            if ref and ref.type and ref.type != article_type(order):
                # Es gibt die Nummer schon, aber als anderer Typ (Produkt statt Service). Dann bleibt die Position frei.
                _LOGGER.warning("Artikel %s ist in Lexware vom Typ %s, erwartet %s", item.article_number, ref.type, article_type(order))
                continue
            base = item.unit_gross - (Decimal(str(found[item.addon_number].price)) if item.addon_number in found else 0)
            if ref is None and create:
                article = new_article(order, item, vatfree, price=base)
                ref = ArticleRef(id=await self.client.create_article(article), type=article["type"],
                                 title=article["title"], price=float(base))
            elif ref and create and self.settings.sync_prices and not item.discount and ref.price != float(base):
                try:
                    await self.client.update_article_price(ref.id, float(base), vatfree)
                    ref = ArticleRef(id=ref.id, type=ref.type, title=ref.title, description=ref.description, price=float(base))
                except Exception as err:  # noqa: BLE001 - ein nicht angepasster Preis darf die Rechnung nicht aufhalten
                    _LOGGER.warning("Preis von Artikel %s nicht angepasst: %s", item.article_number, err)
            if ref:
                found[item.article_number] = ref
        return found, "; ".join(dict.fromkeys(problems))

    async def _resolve_contact(self, order: Order, *, create: bool) -> tuple[str, str]:
        """Kunde in Lexware: (Kontakt-ID, Hinweis). Ohne ID wird die Adresse nur auf die Rechnung geschrieben.

        Der Hinweis ist leer, wenn alles eindeutig ist, und nennt sonst den Grund für einen Entwurf. Neue Kunden
        entstehen nur, wenn `create` gesetzt ist (nicht im Testmodus, denn Kunden lassen sich nicht so leicht löschen
        wie Entwürfe).
        """
        customer = order.customer
        if customer.company:
            wanted = norm(customer.company)
            matches = [c for c in await self.client.find_customers(name=customer.company) if company_name(c) == wanted] \
                if len(wanted) >= 3 else []
            what = f"Firma {customer.company}"
        else:
            matches = []
            if "@" in customer.email and len(customer.email) >= 3:
                wanted = norm(customer.email)
                for found in await self.client.find_customers(email=customer.email):
                    emails = emails_of(found) or emails_of(await self.client.get_contact(str(found["id"])))
                    if wanted in emails:
                        matches.append(found)
            what = f"E-Mail {customer.email}"
        if len(matches) == 1:
            found = matches[0]
            contact = found if "addresses" in found else await self.client.get_contact(str(found["id"]))
            return str(found["id"]), address_differs(customer, contact)
        if len(matches) > 1:
            return "", f"In Lexware gibt es mehrere Kunden zu {what}"
        if not create:
            return "", ""
        return await self.client.create_contact(new_contact(customer)), ""

    async def set_test_mode(self, on: bool) -> list[str]:
        """Schaltet den Testmodus um. Beim Ausschalten werden die Testbestellungen vergessen (Schlüssel kommen zurück)."""
        self.test_mode = on
        forgotten = [] if on else self.ledger.forget_test_entries()
        await self._persist()
        return forgotten

    async def approve(self, key: str) -> Entry:
        entry = self._entry(key)
        if entry.state != PENDING:
            raise ValueError(f"Bestellung {key} wartet nicht auf Freigabe (Zustand: {entry.state})")
        return await self.process(key)

    async def reject(self, key: str) -> Entry:
        entry = self._entry(key)
        if entry.state != PENDING:
            raise ValueError(f"Bestellung {key} wartet nicht auf Freigabe (Zustand: {entry.state})")
        entry.set(REJECTED)
        await self._persist()
        return entry

    async def retry(self, key: str) -> Entry:
        entry = self._entry(key)
        if entry.state not in (ERROR, DELETED):
            raise ValueError(f"Bestellung {key} ist nicht fehlgeschlagen und kein gelöschter Entwurf (Zustand: {entry.state})")
        return await self.process(key)

    async def sync_drafts(self) -> list[str]:
        """Fragt bei Lexware nach, was aus den Entwürfen geworden ist. Fertiggestellt: Nummer und PDF übernehmen, die Mail
        wartet dann auf die Bestätigung. Gelöscht: Zustand *Entwurf gelöscht*. Nichts davon legt etwas neu an."""
        changed: list[str] = []
        async with self._lock:
            for entry in list(self.ledger.in_state(DRAFT)):
                if entry.test or not entry.invoice_id:
                    continue
                try:
                    invoice = await self.client.get_invoice(entry.invoice_id)
                except Exception as err:  # noqa: BLE001 - Lexware nicht erreichbar: beim nächsten Mal wieder
                    if getattr(err, "status", None) == 404:
                        entry.invoice_id, entry.invoice_number, entry.pdf_path = "", "", ""
                        entry.set(DELETED)
                        await self._persist()
                        changed.append(entry.key)
                    else:
                        _LOGGER.warning("Entwurf zu %s bei Lexware nicht abrufbar: %s", entry.key, err)
                    continue
                status = str(invoice.get("voucherStatus") or "")
                if not status or status == "draft":
                    continue
                try:
                    pdf = await self.client.get_invoice_pdf(entry.invoice_id)
                    entry.invoice_number = str(invoice.get("voucherNumber") or "")
                    entry.pdf_path = await self._save_pdf(entry.invoice_number or entry.invoice_id, pdf)
                except Exception as err:  # noqa: BLE001 - beim nächsten Abgleich noch einmal
                    _LOGGER.warning("PDF zum fertigen Entwurf %s nicht abrufbar: %s", entry.key, err)
                    continue
                entry.set(INVOICED)
                await self._persist()
                changed.append(entry.key)
                if self._after_invoice is not None:
                    try:
                        await self._after_invoice(entry, hold=True)
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.warning("Mail zu %s nicht vorbereitet: %s", entry.key, err)
        return changed

    def _entry(self, key: str) -> Entry:
        entry = self.ledger.entries.get(key)
        if entry is None:
            raise KeyError(f"Unbekannte Bestellung: {key}")
        return entry
