import unittest

import corepath  # noqa: F401

from core.ledger import ERROR, INVOICED, Entry
from core.overview import overview


def entry(key, received, state=INVOICED, **extra):
    return Entry(key=key, state=state, received_at=received, invoice_number=extra.pop("number", ""),
                 order={"customer": {"name": "Max Muster", "company": extra.pop("company", "")}}, **extra)


class Overview(unittest.TestCase):
    def test_newest_first_and_readable_labels(self):
        rows = overview([
            entry("events:A-1", "2026-12-01T10:00:00+00:00", number="RE1", paid_state="done", mail_state="sent"),
            entry("shop:10001", "2026-12-05T09:30:00+00:00", company="Imjo GmbH")])
        self.assertEqual([r["key"] for r in rows], ["shop:10001", "events:A-1"])
        self.assertEqual(rows[0]["kunde"], "Imjo GmbH")
        self.assertEqual(rows[0]["quelle"], "Shop")
        self.assertEqual(rows[0]["eingang"], "2026-12-05 09:30")
        self.assertEqual((rows[1]["status"], rows[1]["rechnung"], rows[1]["bezahlt"], rows[1]["mail"]),
                         ("Rechnung fertig", "RE1", "In Wix bezahlt", "Verschickt"))

    def test_errors_and_test_flag_are_shown_and_empty_fields_stay_empty(self):
        rows = overview([entry("events:A-2", "2026-12-02T10:00:00+00:00", state=ERROR, error="Lexware nicht erreichbar",
                               mail_error="SMTP down", test=True)])
        self.assertEqual(rows[0]["fehler"], "Lexware nicht erreichbar; SMTP down")
        self.assertTrue(rows[0]["test"])
        self.assertEqual((rows[0]["bezahlt"], rows[0]["mail"]), ("", ""))

    def test_limit(self):
        many = [entry(f"events:{i}", f"2026-12-01T10:{i % 60:02d}:00+00:00") for i in range(30)]
        self.assertEqual(len(overview(many, limit=10)), 10)


if __name__ == "__main__":
    unittest.main()
