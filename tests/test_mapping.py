import unittest

import corepath  # noqa: F401
from decimal import Decimal

from core.articles import ArticleRef
from core.inhouse import norm
from core.mapping import (
    TopicRow, form_options, parse_note, rows_from, suggest_roles, suggest_rows, ue_by_topic, usable_services)

TOPIC_A = "Screening in Therapie und Training - 10 UE"
TOPIC_B = "KGG Zertifikat - 40 UE"
SERVICES = {"Inhouse - Screening": {"name": "Inhouse - Screening", "schedule": {"availabilityConstraints": {"sessionDurations": [600]}}},
            "Inhouse - KGG-Zertifikat": {"name": "Inhouse - KGG-Zertifikat", "schedule": {"availabilityConstraints": {"sessionDurations": [2400]}}}}


def art(i, note, title="Artikel"):
    return ArticleRef(i, "SERVICE", title, unit="UE", number=f"N-{i}", note=note)


ARTICLES = [
    art("scr", f"Formular: {TOPIC_A}\nBuchungsservice: Inhouse - Screening"),
    art("kgg", f"Formular: {TOPIC_B}\nBuchungsservice: Inhouse - KGG-Zertifikat"),
    art("hand", "Rolle: Handout"), art("km", "Rolle: Kilometer"), art("sp", "Rolle: Spesen"),
    art("frei", "irgendeine andere Notiz"),
]


class NoteTest(unittest.TestCase):
    def test_parse(self):
        info = parse_note(f"  formular:  {TOPIC_A}\nBUCHUNGSSERVICE: Inhouse - Screening\nRolle: Spesen\nRolle: Unbekannt\nkein Treffer")
        self.assertEqual((info.forms, info.services, info.roles), ((TOPIC_A,), ("Inhouse - Screening",), ("overnight",)))

    def test_empty(self):
        self.assertEqual(parse_note("").forms, ())
        self.assertEqual(parse_note(None).roles, ())


class SuggestTest(unittest.TestCase):
    def test_from_notes(self):
        rows = suggest_rows([TOPIC_A, TOPIC_B], SERVICES, ARTICLES)
        self.assertEqual(rows, [TopicRow(TOPIC_A, "Inhouse - Screening", "scr"), TopicRow(TOPIC_B, "Inhouse - KGG-Zertifikat", "kgg")])

    def test_spaces_and_case_do_not_matter(self):
        rows = suggest_rows(["screening in  therapie und training - 10 ue"], SERVICES, ARTICLES)
        self.assertEqual(rows[0].article, "scr")

    def test_no_note_no_suggestion(self):
        rows = suggest_rows(["Unbekanntes Thema"], SERVICES, ARTICLES)
        self.assertEqual(rows, [TopicRow("Unbekanntes Thema", "", "")])

    def test_service_found_by_topic_name_then_article_by_service(self):
        arts = [art("x", "Buchungsservice: Inhouse - Screening")]
        rows = suggest_rows(["Inhouse - Screening"], SERVICES, arts)
        self.assertEqual(rows, [TopicRow("Inhouse - Screening", "Inhouse - Screening", "x")])

    def test_ambiguous_note_gives_no_article(self):
        arts = [art("a", f"Formular: {TOPIC_A}"), art("b", f"Formular: {TOPIC_A}")]
        self.assertEqual(suggest_rows([TOPIC_A], SERVICES, arts)[0].article, "")

    def test_stored_values_are_never_overwritten(self):
        stored = [TopicRow(TOPIC_A, "Inhouse - KGG-Zertifikat", "kgg")]
        rows = suggest_rows([TOPIC_A], SERVICES, ARTICLES, stored)
        self.assertEqual(rows, [TopicRow(TOPIC_A, "Inhouse - KGG-Zertifikat", "kgg")])

    def test_stored_gaps_are_filled(self):
        rows = suggest_rows([TOPIC_A], SERVICES, ARTICLES, [TopicRow(TOPIC_A, "", "")])
        self.assertEqual(rows, [TopicRow(TOPIC_A, "Inhouse - Screening", "scr")])

    def test_one_row_per_option_adapts_to_count(self):
        options = [f"Thema {i}" for i in range(11)]
        self.assertEqual(len(suggest_rows(options, SERVICES, ARTICLES)), 11)
        self.assertEqual(suggest_rows([], SERVICES, ARTICLES), [])

    def test_roles(self):
        self.assertEqual(suggest_roles(ARTICLES), {"handout": "hand", "km": "km", "overnight": "sp"})
        self.assertEqual(suggest_roles([art("a", "Rolle: Kilometer"), art("b", "Rolle: Kilometer")]), {})


class WixTest(unittest.TestCase):
    FORM = {"id": "f", "fields": [
        {"target": "vorname"},
        {"target": "thema_themen", "view": {"options": [{"label": "A", "value": "A"}, {"label": "B", "value": "B"}, {"label": "A", "value": "A"}]}}]}

    def test_options(self):
        self.assertEqual(form_options(self.FORM, "thema_themen"), ["A", "B"])
        self.assertEqual(form_options(self.FORM, "gibt_es_nicht"), [])

    def test_options_from_validation(self):
        form = {"fields": [{"target": "t", "validation": {"array": {"items": {"string": {"enum": ["X", "Y"]}}}}}]}
        self.assertEqual(form_options(form, "t"), ["X", "Y"])

    def test_usable_services_drop_duplicates_without_duration(self):
        no_duration = {"name": "Inhouse - Screening", "type": "UNKNOWN_SERVICE_TYPE", "schedule": {"availabilityConstraints": {"sessionDurations": []}}}
        ghost = {"name": "Inhouse - Screening in Therapie und Training", "schedule": {"availabilityConstraints": {"sessionDurations": []}}}
        found = usable_services([no_duration, SERVICES["Inhouse - Screening"], ghost])
        self.assertEqual(list(found), ["Inhouse - Screening"])

    def test_ue_from_duration(self):
        rows = [TopicRow(TOPIC_A, "Inhouse - Screening", "scr"), TopicRow(TOPIC_B, "Inhouse - KGG-Zertifikat", "kgg"),
                TopicRow("Ohne", "", ""), TopicRow("Fremd", "Gibt es nicht", "")]
        ue, notes = ue_by_topic(rows, SERVICES, 60)
        self.assertEqual(ue["screeninginth​erapieundtraining-10ue".replace("​", "")], Decimal(10))
        self.assertEqual(len(ue), 2)
        self.assertEqual(len(notes), 2)
        ue45, _ = ue_by_topic(rows[:1], SERVICES, 45)
        self.assertEqual(list(ue45.values()), [Decimal("13.3")])

    def test_rows_from_ignores_garbage(self):
        self.assertEqual(rows_from([{"topic": "A", "service": "S", "article": "x"}, {"service": "S"}, "kaputt", None]),
                         [TopicRow("A", "S", "x")])
        self.assertEqual(rows_from(None), [])


if __name__ == "__main__":
    unittest.main()
