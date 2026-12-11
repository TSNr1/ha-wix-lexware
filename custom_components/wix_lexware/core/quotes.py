"""Angebote zu Formularanfragen: annehmen, rechnen, in Lexware anlegen, per Mail verschicken.

Läuft getrennt vom Ablaufprotokoll der Rechnungen (eigene Liste, eigene Zustände), nutzt aber dieselben Muster:
Testmodus legt nur Entwürfe an, bei Auffälligkeiten entsteht nur ein Entwurf, Fehler landen im Protokoll.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict, dataclass, field, fields
from datetime import date, datetime, timezone, tzinfo
from email.message import EmailMessage
from email.utils import formatdate
from typing import Any, Awaitable, Callable, Mapping, Protocol

from . import booking
from .articles import ArticleRef
from .attachments import attach, check_size
from .contacts import emails_of, norm as norm_text, new_contact
from .inhouse import (
    ARTICLE_ROLES, Calculation, InhouseSettings, Inquiry, booking_extras, build_quotation, calculate, norm as norm_topic,
    parse_inquiry, topic_key)
from .mail import fill
from .models import Customer

_LOGGER = logging.getLogger(__name__)

RECEIVED, PENDING, WORKING = "received", "pending", "working"
CREATED, DRAFT, ERROR, REJECTED, SKIPPED = "created", "draft", "error", "rejected", "skipped"
DELETED = "deleted"  # das Angebot wurde in Lexware gelöscht
HIDE_AFTER_DAYS = 14  # Abgelehnte, gelöschte und übersprungene Anfragen verschwinden danach aus der Übersicht
MODE_OFF, MODE_APPROVE, MODE_AUTO = "off", "approve", "auto"
MODES = (MODE_OFF, MODE_APPROVE, MODE_AUTO)
MAIL_WAITING, MAIL_SENT, MAIL_FAILED = "waiting", "sent", "failed"

DEFAULT_SUBJECT = "Ihr Angebot {number}"
DEFAULT_BODY = ("Guten Tag {name},\n\nvielen Dank für Ihre Anfrage. Im Anhang finden Sie unser Angebot {number} "
                "für „{topics}“.\n\nUm Ihren Termin zu buchen, nutzen Sie bitte Ihren persönlichen Link: {booking_link}\n\n"
                "Das Angebot ist gültig bis {valid_until}. Bei Fragen antworten Sie einfach auf diese Mail.\n\n{signature}")
STATE_LABELS = {RECEIVED: "Eingegangen", PENDING: "Wartet auf Freigabe", WORKING: "In Arbeit", CREATED: "Angebot fertig",
                DRAFT: "Entwurf in Lexware", ERROR: "Fehler", REJECTED: "Abgelehnt", SKIPPED: "Übersprungen",
                DELETED: "In Lexware gelöscht"}
MAIL_LABELS = {MAIL_WAITING: "Wartet auf Bestätigung", MAIL_SENT: "Verschickt", MAIL_FAILED: "Fehler"}


@dataclass
class Quote:
    key: str
    inquiry: dict = field(default_factory=dict)
    state: str = RECEIVED
    received_at: str = ""
    test: bool = False
    draft_only: bool = False
    quotation_id: str = ""
    contact_id: str = ""
    number: str = ""
    pdf_path: str = ""
    valid_until: str = ""
    review: str = ""
    error: str = ""
    mail_state: str = ""
    mail_error: str = ""
    mail_to: str = ""
    mail_sent_at: str = ""
    code: str = ""            # Zugangscode für die Terminbuchung
    code_state: str = ""      # "" noch keiner, "published" in Wix gespeichert, "closed" Angebot abgelehnt
    days: int = 0
    extra_km: float = 0.0     # Kilometerpauschale einer Anreise (nur mit Übernachtung)
    extra_stay: float = 0.0   # weiterer Spesensatz (nur ab der Kilometergrenze)
    total: float = 0.0        # Endpreis für den Kunden

    def set(self, state: str, error: str = "") -> None:
        self.state, self.error = state, error

    @property
    def who(self) -> str:
        return str(self.inquiry.get("practice") or " ".join(
            p for p in (self.inquiry.get("first_name"), self.inquiry.get("last_name")) if p) or self.key)


class QuoteBook:
    """Alle Angebote, gespeichert im Speicher der Integration."""

    def __init__(self, stored: Mapping[str, Any] | None = None) -> None:
        known = {f.name for f in fields(Quote)}
        self.items: dict[str, Quote] = {}
        for key, raw in (stored or {}).items():
            if isinstance(raw, Mapping):
                self.items[key] = Quote(**{k: v for k, v in raw.items() if k in known})

    def dump(self) -> dict[str, dict]:
        return {key: asdict(quote) for key, quote in self.items.items()}

    def in_state(self, state: str) -> list[Quote]:
        return [q for q in self.items.values() if q.state == state]

    def forget_test(self) -> list[str]:
        gone = [k for k, q in self.items.items() if q.test]
        for key in gone:
            del self.items[key]
        return gone


class QuoteClient(Protocol):
    async def create_quotation(self, payload: dict, finalize: bool) -> dict: ...
    async def get_quotation(self, quotation_id: str) -> dict: ...
    async def get_quotation_pdf(self, quotation_id: str) -> bytes: ...
    async def get_article(self, article_id: str) -> ArticleRef: ...
    async def find_customers(self, *, email: str = "", name: str = "") -> list[dict]: ...
    async def get_contact(self, contact_id: str) -> dict: ...
    async def create_contact(self, payload: dict) -> str: ...


@dataclass(frozen=True)
class QuoteConfig:
    mode: str = MODE_OFF
    mail_mode: str = MODE_OFF
    article_ids: Mapping[str, str] = field(default_factory=dict)  # Rolle (handout, km, overnight) -> Lexware-Artikel-ID
    topic_articles: Mapping[str, str] = field(default_factory=dict)  # Thema (normalisiert) -> Lexware-Artikel-ID
    field_map: Mapping[str, str] = field(default_factory=dict)
    start_date: date | None = None
    test_from: date | None = None
    test_to: date | None = None
    subject: str = DEFAULT_SUBJECT
    body: str = DEFAULT_BODY
    doodle: str = ""
    booking_url: str = ""   # Buchungsseite auf fieom.de; gesetzt: persönlicher Link mit Zugangscode statt Doodle
    sender: str = ""
    bcc: str = ""
    attachments: tuple[str, ...] = ()  # feste Anhänge der Angebotsmail (Dateinamen)
    company: Mapping[str, str] = field(default_factory=dict)


class QuoteProcessor:
    def __init__(
        self, book: QuoteBook, client: QuoteClient, config: QuoteConfig, settings: InhouseSettings,
        distance: Callable[[Inquiry], Awaitable[tuple[float | None, str]]],
        persist: Callable[[], Awaitable[None]], save_pdf: Callable[[str, bytes], Awaitable[str]],
        notify: Callable[[str, str], Awaitable[None]],
        send: Callable[[EmailMessage, list[str]], Awaitable[None]],
        test_mode: bool = True,
        read_attachments: Callable[[tuple[str, ...]], Awaitable[list[tuple[str, bytes]]]] | None = None,
        code_hook: Callable[[str, "Quote"], Awaitable[None]] | None = None,
    ) -> None:
        self._code_hook = code_hook
        self.book, self.client, self.config, self.settings = book, client, config, settings
        self.test_mode = test_mode
        self._distance, self._persist, self._save_pdf = distance, persist, save_pdf
        self._notify, self._send = notify, send
        self._read_attachments = read_attachments
        self._lock = asyncio.Lock()

    # --- Annehmen ----------------------------------------------------------------------------------------

    async def receive(self, submission: Mapping[str, Any]) -> tuple[Quote | None, bool]:
        """Nimmt eine Einsendung an. Bekannte werden nicht noch einmal verarbeitet (neu = False)."""
        inquiry = parse_inquiry(submission, self.config.field_map)
        key = inquiry.key
        if key in self.book.items:
            return self.book.items[key], False
        quote = Quote(key=key, received_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      inquiry={**asdict_inquiry(inquiry)}, test=self.test_mode)
        self.book.items[key] = quote
        day = _day(inquiry.created, self.settings.timezone)
        if self.test_mode:
            if day and ((self.config.test_from and day < self.config.test_from) or (self.config.test_to and day > self.config.test_to)):
                quote.inquiry = {}
                quote.set(SKIPPED, f"Anfrage vom {day.isoformat()} liegt außerhalb des Testzeitraums")
        elif day and self.config.start_date and day < self.config.start_date:
            quote.inquiry = {}
            quote.set(SKIPPED, f"Anfrage vom {day.isoformat()} liegt vor dem Startdatum")
        elif self.config.mode == MODE_APPROVE:
            quote.set(PENDING)
            await self._notify("Neue Angebotsanfrage wartet auf Freigabe",
                               f"{quote.who}: {', '.join(inquiry.topics) or 'kein Thema'}. Freigeben mit wix_lexware.approve_quote.")
        await self._persist()
        return quote, True

    # --- Verarbeiten -------------------------------------------------------------------------------------

    async def process(self, key: str) -> Quote:
        async with self._lock:
            quote = self._get(key)
            if quote.state in (CREATED, DRAFT, REJECTED, SKIPPED):
                return quote
            quote.set(WORKING)
            await self._persist()
            try:
                inquiry = Inquiry(**{**asdict_inquiry(Inquiry("x", "")), **quote.inquiry,
                                     "topics": tuple(quote.inquiry.get("topics") or ())})
                if not quote.quotation_id:
                    await self._create(quote, inquiry)
                finalize = not (quote.test or quote.draft_only)
                if finalize and not quote.number:
                    data = await self.client.get_quotation(quote.quotation_id)
                    quote.number = str(data.get("voucherNumber") or "")
                    quote.valid_until = str(data.get("expirationDate") or "")[:10]
                    await self._persist()
                if finalize and not quote.pdf_path:
                    pdf = await self.client.get_quotation_pdf(quote.quotation_id)
                    quote.pdf_path = await self._save_pdf(quote.number or quote.quotation_id, pdf)
                quote.set(CREATED if finalize else DRAFT)
            except Exception as err:  # noqa: BLE001 - jeder Fehler gehört ins Protokoll
                _LOGGER.warning("Angebot %s konnte nicht erstellt werden: %s", key, err)
                quote.set(ERROR, str(err))
                await self._persist()
                await self._notify("Angebot fehlgeschlagen", f"{key}: {err}")
                return quote
            await self._persist()
            if quote.state == CREATED:
                await self._after_created(quote)
            elif quote.review:
                await self._notify("Angebotsentwurf bitte prüfen",
                                   f"{quote.who}: {quote.review}. In Lexware liegt ein Entwurf, den du prüfst und selbst fertigstellst.")
            return quote

    async def _create(self, quote: Quote, inquiry: Inquiry) -> None:
        km, problem = await self._distance(inquiry)
        calc = calculate(inquiry, self.settings, km, problem)
        articles: dict[str, ArticleRef] = {}
        loaded: dict[str, ArticleRef] = {}

        async def article(article_id: str, label: str) -> ArticleRef | None:
            if article_id not in loaded:
                try:
                    loaded[article_id] = await self.client.get_article(article_id)
                except Exception as err:  # noqa: BLE001
                    calc.review.append(f"Artikel für {label} fehlt in Lexware ({err})")
                    return None
            return loaded[article_id]

        for topic, _ue in calc.topics:
            article_id = self.config.topic_articles.get(norm_topic(topic))
            if not article_id:
                calc.review.append(f"Für Thema „{topic}“ ist kein Lexware-Artikel zugeordnet")
                continue
            ref = await article(article_id, f"Thema „{topic}“")
            if ref is not None:
                articles[topic_key(topic)] = ref
        for role in ARTICLE_ROLES:
            article_id = self.config.article_ids.get(role)
            if not article_id:
                if role in calc.quantities():
                    calc.review.append(f"Für „{ROLE_LABELS[role]}“ ist kein Lexware-Artikel gewählt")
                continue
            ref = await article(article_id, f"„{ROLE_LABELS[role]}“")
            if ref is not None:
                articles[role] = ref
        rates = {ref.tax_rate or 0 for key, ref in articles.items() if key.startswith("topic:")}
        if len(rates) > 1:
            calc.review.append("Die Artikel der Themen haben unterschiedliche Steuersätze")
        contact_id = ""
        if not any(key.startswith("topic:") for key in articles):
            quote.review = "; ".join(dict.fromkeys(calc.review))
            raise RuntimeError(quote.review or "Kein Thema der Anfrage hat einen Lexware-Artikel")
        contact_id, why = await self._contact(inquiry, create=not (quote.test or calc.review))
        if why:
            calc.review.append(why)
        quote.contact_id = contact_id
        quote.review = "; ".join(dict.fromkeys(calc.review))
        quote.draft_only = bool(quote.review)
        payload = build_quotation(inquiry, calc, articles, self.settings, contact_id)
        quote.days = calc.days
        quote.extra_km, quote.extra_stay = booking_extras(calc, payload.get("lineItems") or [], articles)
        created = await self.client.create_quotation(payload, finalize=not (quote.test or quote.draft_only))
        quote.quotation_id = str(created["id"])
        await self._persist()

    async def _contact(self, inquiry: Inquiry, *, create: bool) -> tuple[str, str]:
        """Kunde in Lexware: (Kontakt-ID, Hinweis). Neue Kunden entstehen nur bei unauffälliger Anfrage."""
        matches = []
        if "@" in inquiry.email:
            wanted = norm_text(inquiry.email)
            for found in await self.client.find_customers(email=inquiry.email):
                emails = emails_of(found) or emails_of(await self.client.get_contact(str(found["id"])))
                if wanted in emails:
                    matches.append(found)
        if len(matches) == 1:
            return str(matches[0]["id"]), ""
        if len(matches) > 1:
            return "", f"In Lexware gibt es mehrere Kunden zu {inquiry.email}"
        if not create:
            return "", ""
        customer = Customer(name=inquiry.contact_name or inquiry.practice, email=inquiry.email, company=inquiry.practice,
                            street=inquiry.street, zip=inquiry.zip, city=inquiry.city)
        return await self.client.create_contact(new_contact(customer)), ""

    # --- Freigabe ----------------------------------------------------------------------------------------

    async def approve(self, key: str) -> Quote:
        quote = self._get(key)
        if quote.state != PENDING:
            raise ValueError(f"Anfrage {key} wartet nicht auf Freigabe (Zustand: {quote.state})")
        return await self.process(key)

    async def reject(self, key: str) -> Quote:
        """Erledigt eine Anfrage ohne Angebot: wartende, fehlgeschlagene und in Lexware gelöschte. Bleibt in der Liste,
        damit der Abruf sie nicht noch einmal annimmt."""
        quote = self._get(key)
        if quote.state not in (PENDING, ERROR, DELETED):
            raise ValueError(f"Anfrage {key} wartet nicht, ist nicht fehlgeschlagen und nicht gelöscht (Zustand: {quote.state})")
        quote.set(REJECTED)
        await self._persist()
        return quote

    async def retry(self, key: str) -> Quote:
        """Legt das Angebot noch einmal an: nach einem Fehler oder nachdem es in Lexware gelöscht wurde."""
        quote = self._get(key)
        if quote.state not in (ERROR, DELETED):
            raise ValueError(f"Anfrage {key} ist nicht fehlgeschlagen und nicht gelöscht (Zustand: {quote.state})")
        if quote.state == DELETED:
            self._forget_quotation(quote)
        return await self.process(key)

    def actionable(self) -> list[Quote]:
        """Anfragen, bei denen du etwas tun kannst: freigeben, ablehnen oder neu erstellen."""
        found = [q for q in self.book.items.values() if q.state in (PENDING, ERROR, DELETED)]
        return sorted(found, key=lambda q: q.received_at, reverse=True)

    @staticmethod
    def _forget_quotation(quote: Quote) -> None:
        quote.quotation_id = quote.number = quote.pdf_path = quote.valid_until = ""
        quote.mail_state = quote.mail_error = quote.mail_to = ""

    # --- Abgleich mit Lexware ----------------------------------------------------------------------------

    async def sync(self) -> list[str]:
        """Fragt bei Lexware nach, was aus den Angeboten geworden ist. Gelöscht: Zustand *In Lexware gelöscht*, eine
        wartende Mail entfällt. Entwurf von Hand fertiggestellt: Nummer und PDF übernehmen, die Mail wartet dann auf
        die Bestätigung. Nichts davon legt etwas neu an."""
        changed: list[str] = []
        async with self._lock:
            for quote in list(self.book.items.values()):
                if quote.state not in (CREATED, DRAFT) or not quote.quotation_id:
                    continue
                try:
                    data = await self.client.get_quotation(quote.quotation_id)
                except Exception as err:  # noqa: BLE001 - Lexware nicht erreichbar: beim nächsten Mal wieder
                    if getattr(err, "status", None) == 404:
                        self._forget_quotation(quote)
                        quote.set(DELETED)
                        await self._persist()
                        changed.append(quote.key)
                    else:
                        _LOGGER.warning("Angebot zu %s bei Lexware nicht abrufbar: %s", quote.key, err)
                    continue
                try:
                    await self._code_sync(quote, data)
                except Exception as err:  # noqa: BLE001 - beim nächsten Abgleich noch einmal
                    _LOGGER.warning("Zugangscode zu %s nicht aktualisiert: %s", quote.key, err)
                status = str(data.get("voucherStatus") or "")
                if quote.state != DRAFT or quote.test or not status or status == "draft":
                    continue
                try:
                    pdf = await self.client.get_quotation_pdf(quote.quotation_id)
                    quote.number = str(data.get("voucherNumber") or "")
                    quote.valid_until = str(data.get("expirationDate") or "")[:10]
                    quote.pdf_path = await self._save_pdf(quote.number or quote.quotation_id, pdf)
                except Exception as err:  # noqa: BLE001 - beim nächsten Abgleich noch einmal
                    _LOGGER.warning("PDF zum fertigen Angebot %s nicht abrufbar: %s", quote.key, err)
                    continue
                quote.set(CREATED)
                await self._persist()
                changed.append(quote.key)
                try:
                    await self._after_created(quote)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Mail zu %s nicht vorbereitet: %s", quote.key, err)
        return changed

    # --- Mail --------------------------------------------------------------------------------------------

    async def _after_created(self, quote: Quote) -> None:
        if self.config.mail_mode not in (MODE_APPROVE, MODE_AUTO) or quote.mail_state or quote.test:
            return
        address = str(quote.inquiry.get("email") or "")
        if "@" not in address:
            await self._mail_failed(quote, "Es ist keine E-Mail-Adresse des Kunden bekannt")
        elif self.config.mail_mode == MODE_AUTO:
            await self.send_mail(quote.key)
        else:
            quote.mail_state = MAIL_WAITING
            await self._persist()
            await self._notify("Angebot versandbereit",
                               f"{quote.who}, {quote.number or quote.key}: Das Angebot kann an {address} gehen. "
                               "Verschicken mit dem Button *Angebotsmails verschicken*.")

    def mail_values(self, quote: Quote) -> dict[str, str]:
        inq = quote.inquiry
        until = quote.valid_until
        try:
            until = datetime.fromisoformat(until[:10]).strftime("%d.%m.%Y")
        except ValueError:
            pass
        company = {k: str(v or "") for k, v in self.config.company.items()}
        signature = company.get("signature") or "Mit freundlichen Grüßen\n{company}"
        link = self.booking_link(quote) or self.config.doodle
        values = {
            "number": quote.number or quote.key, "name": str(inq.get("last_name") or inq.get("practice") or ""),
            "first_name": str(inq.get("first_name") or ""), "last_name": str(inq.get("last_name") or ""),
            "practice": str(inq.get("practice") or ""), "topics": ", ".join(inq.get("topics") or ()),
            "participants": str(inq.get("participants") or ""), "valid_until": until, "doodle": link, "booking_link": link,
            "today": datetime.now().strftime("%d.%m.%Y"), **{k: v for k, v in company.items() if k != "signature"}}
        values["signature"] = fill(signature, **values).strip()
        return values

    async def send_mail(self, key: str) -> Quote:
        quote = self._get(key)
        address = str(quote.inquiry.get("email") or "")
        if quote.test:
            raise ValueError("Testanfragen werden nie verschickt")
        if quote.state != CREATED or not quote.pdf_path:
            raise ValueError(f"Anfrage {key}: Das Angebot ist noch nicht fertig")
        if "@" not in address:
            raise ValueError(f"Anfrage {key}: Es ist keine E-Mail-Adresse bekannt")
        try:
            await self.ensure_code(quote)
            values = self.mail_values(quote)
            try:
                pdf = await self.client.get_quotation_pdf(quote.quotation_id)  # frisch, falls von Hand geändert
            except Exception:  # noqa: BLE001
                pdf = await self._read(quote.pdf_path)
            message = EmailMessage()
            message["From"], message["To"], message["Date"] = self.config.sender, address, formatdate(localtime=True)
            message["Subject"] = " ".join(fill(self.config.subject, **values).split())
            message.set_content(fill(self.config.body, **values))
            message.add_attachment(pdf, maintype="application", subtype="pdf", filename=f"{quote.number or key}.pdf")
            extra = await self._read_attachments(self.config.attachments) if self.config.attachments and self._read_attachments else []
            check_size([pdf, *(data for _, data in extra)])
            attach(message, extra)
            await self._send(message, [address, *([self.config.bcc] if self.config.bcc else [])])
        except Exception as err:  # noqa: BLE001
            await self._mail_failed(quote, f"{type(err).__name__}: {err}")
            return quote
        quote.mail_state, quote.mail_error, quote.mail_to = MAIL_SENT, "", address
        quote.mail_sent_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        await self._persist()
        return quote

    async def send_pending(self) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {"sent": [], "failed": [], "skipped": []}
        for quote in sorted(self.book.items.values(), key=lambda q: q.received_at):
            if quote.mail_state not in (MAIL_WAITING, MAIL_FAILED):
                continue
            try:
                done = await self.send_mail(quote.key)
            except ValueError:
                result["skipped"].append(quote.key)
                continue
            result["sent" if done.mail_state == MAIL_SENT else "failed"].append(quote.key)
        return result

    # --- Zugangscode für die Terminbuchung ---------------------------------------------------------------------

    def booking_link(self, quote: Quote) -> str:
        """Persönlicher Link zur Buchungsseite, sonst leer (dann gilt der Doodle-Link)."""
        base = self.config.booking_url.strip()
        if not base or not quote.code:
            return ""
        return f"{base}{'&' if '?' in base else '?'}code={quote.code}"

    @staticmethod
    def _gross(data: Mapping[str, Any]) -> float:
        total = data.get("totalPrice") if isinstance(data.get("totalPrice"), Mapping) else {}
        try:
            return float(total.get("totalGrossAmount") if total.get("totalGrossAmount") is not None else total.get("totalNetAmount") or 0)
        except (TypeError, ValueError):
            return 0.0

    async def ensure_code(self, quote: Quote) -> None:
        """Legt für ein fertiges Angebot den Zugangscode an und speichert ihn samt Angebotsdaten in Wix. Ohne
        Buchungsseite in den Einstellungen und bei Testanfragen geschieht nichts. Schlägt das Speichern fehl, geht die Mail
        nicht raus: ein Link mit totem Code wäre schlimmer als eine verspätete Mail."""
        if not self.config.booking_url.strip() or self._code_hook is None or quote.test or quote.code_state == "published":
            return
        if not quote.code:
            quote.code = booking.new_code()
        data = await self.client.get_quotation(quote.quotation_id)
        quote.total = self._gross(data)
        await self._code_hook("publish", quote)
        quote.code_state = "published"
        await self._persist()

    async def _code_sync(self, quote: Quote, data: Mapping[str, Any]) -> None:
        """Hält den Code in Wix auf dem Stand des Angebots: abgelehnt entwertet ihn, ein geänderter Endpreis wird nachgezogen."""
        if self._code_hook is None or quote.code_state != "published":
            return
        if str(data.get("voucherStatus") or "") == "rejected":
            await self._code_hook("reject", quote)
            quote.code_state = "closed"
            await self._persist()
            return
        total = self._gross(data)
        if total and abs(total - quote.total) > 0.004:
            quote.total = total
            await self._code_hook("update", quote)
            await self._persist()

    async def _mail_failed(self, quote: Quote, error: str) -> None:
        quote.mail_state, quote.mail_error = MAIL_FAILED, error
        await self._persist()
        await self._notify("Angebot nicht per Mail verschickt", f"{quote.who}, {quote.number or quote.key}: {error}")

    async def _read(self, path: str) -> bytes:
        return await asyncio.get_running_loop().run_in_executor(None, lambda: open(path, "rb").read())

    async def set_test_mode(self, on: bool) -> list[str]:
        self.test_mode = on
        forgotten = [] if on else self.book.forget_test()
        await self._persist()
        return forgotten

    def _get(self, key: str) -> Quote:
        quote = self.book.items.get(key)
        if quote is None:
            raise KeyError(f"Unbekannte Anfrage: {key}")
        return quote


ROLE_LABELS = {"handout": "Handout", "km": "Kilometer", "overnight": "Spesen"}


def asdict_inquiry(inquiry: Inquiry) -> dict:
    data = asdict(inquiry)
    data["topics"] = list(inquiry.topics)
    return data


def _day(created: str, timezone_name: str) -> date | None:
    from zoneinfo import ZoneInfo
    try:
        moment = datetime.fromisoformat(created.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(ZoneInfo(timezone_name)).date()


def _age_stamp(stamp: str) -> float:
    """Eingang als Zeitstempel; was sich nicht lesen lässt, gilt als neu (wird nicht ausgeblendet)."""
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return float("inf")
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).timestamp()


def _received(stamp: str, tz: tzinfo | None) -> str:
    """Eingang als TT.MM.JJJJ HH:MM in der Zeitzone des Systems (gespeichert wird UTC)."""
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return stamp[:16].replace("T", " ")
    if tz is not None and moment.tzinfo is not None:
        moment = moment.astimezone(tz)
    return moment.strftime("%d.%m.%Y %H:%M")


def overview_rows(book: QuoteBook, limit: int = 50, tz: tzinfo | None = None, now: datetime | None = None) -> list[dict]:
    """Zeilen für die Übersicht (gleiche Schlüssel wie bei den Rechnungen). Spalten, die es bei Angeboten nicht gibt
    (Bezahlt), stehen als Strich da."""
    rows = []
    cutoff = (now or datetime.now(timezone.utc)).timestamp() - HIDE_AFTER_DAYS * 86400
    shown = [q for q in book.items.values() if not (q.state in (REJECTED, DELETED, SKIPPED) and _age_stamp(q.received_at) < cutoff)]
    for quote in sorted(shown, key=lambda q: q.received_at, reverse=True)[:limit]:
        row = {"key": quote.key, "quelle": "Angebot", "eingang": _received(quote.received_at, tz),
               "kunde": quote.who, "status": STATE_LABELS.get(quote.state, quote.state), "rechnung": quote.number or "-",
               "bezahlt": "-", "mail": MAIL_LABELS.get(quote.mail_state, "")}
        if quote.test:
            row["test"] = True
        problems = [t for t in (quote.error, quote.mail_error, quote.review if quote.state == DRAFT else "") if t]
        if problems:
            row["fehler"] = "; ".join(problems)
        rows.append(row)
    return rows
