"""Angebote aus Formularanfragen: aus einer Einsendung des Wix-Formulars wird ein Angebot in Lexware Office.

Dieses Modul kennt weder Home Assistant noch das Netz. Es liest eine Einsendung des Wix-Formulars, rechnet Tage,
Übernachtungen und Kilometer und baut den Auftrag für die Lexware-API (POST /v1/quotations).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Mapping
from zoneinfo import ZoneInfo

from .articles import PRODUCT, ArticleRef
from .lexware import _stamp

# Rollen der Formularfelder und der Artikel. Die Einstellungen ordnen jeder Rolle ein Feld bzw. einen Artikel zu.
FIELD_ROLES = ("last_name", "first_name", "full_name", "email", "phone", "practice", "address", "street", "zip", "city",
               "participants", "topics", "notes")
ARTICLE_ROLES = ("handout", "km", "overnight")  # Handout, Kilometer, Spesen je Übernachtung (die Themen haben je einen eigenen Artikel)
QUOTE_PAYMENT_TEXT = "Zahlbar bis spätestens sechs Wochen vor Kursbeginn."  # das genaue Datum steht erst in der Rechnung zur Buchung
NOTES_SHOWN = 300  # so viel vom Wunschtext steht in Meldung und Übersicht
CENT = Decimal("0.01")
TENTH = Decimal("0.1")


def topic_key(topic: str) -> str:
    """Schlüssel des Artikels eines Themas in den Artikellisten."""
    return f"topic:{norm(topic)}"


class InquiryError(ValueError):
    """Die Einsendung lässt sich nicht lesen."""


@dataclass(frozen=True)
class Inquiry:
    """Eine Anfrage aus dem Formular."""
    submission_id: str
    created: str
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    phone: str = ""
    practice: str = ""
    street: str = ""
    zip: str = ""
    city: str = ""
    participants: int = 0
    topics: tuple[str, ...] = ()
    notes: str = ""  # Freitext des Kunden (Wünsche): dann prüft ein Mensch das Angebot

    @property
    def key(self) -> str:
        return f"inhouse:{self.submission_id}"

    @property
    def contact_name(self) -> str:
        return " ".join(part for part in (self.first_name, self.last_name) if part)

    @property
    def address_line(self) -> str:
        """Adresse für die Reisezeit-Abfrage."""
        return ", ".join(part for part in (self.street, f"{self.zip} {self.city}".strip(), "Deutschland") if part)


@dataclass(frozen=True)
class InhouseSettings:
    """Alle Werte sind einstellbar. 0 bei einer Entfernung heißt: nie."""
    ue_per_day: int = 8
    overnight_single_km: int = 0   # A: eintägiger Termin mit Übernachtung ab dieser Entfernung (einfache Strecke)
    overnight_multi_km: int = 0    # B: mehrtägiger Termin mit Übernachtung ab dieser Entfernung
    extra_day_km: int = 0          # C: ab hier ein zusätzlicher Tag Spesen
    max_km: int = 600              # darüber gilt die Entfernung als unplausibel
    validity_days: int = 30
    topic_ue: Mapping[str, Decimal] = field(default_factory=dict)       # Thema (normalisiert) -> UE
    topic_nights: Mapping[str, int] = field(default_factory=dict)       # Thema (normalisiert) -> Übernachtungen
    vatfree_when_zero: bool = False
    timezone: str = "Europe/Berlin"


def norm(text: str) -> str:
    """Vergleichsform eines Textes: ohne Groß-/Kleinschreibung und ohne Leerraum."""
    return re.sub(r"\s+", "", str(text or "")).casefold()


def _text(raw: Any) -> str:
    """Wert eines Formularfelds als Text. Mehrere Werte (Mehrfachauswahl) werden mit Komma verbunden."""
    if raw is None:
        return ""
    if isinstance(raw, bool):
        return ""
    if isinstance(raw, (str, int, float)):
        return str(raw).strip()
    if isinstance(raw, (list, tuple)):
        return ", ".join(part for part in (_text(item) for item in raw) if part)
    if isinstance(raw, Mapping):
        for key in ("formatted", "formattedAddress", "value", "label", "name"):
            if raw.get(key):
                return _text(raw[key])
        return ", ".join(part for part in (_text(v) for v in raw.values()) if part)
    return ""


def _values(raw: Any) -> list[str]:
    """Einzelne Werte einer Mehrfachauswahl."""
    if isinstance(raw, (list, tuple)):
        return [text for text in (_text(item) for item in raw) if text]
    text = _text(raw)
    return [text] if text else []


def _address_parts(raw: Any) -> tuple[str, str, str]:
    """Straße, PLZ und Ort aus einem Adressfeld von Wix (Objekt) oder einem Text."""
    if isinstance(raw, Mapping):
        street = _text(raw.get("streetName") or raw.get("addressLine") or raw.get("street") or "")
        number = _text(raw.get("streetNumber") or "")
        if isinstance(raw.get("streetAddress"), Mapping):
            parts = raw["streetAddress"]
            street = " ".join(p for p in (_text(parts.get("name")), _text(parts.get("number"))) if p)
        elif number and number not in street:
            street = f"{street} {number}".strip()
        return (street, _text(raw.get("postalCode") or raw.get("zip") or ""),
                _text(raw.get("city") or raw.get("subdivision") or ""))
    return (_text(raw), "", "")


def parse_inquiry(submission: Mapping[str, Any], field_map: Mapping[str, str]) -> Inquiry:
    """Liest eine Einsendung des Wix-Formulars. `field_map` ordnet jeder Rolle den Schlüssel des Formularfelds zu."""
    if not isinstance(submission, Mapping):
        raise InquiryError("Die Einsendung ist kein Objekt")
    sub_id = _text(submission.get("id") or submission.get("_id"))
    if not sub_id:
        raise InquiryError("Die Einsendung hat keine Kennung")
    created = _text(submission.get("createdDate") or submission.get("_createdDate"))
    data = submission.get("submissions")
    if not isinstance(data, Mapping):
        data = {}

    def get(role: str) -> Any:
        key = field_map.get(role)
        if not key:
            return None
        if key in data:
            return data[key]
        wanted = norm(key)
        return next((value for name, value in data.items() if norm(name) == wanted), None)

    first, last = _text(get("first_name")), _text(get("last_name"))
    full = _text(get("full_name"))
    if full and not (first or last):
        parts = full.split()
        first, last = (" ".join(parts[:-1]), parts[-1]) if len(parts) > 1 else ("", full)
    street, zip_code, city = _text(get("street")), _text(get("zip")), _text(get("city"))
    if field_map.get("address"):
        a_street, a_zip, a_city = _address_parts(get("address"))
        street, zip_code, city = street or a_street, zip_code or a_zip, city or a_city
    raw_count = get("participants")
    try:
        participants = int(float(_text(raw_count).replace(",", "."))) if _text(raw_count) else 0
    except ValueError:
        participants = 0
    return Inquiry(
        submission_id=sub_id, created=created, first_name=first, last_name=last, email=_text(get("email")),
        phone=_text(get("phone")), practice=_text(get("practice")), street=street, zip=zip_code, city=city,
        participants=participants, topics=tuple(_values(get("topics"))), notes=_text(get("notes")))


@dataclass
class Calculation:
    topics: list[tuple[str, Decimal]] = field(default_factory=list)  # (Thema wie im Formular, UE)
    ue: Decimal = Decimal(0)
    days: int = 0
    nights: int = 0
    km_one_way: float | None = None
    km_total: Decimal = Decimal(0)
    handouts: int = 0
    stay: bool = False        # mit Übernachtung: eine Anreise für alle Tage
    extra_day: bool = False   # ab der Kilometergrenze ein zusätzlicher Spesentag
    review: list[str] = field(default_factory=list)  # Gründe, warum nur ein Entwurf entstehen soll

    def quantities(self) -> dict[str, Decimal]:
        """Menge je Artikelrolle (ohne die Themen, die haben eigene Artikel). Rollen mit Menge 0 entfallen."""
        raw = {"handout": Decimal(self.handouts), "km": self.km_total, "overnight": Decimal(self.nights)}
        return {role: qty for role, qty in raw.items() if qty > 0}


def calculate(inquiry: Inquiry, settings: InhouseSettings, km_one_way: float | None,
              distance_problem: str = "") -> Calculation:
    """Rechnet UE, Tage, Übernachtungen und Kilometer. Was nicht stimmt, steht in `review` (dann nur Entwurf)."""
    calc = Calculation(handouts=max(inquiry.participants, 0), km_one_way=km_one_way)
    per_day = max(settings.ue_per_day, 1)
    days_per_topic: list[tuple[str, int]] = []
    for topic in inquiry.topics:
        ue = settings.topic_ue.get(norm(topic))
        if ue is None:
            calc.review.append(f"Thema „{topic}“ ist keinem Buchungsservice zugeordnet")
            continue
        calc.topics.append((topic, ue))
        days_per_topic.append((topic, max(1, math.ceil(ue / per_day))))
    if not inquiry.topics:
        calc.review.append("Die Anfrage nennt kein Thema")
    calc.ue = sum((ue for _, ue in calc.topics), Decimal(0))
    calc.days = sum(days for _, days in days_per_topic)
    if inquiry.participants <= 0:
        calc.review.append("Die Teilnehmerzahl fehlt oder ist 0")
    if inquiry.notes:
        text = " ".join(inquiry.notes.split())
        calc.review.append(f"Kunde hat Wünsche eingetragen: „{text[:NOTES_SHOWN]}{'…' if len(text) > NOTES_SHOWN else ''}“")
    if km_one_way is None:
        calc.review.append(distance_problem or "Die Entfernung konnte nicht berechnet werden")
    elif km_one_way <= 0 or (settings.max_km and km_one_way > settings.max_km):
        calc.review.append(f"Die Entfernung ({km_one_way:g} km) ist unplausibel")
    if km_one_way is None:
        return calc
    multi = calc.days > 1
    threshold = settings.overnight_multi_km if multi else settings.overnight_single_km
    stay = threshold > 0 and km_one_way >= threshold
    calc.stay = stay
    if stay:
        calc.nights = sum(settings.topic_nights.get(norm(topic), days) for topic, days in days_per_topic)
    if settings.extra_day_km > 0 and km_one_way >= settings.extra_day_km:
        calc.nights += 1
        calc.extra_day = True
    trips = 1 if stay else max(calc.days, 1)  # ohne Übernachtung fährt man jeden Tag hin und zurück
    calc.km_total = (Decimal(str(km_one_way)) * 2 * trips).quantize(TENTH, rounding=ROUND_HALF_UP)
    return calc


def _unit_prices(ref: ArticleRef, main_rate: Decimal) -> tuple[Decimal, Decimal]:
    """(netto, brutto) des Artikels beim Steuersatz der Hauptleistung. Fahrt und Spesen sind Nebenleistungen und
    werden steuerlich wie die Hauptleistung behandelt."""
    if ref.net is not None:
        net = Decimal(str(ref.net))
    elif ref.price is not None:
        net = Decimal(str(ref.price)) / (1 + Decimal(str(ref.tax_rate or 0)) / 100)
    else:
        net = Decimal(0)
    return net, net * (1 + main_rate / 100)


def _line(ref: ArticleRef, qty: Decimal, main_rate: Decimal, vatfree: bool) -> dict:
    net, gross = _unit_prices(ref, main_rate)
    price: dict[str, Any] = {"currency": "EUR", "taxRatePercentage": float(main_rate)}
    if vatfree:
        price["netAmount"] = float(net.quantize(CENT, rounding=ROUND_HALF_UP))
    else:
        price["grossAmount"] = float(gross.quantize(CENT, rounding=ROUND_HALF_UP))
    line: dict[str, Any] = {
        "type": "material" if ref.type == PRODUCT else "service", "id": ref.id, "name": ref.title or "Position",
        "quantity": float(qty), "unitName": ref.unit or "Stück", "unitPrice": price, "discountPercentage": 0}
    if ref.description:
        line["description"] = ref.description  # hier steht auch der Steuerhinweis
    return line


def build_quotation(inquiry: Inquiry, calc: Calculation, articles: Mapping[str, ArticleRef], settings: InhouseSettings,
                    contact_id: str = "", today: date | None = None) -> dict:
    """Auftrag für POST /v1/quotations.

    Jedes Thema ist eine Position mit dem eigenen Artikel (Schlüssel `topic:<Thema>`), Menge = UE. Der Steuersatz des
    ersten Themas gilt für alle Positionen (Fahrt und Spesen sind Nebenleistungen).
    """
    day = today or datetime.now(ZoneInfo(settings.timezone)).date()
    topic_lines = [(articles[topic_key(topic)], ue) for topic, ue in calc.topics if topic_key(topic) in articles]
    if not topic_lines:
        raise ValueError("Kein Thema der Anfrage hat einen Lexware-Artikel")
    main_rate = Decimal(str(topic_lines[0][0].tax_rate or 0))
    vatfree = settings.vatfree_when_zero and main_rate == 0
    lines = [_line(ref, ue, main_rate, vatfree) for ref, ue in topic_lines]
    lines += [_line(articles[role], qty, main_rate, vatfree) for role, qty in calc.quantities().items() if role in articles]
    if contact_id:
        address: dict[str, Any] = {"contactId": contact_id}
    else:
        address = {"name": inquiry.practice or inquiry.contact_name, "countryCode": "DE"}
        if inquiry.practice and inquiry.contact_name:
            address["supplement"] = inquiry.contact_name
        for key, value in (("street", inquiry.street), ("zip", inquiry.zip), ("city", inquiry.city)):
            if value:
                address[key] = value
    topics = ", ".join(topic for topic, _ in calc.topics)
    remark = []
    if inquiry.created:
        try:
            remark.append(f"Anfrage vom {datetime.fromisoformat(inquiry.created.replace('Z', '+00:00')):%d.%m.%Y}.")
        except ValueError:
            pass
    if inquiry.participants:
        remark.append(f"Teilnehmerzahl: {inquiry.participants}.")
    return {
        "voucherDate": _stamp(day, settings.timezone),
        "expirationDate": _stamp(day + timedelta(days=max(settings.validity_days, 1)), settings.timezone),
        "address": address,
        "lineItems": lines,
        "totalPrice": {"currency": "EUR"},
        "taxConditions": {"taxType": "vatfree" if vatfree else "gross"},
        "paymentConditions": {"paymentTermLabel": QUOTE_PAYMENT_TEXT, "paymentTermDuration": 0},
        "title": "Angebot",
        "remark": " ".join(remark),
    }


def booking_extras(calc: Calculation, lines: list[dict], articles: Mapping[str, ArticleRef]) -> tuple[float, float]:
    """(Kilometerpauschale einer Anreise, weiterer Spesensatz) für den Zusatzkosten-Hinweis auf der Buchungsseite.

    Nur mit Übernachtung gibt es eine einzige Anreise für alle Tage; ohne Übernachtung fährt man ohnehin jeden Tag und
    getrennte Tage kosten nichts extra. Den weiteren Spesensatz gibt es nur ab der Kilometergrenze für den Zusatztag."""
    def price(line: dict) -> Decimal:
        unit = line.get("unitPrice") or {}
        return Decimal(str(unit.get("grossAmount") if unit.get("grossAmount") is not None else unit.get("netAmount") or 0))

    def find(role: str) -> dict | None:
        ref = articles.get(role)
        return next((ln for ln in lines if ref is not None and ln.get("id") == ref.id), None)

    km_line, stay_line = find("km"), find("overnight")
    extra_km = price(km_line) * Decimal(str(km_line.get("quantity") or 0)) if (calc.stay and km_line) else Decimal(0)
    extra_stay = price(stay_line) if (calc.extra_day and stay_line) else Decimal(0)
    return float(extra_km.quantize(CENT, rounding=ROUND_HALF_UP)), float(extra_stay.quantize(CENT, rounding=ROUND_HALF_UP))


def km_from_response(response: Mapping[str, Any]) -> float | None:
    """Kilometer der kürzesten Route aus der Antwort einer Reisezeit-Integration (Aktion get_travel_times)."""
    routes = response.get("routes") if isinstance(response, Mapping) else None
    meters = [r.get("distance_meters") for r in routes or [] if isinstance(r, Mapping) and r.get("distance_meters")]
    return round(min(meters) / 1000, 1) if meters else None


def parse_lines(text: str) -> list[list[str]]:
    """Zeilen der Form `a = b = c` als Listen aus getrimmten Teilen. Leere Zeilen und Zeilen mit # entfallen."""
    rows = []
    for line in str(text or "").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            rows.append([part.strip() for part in line.split("=")])
    return rows


def field_map_from(text: str) -> dict[str, str]:
    """Zeilen `rolle = Feldschlüssel` (zum Beispiel `participants = anzahl_teilnehmer`)."""
    return {row[0]: row[1] for row in parse_lines(text) if row[0] in FIELD_ROLES and len(row) > 1 and row[1]}


def service_minutes(service: Mapping[str, Any]) -> int | None:
    """Dauer eines Wix-Buchungsservices in Minuten, soweit Wix sie liefert."""
    candidates = []
    schedule = service.get("schedule") if isinstance(service.get("schedule"), Mapping) else {}
    constraints = schedule.get("availabilityConstraints") if isinstance(schedule.get("availabilityConstraints"), Mapping) else {}
    for source in (service.get("sessionDurations"), constraints.get("sessionDurations")):
        if isinstance(source, (list, tuple)):
            candidates += source
    candidates.append(service.get("durationInMinutes") or service.get("duration"))
    for value in candidates:
        try:
            if value and float(value) > 0:
                return int(float(value))
        except (TypeError, ValueError):
            continue
    return None


def nights_from(text: str) -> dict[str, int]:
    """Zeilen `Formulartext = Anzahl Übernachtungen`."""
    out: dict[str, int] = {}
    for row in parse_lines(text):
        if len(row) > 1 and row[1].isdigit():
            out[norm(row[0])] = int(row[1])
    return out
