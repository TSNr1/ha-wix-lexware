"""Terminbuchung über die Wix-Seite: Zugangscode, Kalendereintrag und Freigabe nach dem Löschen des Termins.

Reine Logik ohne Home Assistant und ohne Netz, damit sie sich einfach testen lässt.

Ablauf (von Martin festgelegt):
- Jedes Angebot bekommt einen zufälligen Zugangscode; mit ihm bucht der Kunde auf der Wix-Seite Tage.
- Eine Buchung (Zustand `gebucht`) trägt die Integration als ganztägigen Termin in den Kalender ein, einen Termin je Block
  zusammenhängender Tage. Danach hat der Code den Zustand `eingetragen`.
- Löscht Martin den Termin, gibt der Abgleich die Tage wieder frei: `gesperrt`, wenn ein anderer Eintrag den Tag deckt, sonst `frei`.
  Der Code gilt danach nicht wieder (Zustand `storniert`).
"""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo

from .calendar_sync import BOOKED, FREE, LOCKED, Change, event_days

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # ohne Zeichen, die man verwechselt (0/O, 1/I/L)
CODE_LENGTH = 8

# Zustände eines Zugangscodes in der Sammlung "Zugangscodes"
ACTIVE, BOOKED_CODE, ENTERED, CANCELLED, REJECTED = "aktiv", "gebucht", "eingetragen", "storniert", "abgelehnt"

MARKER = "wix-lexware:"
_MARKER_RE = re.compile(r"wix-lexware:([A-Za-z0-9]+)")
GRACE_MINUTES = 60   # so lange nach dem Eintragen wird ein fehlender Termin nicht als gelöscht gewertet (Kalenderabruf in HA braucht Zeit)
MISSES_NEEDED = 2    # so oft hintereinander muss der Termin beim Abgleich fehlen


def new_code(length: int = CODE_LENGTH) -> str:
    """Zufälliger Zugangscode, zum Beispiel `K7M2QX9D`."""
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(length))


def marker(code: str) -> str:
    return f"{MARKER}{code}"


def code_in(text: Any) -> str:
    """Zugangscode aus der Notiz eines Kalendertermins, sonst leer."""
    found = _MARKER_RE.search(str(text or ""))
    return found.group(1) if found else ""


def parse_days(text: Any) -> list[date]:
    """Tage aus einem Text wie `2027-06-29,2027-06-30` (Feld `termine` des Codes), sortiert und ohne Doppelte."""
    days: set[date] = set()
    for part in re.split(r"[,\s;]+", str(text or "")):
        try:
            days.add(date.fromisoformat(part))
        except ValueError:
            continue
    return sorted(days)


def join_days(days: Iterable[date]) -> str:
    return ",".join(d.isoformat() for d in sorted(set(days)))


def blocks(days: Iterable[date]) -> list[tuple[date, date]]:
    """Blöcke lückenlos aufeinanderfolgender Tage als (erster, letzter). Jeder fehlende Tag unterbricht die Kette."""
    found: list[tuple[date, date]] = []
    for day in sorted(set(days)):
        if found and day - found[-1][1] == timedelta(days=1):
            found[-1] = (found[-1][0], day)
        else:
            found.append((day, day))
    return found


def surcharge(days: Iterable[date], extra_km: float, extra_stay: float) -> float:
    """Zusatzkosten bei getrennten Tagen: je zusätzlicher Anreise (jeder weitere Block) die Kilometerpauschale des Angebots
    und, bei hoher Anfahrt, der weitere Spesensatz. Ein Angebot deckt genau eine Anreise ab."""
    extra_trips = max(len(blocks(days)) - 1, 0)
    return round(extra_trips * (float(extra_km or 0) + float(extra_stay or 0)), 2)


@dataclass(frozen=True)
class EventSpec:
    """Ein ganztägiger Kalendertermin. `end` gilt ausschließlich (der Tag nach dem letzten Tag), wie bei Home Assistant."""
    summary: str
    location: str
    description: str
    start: date
    end: date


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def event_specs(record: Mapping[str, Any]) -> list[EventSpec]:
    """Termine zu einer Buchung: Titel "Inhouse Thema Ort", Ort = Praxis und Adresse, Notiz = Kundennummer und Markierung."""
    code = _clean(record.get("code"))
    days = parse_days(record.get("termine"))
    if not code or not days:
        return []
    summary = " ".join(part for part in ("Inhouse", _clean(record.get("thema")), _clean(record.get("ort"))) if part)
    location = ", ".join(part for part in (_clean(record.get("praxis")), _clean(record.get("adresse"))) if part)
    lines = []
    if _clean(record.get("kundennummer")):
        lines.append(f"Kundennummer: {_clean(record.get('kundennummer'))}")
    offer = _clean(record.get("angebotsnummer"))
    lines.append((f"Angebot {offer} · " if offer else "") + marker(code))
    return [EventSpec(summary, location, "\n".join(lines), first, last + timedelta(days=1)) for first, last in blocks(days)]


@dataclass(frozen=True)
class Release:
    record_id: str
    code: str
    offer: str
    day: date
    new: str          # `gesperrt` oder `frei`
    remaining: tuple[date, ...]   # Tage der Buchung, die danach noch stehen


def release_plan(
    records: Iterable[Mapping[str, Any]], events: list[dict], blocked: set[date], rows: Iterable[Mapping[str, Any]],
    today: date, now: datetime, misses: Mapping[str, int], zone: ZoneInfo,
) -> tuple[list[Change], dict[str, int], list[Release]]:
    """Welche gebuchten Tage wieder freigegeben werden, weil ihr Kalendertermin fehlt.

    `records`: Zugangscodes im Zustand `eingetragen`. Ein Tag gilt als gelöscht, wenn kein Termin mit der Markierung des
    Codes ihn deckt, und zwar in `MISSES_NEEDED` Läufen hintereinander und erst `GRACE_MINUTES` nach dem Eintragen.
    Gibt (Änderungen für den Plan, neuer Zähler, Freigaben) zurück.
    """
    covered: dict[str, set[date]] = {}
    for event in events:
        code = code_in(event.get("description"))
        if code:
            covered.setdefault(code, set()).update(event_days(event, zone))
    by_day = {str(r.get("tag") or ""): r for r in rows}
    changes: list[Change] = []
    releases: list[Release] = []
    counts: dict[str, int] = {}
    for record in records:
        code = str(record.get("code") or "")
        if not code or str(record.get("status") or "") != ENTERED:
            continue
        entered = _moment(record.get("eingetragenAm"))
        if entered is not None and now - entered < timedelta(minutes=GRACE_MINUTES):
            continue
        days = parse_days(record.get("termine"))
        missing = [d for d in days if d >= today and d not in covered.get(code, set())]
        if not missing:
            continue
        counts[code] = int(misses.get(code, 0)) + 1
        if counts[code] < MISSES_NEEDED:
            continue
        counts.pop(code)
        remaining = tuple(d for d in days if d not in missing)
        offer = str(record.get("angebotsnummer") or "")
        for day in missing:
            row = by_day.get(day.isoformat())
            # Nur Tage, die wirklich unter diesem Angebot gebucht sind; alles andere hat Martin von Hand geändert.
            if not row or not row.get("_id") or str(row.get("status") or "") != BOOKED or str(row.get("angebot") or "") != offer:
                continue
            new = LOCKED if day in blocked else FREE
            changes.append(Change(str(row["_id"]), day, BOOKED, new, code=code, record_id=str(record.get("_id") or ""), offer=offer))
            releases.append(Release(str(record.get("_id") or ""), code, offer, day, new, remaining))
    return changes, counts, releases


def _moment(value: Any) -> datetime | None:
    """Zeitpunkt aus einem Datumsfeld von Wix ({"$date": ...}) oder einem Text."""
    if isinstance(value, Mapping):
        value = value.get("$date")
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def stamp(moment: datetime) -> dict[str, str]:
    """Datumsfeld (Datum und Uhrzeit) für Wix Data."""
    return {"$date": moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}


def code_record(*, code: str, number: str, lexware_id: str, customer_number: str, practice: str, address: str, city: str,
                topics: str, days: int, total: float, extra_km: float, extra_stay: float, now: datetime) -> dict[str, Any]:
    """Felder des Eintrags in der Sammlung "Zugangscodes", wenn das Angebot fertig ist."""
    return {
        "code": code, "angebotsnummer": number, "lexwareId": lexware_id, "kundennummer": customer_number, "praxis": practice,
        "adresse": address, "ort": city, "thema": topics, "status": ACTIVE, "tage": days, "endpreis": round(float(total), 2),
        "zusatzKm": round(float(extra_km), 2), "zusatzSpesen": round(float(extra_stay), 2), "erstelltAm": stamp(now)}
