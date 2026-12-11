"""Kalenderabgleich: welche Tage der Kurstage-Tabelle in Wix sperren oder freigeben, weil in einem Kalender etwas steht.

Reine Logik ohne Home Assistant und ohne Netz, damit sie sich einfach testen lässt.

Regeln (von Martin festgelegt):
- Jeder Kalendereintrag sperrt den ganzen Tag, ein mehrtägiger Eintrag alle seine Tage.
- `frei` wird zu `gesperrt`, wenn ein Eintrag den Tag deckt. `gesperrt` wird wieder `frei`, wenn kein Eintrag mehr da ist.
- `belegt` (eine Buchung über die Seite) bleibt unberührt.
- Es werden nur Tage ab dem Prüfdatum betrachtet und nur Tage, die es in der Tabelle schon gibt; neue Tage legt der Abgleich nicht an.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

FREE = "frei"
LOCKED = "gesperrt"
BOOKED = "belegt"


@dataclass(frozen=True)
class Change:
    """Eine geplante Änderung eines Tages in der Tabelle."""
    item_id: str
    day: date
    old: str
    new: str
    code: str = ""        # nur bei der Freigabe einer Buchung: Zugangscode der Buchung
    record_id: str = ""   # ... und der Eintrag dazu in der Sammlung der Zugangscodes
    offer: str = ""       # ... und die Angebotsnummer, unter der der Tag gebucht ist


@dataclass
class Plan:
    to_lock: list[Change] = field(default_factory=list)
    to_unlock: list[Change] = field(default_factory=list)
    to_release: list[Change] = field(default_factory=list)   # gebuchte Tage, deren Kalendertermin gelöscht wurde
    booked: int = 0          # belegte Tage ab dem Prüfdatum (bleiben unberührt)
    considered: int = 0      # Tage der Tabelle ab dem Prüfdatum
    unknown: int = 0         # Tage mit einem anderen Status; sie bleiben unberührt

    @property
    def changes(self) -> list[Change]:
        return [*self.to_lock, *self.to_unlock, *self.to_release]

    def __bool__(self) -> bool:
        return bool(self.to_lock or self.to_unlock or self.to_release)


def _parse(value: Any, zone: ZoneInfo) -> tuple[date, bool, time | None] | None:
    """Beginn oder Ende eines Termins: (Tag, ganztägig, Uhrzeit). Ganztägige Termine kommen als reines Datum."""
    if isinstance(value, datetime):
        local = value.astimezone(zone) if value.tzinfo else value
        return local.date(), False, local.time()
    if isinstance(value, date):
        return value, True, None
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if len(text) == 10:
            try:
                return date.fromisoformat(text), True, None
            except ValueError:
                return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        local = parsed.astimezone(zone) if parsed.tzinfo else parsed
        return local.date(), False, local.time()
    return None


def event_days(event: dict, zone: ZoneInfo) -> set[date]:
    """Alle Tage, die ein Termin berührt. Das Ende eines ganztägigen Termins gilt ausschließlich (Home Assistant und
    Google liefern den Tag *nach* dem letzten Tag); ein Termin, der genau um Mitternacht endet, zählt den letzten Tag nicht mit."""
    start = _parse(event.get("start"), zone)
    if start is None:
        return set()
    first = start[0]
    end = _parse(event.get("end"), zone)
    if end is None:
        return {first}
    last = end[0]
    if end[1] or end[2] == time.min:
        last -= timedelta(days=1)
    if last < first:
        last = first
    return {first + timedelta(days=n) for n in range((last - first).days + 1)}


def blocked_days(events: list[dict], zone: ZoneInfo) -> set[date]:
    days: set[date] = set()
    for event in events:
        days |= event_days(event, zone)
    return days


def make_plan(rows: list[dict], blocked: set[date], today: date) -> Plan:
    """Vergleicht die Tage der Tabelle (ab `today`) mit den gesperrten Tagen. `rows`: Felder `_id`, `tag` (JJJJ-MM-TT), `status`."""
    plan = Plan()
    for row in sorted(rows, key=lambda r: str(r.get("tag") or "")):
        try:
            day = date.fromisoformat(str(row.get("tag") or "").strip())
        except ValueError:
            continue
        if day < today or not row.get("_id"):
            continue
        plan.considered += 1
        status = str(row.get("status") or "").strip()
        item = str(row["_id"])
        if status == BOOKED:
            plan.booked += 1
        elif status == FREE and day in blocked:
            plan.to_lock.append(Change(item, day, FREE, LOCKED))
        elif status == LOCKED and day not in blocked:
            plan.to_unlock.append(Change(item, day, LOCKED, FREE))
        elif status not in (FREE, LOCKED):
            plan.unknown += 1
    return plan


def range_for(rows: list[dict], today: date, zone: ZoneInfo) -> tuple[datetime, datetime] | None:
    """Zeitraum, der aus den Kalendern gelesen wird: vom Prüfdatum bis zum Tag nach dem letzten Tag der Tabelle."""
    days = []
    for row in rows:
        try:
            days.append(date.fromisoformat(str(row.get("tag") or "").strip()))
        except ValueError:
            continue
    days = [d for d in days if d >= today]
    if not days:
        return None
    return (datetime.combine(today, time.min, tzinfo=zone),
            datetime.combine(max(days) + timedelta(days=1), time.min, tzinfo=zone))


def describe(plan: Plan) -> str:
    """Kurzer Text für Meldungen: was würde gesperrt oder freigegeben."""
    def fmt(changes: list[Change]) -> str:
        return ", ".join(c.day.strftime("%d.%m.%Y") for c in changes[:15]) + (" …" if len(changes) > 15 else "")
    parts = []
    if plan.to_lock:
        parts.append(f"Sperren ({len(plan.to_lock)}): {fmt(plan.to_lock)}")
    if plan.to_unlock:
        parts.append(f"Freigeben ({len(plan.to_unlock)}): {fmt(plan.to_unlock)}")
    if plan.to_release:
        parts.append(f"Buchung aufgelöst ({len(plan.to_release)}): {fmt(plan.to_release)}")
    return "\n".join(parts) if parts else "Nichts zu ändern."
