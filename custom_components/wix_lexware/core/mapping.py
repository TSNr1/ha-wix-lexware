"""Zuordnung von Formularthemen zu Buchungsservices (Wix) und Artikeln (Lexware).

Die Artikel in Lexware tragen im Feld „Notiz (intern)“ Zeilen der Form

    Formular: <Text der Option im Wix-Formular>
    Buchungsservice: <Name des Buchungsservices in Wix>
    Rolle: Handout | Kilometer | Spesen

Daraus macht dieses Modul Vorschläge für die Einstellungen. Es kennt weder Home Assistant noch das Netz.
Gespeicherte Zuordnungen des Nutzers haben immer Vorrang vor Vorschlägen.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Mapping, Sequence

from .articles import ArticleRef
from .inhouse import service_minutes

NOTE_FORM, NOTE_SERVICE, NOTE_ROLE = "formular", "buchungsservice", "rolle"
# Wort in der Notiz -> Artikelrolle der Angebote
ROLE_WORDS = {"handout": "handout", "handouts": "handout", "kilometer": "km", "km": "km", "fahrtkosten": "km",
              "spesen": "overnight", "uebernachtung": "overnight", "übernachtung": "overnight",
              "uebernachtungen": "overnight", "übernachtungen": "overnight"}
_NOTE_LINE = re.compile(r"^\s*([A-Za-zÄÖÜäöüß]+)\s*:\s*(.+?)\s*$")
TENTH = Decimal("0.1")


def norm(text: Any) -> str:
    """Vergleichsform: ohne Groß-/Kleinschreibung und ohne Leerraum."""
    return re.sub(r"\s+", "", str(text or "")).casefold()


@dataclass(frozen=True)
class NoteInfo:
    forms: tuple[str, ...] = ()
    services: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()


def parse_note(note: str) -> NoteInfo:
    """Liest die Zeilen `Formular:`, `Buchungsservice:` und `Rolle:` aus der Notiz eines Artikels. Anderes wird ignoriert."""
    forms: list[str] = []
    services: list[str] = []
    roles: list[str] = []
    for line in str(note or "").splitlines():
        match = _NOTE_LINE.match(line)
        if not match:
            continue
        key, value = match.group(1).casefold(), match.group(2).strip()
        if key == NOTE_FORM:
            forms.append(value)
        elif key == NOTE_SERVICE:
            services.append(value)
        elif key == NOTE_ROLE:
            role = ROLE_WORDS.get(value.casefold())
            if role:
                roles.append(role)
    return NoteInfo(tuple(forms), tuple(services), tuple(roles))


@dataclass(frozen=True)
class TopicRow:
    """Eine Zeile der Zuordnung: Thema im Formular, Buchungsservice in Wix, Artikel in Lexware (ID)."""
    topic: str
    service: str = ""
    article: str = ""

    def dump(self) -> dict[str, str]:
        return {"topic": self.topic, "service": self.service, "article": self.article}


def rows_from(stored: Any) -> list[TopicRow]:
    """Gespeicherte Zeilen aus den Einstellungen. Ungültiges wird ausgelassen."""
    rows: list[TopicRow] = []
    for raw in stored if isinstance(stored, (list, tuple)) else []:
        if isinstance(raw, Mapping) and str(raw.get("topic") or "").strip():
            rows.append(TopicRow(str(raw["topic"]).strip(), str(raw.get("service") or "").strip(),
                                 str(raw.get("article") or "").strip()))
    return rows


def form_options(form: Mapping[str, Any], field_key: str) -> list[str]:
    """Texte der Auswahloptionen eines Felds im Formular (Mehrfachauswahl, Auswahlliste, Optionsfelder)."""
    wanted = norm(field_key)
    for item in form.get("fields") or form.get("formFields") or []:
        if not isinstance(item, Mapping) or norm(item.get("target")) != wanted:
            continue
        view = item.get("view") if isinstance(item.get("view"), Mapping) else {}
        found = [str(o.get("value") or o.get("label") or "").strip() for o in view.get("options") or [] if isinstance(o, Mapping)]
        if not any(found):  # Werte stehen nur in der Prüfung des Felds
            validation = item.get("validation") if isinstance(item.get("validation"), Mapping) else {}
            array = validation.get("array") if isinstance(validation.get("array"), Mapping) else {}
            items = array.get("items") if isinstance(array.get("items"), Mapping) else validation
            strings = items.get("string") if isinstance(items.get("string"), Mapping) else {}
            found = [str(v).strip() for v in strings.get("enum") or []]
        return [text for text in dict.fromkeys(found) if text]
    return []


def usable_services(services: Iterable[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    """Buchungsservices mit Dauer, nach Namen. Wix liefert manche Dienste doppelt (ohne Dauer): sie fallen weg."""
    found: dict[str, Mapping[str, Any]] = {}
    for svc in services:
        name = str(svc.get("name") or "").strip()
        if name and service_minutes(svc) is not None and name not in found:
            found[name] = svc
    return found


def _unique(matches: Sequence[ArticleRef]) -> ArticleRef | None:
    """Der Artikel, wenn es genau einen gibt. Bei mehreren ist die Zuordnung nicht eindeutig, es gibt keinen Vorschlag."""
    return matches[0] if len(matches) == 1 else None


def suggest_rows(options: Sequence[str], services: Mapping[str, Any], articles: Sequence[ArticleRef],
                 stored: Sequence[TopicRow] = ()) -> list[TopicRow]:
    """Eine Zeile je Option des Formulars. Gespeicherte Werte bleiben, nur Leeres wird aus den Notizen vorgeschlagen."""
    infos = [(article, parse_note(article.note)) for article in articles]
    service_names = {norm(name): name for name in services}
    saved = {norm(row.topic): row for row in stored}
    rows: list[TopicRow] = []
    for topic in options:
        old = saved.get(norm(topic), TopicRow(topic))
        service, article_id = old.service, old.article
        if not article_id:
            hit = _unique([a for a, info in infos if any(norm(f) == norm(topic) for f in info.forms)])
            if hit is None and (service or norm(topic) in service_names):
                wanted = norm(service or service_names[norm(topic)])
                hit = _unique([a for a, info in infos if any(norm(s) == wanted for s in info.services)])
            article_id = hit.id if hit else ""
        if not service:
            chosen = next((info for a, info in infos if a.id == article_id), NoteInfo())
            service = next((service_names[norm(s)] for s in chosen.services if norm(s) in service_names), "")
            if not service and norm(topic) in service_names:
                service = service_names[norm(topic)]
        rows.append(TopicRow(topic, service, article_id))
    return rows


def suggest_roles(articles: Sequence[ArticleRef]) -> dict[str, str]:
    """Artikel für Handout, Kilometer und Spesen nach der Zeile `Rolle:` in der Notiz (nur bei eindeutigem Treffer)."""
    found: dict[str, list[str]] = {}
    for article in articles:
        for role in dict.fromkeys(parse_note(article.note).roles):
            found.setdefault(role, []).append(article.id)
    return {role: ids[0] for role, ids in found.items() if len(ids) == 1}


def ue_by_topic(rows: Sequence[TopicRow], services: Mapping[str, Mapping[str, Any]], minutes_per_ue: int = 60
                ) -> tuple[dict[str, Decimal], list[str]]:
    """UE je Thema aus der Dauer des zugeordneten Buchungsservices. Zweiter Wert: Hinweise zu Unstimmigem."""
    by_name = {norm(name): svc for name, svc in services.items()}
    ue: dict[str, Decimal] = {}
    notes: list[str] = []
    for row in rows:
        if not row.service:
            notes.append(f"Thema „{row.topic}“ hat keinen Buchungsservice")
            continue
        svc = by_name.get(norm(row.service))
        minutes = service_minutes(svc) if svc else None
        if minutes is None:
            notes.append(f"Buchungsservice „{row.service}“ nicht gefunden oder ohne Dauer")
            continue
        ue[norm(row.topic)] = (Decimal(minutes) / Decimal(max(minutes_per_ue, 1))).quantize(TENTH, rounding=ROUND_HALF_UP).normalize()
    return ue, notes
