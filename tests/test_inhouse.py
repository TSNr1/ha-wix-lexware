import unittest

import corepath  # noqa: F401
from datetime import date
from decimal import Decimal

from core.articles import ArticleRef
from core.inhouse import (
    InhouseSettings, Inquiry, build_quotation, calculate, km_from_response, norm, parse_inquiry, topic_key)

SETTINGS = InhouseSettings(
    ue_per_day=10, overnight_single_km=0, overnight_multi_km=100, extra_day_km=200,
    topic_ue={norm("KGG-Zertifikat"): Decimal(40), norm("Screening"): Decimal(10)})


def inquiry(topics=("KGG-Zertifikat",), participants=8):
    return Inquiry(submission_id="s1", created="2026-12-01T10:00:00Z", last_name="Muster", email="a@b.de",
                   practice="Praxis X", participants=participants, topics=topics)


class CalcTest(unittest.TestCase):
    def test_commute(self):
        c = calculate(inquiry(), SETTINGS, 55)
        self.assertEqual((c.days, c.nights, c.km_total), (4, 0, Decimal("440.0")))
        self.assertEqual(c.review, [])

    def test_overnight(self):
        c = calculate(inquiry(), SETTINGS, 150)
        self.assertEqual((c.nights, c.km_total), (4, Decimal("300.0")))

    def test_extra_day(self):
        c = calculate(inquiry(), SETTINGS, 220)
        self.assertEqual((c.nights, c.km_total), (5, Decimal("440.0")))

    def test_single_day_no_overnight(self):
        c = calculate(inquiry(("Screening",)), SETTINGS, 150)
        self.assertEqual((c.days, c.nights, c.km_total), (1, 0, Decimal("300.0")))

    def test_nights_override(self):
        s = InhouseSettings(**{**SETTINGS.__dict__, "topic_nights": {norm("KGG-Zertifikat"): 3}})
        self.assertEqual(calculate(inquiry(), s, 150).nights, 3)

    def test_fallbacks(self):
        self.assertTrue(calculate(inquiry(("Unbekannt",)), SETTINGS, 50).review)
        self.assertTrue(calculate(inquiry(participants=0), SETTINGS, 50).review)
        self.assertTrue(calculate(inquiry(), SETTINGS, None).review)
        self.assertTrue(calculate(inquiry(), SETTINGS, 0).review)
        self.assertTrue(calculate(inquiry(), SETTINGS, 5000).review)

    def test_customer_wishes_need_a_look(self):
        wish = Inquiry(**{**inquiry().__dict__, "notes": "Bitte  nur\nnachmittags " + "x" * 400})
        review = calculate(wish, SETTINGS, 55).review
        self.assertEqual(len(review), 1)
        self.assertTrue(review[0].startswith("Kunde hat Wünsche eingetragen: „Bitte nur nachmittags x"))
        self.assertTrue(review[0].endswith("…“"))
        self.assertLess(len(review[0]), 360)
        self.assertEqual(calculate(inquiry(), SETTINGS, 55).review, [])

    def test_km_response(self):
        self.assertEqual(km_from_response({"routes": [{"distance_meters": 55007}]}), 55.0)
        self.assertIsNone(km_from_response({"routes": []}))


class ParseTest(unittest.TestCase):
    def test_parse(self):
        sub = {"id": "x", "createdDate": "2026-12-01T10:00:00Z",
               "submissions": {"nachname": "Muster", "teiln": "12", "thema": ["A", "B"],
                               "adr": {"streetName": "Weg", "streetNumber": "1", "addressLine2": None, "postalCode": "31860", "city": "Emmerthal"}}}
        m = {"last_name": "nachname", "participants": "teiln", "topics": "thema", "address": "adr"}
        i = parse_inquiry(sub, m)
        self.assertEqual((i.last_name, i.participants, i.topics, i.street, i.zip, i.city),
                         ("Muster", 12, ("A", "B"), "Weg 1", "31860", "Emmerthal"))


class NotesFieldTest(unittest.TestCase):
    SUB = {"id": "x", "createdDate": "2026-12-01T10:00:00Z", "submissions": {"w": "  Wunsch  ", "leer": "  "}}

    def test_neutral_field_role(self):
        self.assertEqual(parse_inquiry(self.SUB, {"notes": "w"}).notes, "Wunsch")
        self.assertEqual(parse_inquiry(self.SUB, {"notes": "leer"}).notes, "")
        self.assertEqual(parse_inquiry(self.SUB, {}).notes, "")  # ohne Zeile wird nichts geprüft


class QuoteTest(unittest.TestCase):
    def test_build(self):
        arts = {topic_key("KGG-Zertifikat"): ArticleRef("h", "SERVICE", "Schulung", price=119.0, net=100.0, tax_rate=19.0, unit="UE"),
                "handout": ArticleRef("d", "PRODUCT", "Handout", net=10.0, tax_rate=7.0),
                "km": ArticleRef("k", "SERVICE", "Fahrt", net=0.5, tax_rate=19.0, unit="km")}
        c = calculate(inquiry(), SETTINGS, 55)
        q = build_quotation(inquiry(), c, arts, SETTINGS, today=date(2026, 12, 8))
        self.assertEqual([l["id"] for l in q["lineItems"]], ["h", "d", "k"])
        self.assertEqual(q["lineItems"][0]["quantity"], 40.0)
        self.assertEqual(q["lineItems"][1]["unitPrice"]["taxRatePercentage"], 19.0)  # Satz der Hauptleistung
        self.assertEqual(q["lineItems"][1]["unitPrice"]["grossAmount"], 11.9)
        self.assertTrue(q["expirationDate"].startswith("2027-01-07"))
        self.assertNotIn("introduction", q)  # die Einleitung kommt aus der Vorlage in Lexware
        self.assertEqual(q["paymentConditions"]["paymentTermLabel"], "Zahlbar bis spätestens sechs Wochen vor Kursbeginn.")

    def test_one_line_per_topic_with_own_article(self):
        arts = {topic_key("KGG-Zertifikat"): ArticleRef("a-kgg", "SERVICE", "KGG", net=100.0, tax_rate=0.0, unit="UE",
                                                         description="KGG-Zertifikat, Hinweis"),
                topic_key("Screening"): ArticleRef("a-scr", "SERVICE", "Screening", net=120.0, tax_rate=0.0, unit="UE"),
                "km": ArticleRef("k", "SERVICE", "Fahrt", net=0.5, tax_rate=0.0, unit="km")}
        inq = inquiry(("Screening", "KGG-Zertifikat"))
        q = build_quotation(inq, calculate(inq, SETTINGS, 55), arts, SETTINGS, today=date(2026, 12, 8))
        self.assertEqual([l["id"] for l in q["lineItems"]], ["a-scr", "a-kgg", "k"])  # Reihenfolge wie im Formular
        self.assertEqual([l["quantity"] for l in q["lineItems"][:2]], [10.0, 40.0])
        self.assertEqual(q["lineItems"][1]["description"], "KGG-Zertifikat, Hinweis")
        self.assertEqual(q["lineItems"][1]["unitName"], "UE")

    def test_without_any_topic_article_is_refused(self):
        with self.assertRaises(ValueError):
            build_quotation(inquiry(), calculate(inquiry(), SETTINGS, 55), {}, SETTINGS, today=date(2026, 12, 8))


if __name__ == "__main__":
    unittest.main()
