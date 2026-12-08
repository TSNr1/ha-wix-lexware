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
                         ("Rechnung fertig", "RE1", "Rechnung bezahlt", "Verschickt"))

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


class PaidColumn(unittest.TestCase):
    def _row(self, status, **extra):
        e = Entry(key="events:A-1", state=INVOICED, received_at="2026-12-01T10:00:00+00:00",
                  order={"customer": {"name": "Max"}, "payment": {"status": status}}, **extra)
        return overview([e])[0]["bezahlt"]

    def test_invoices_paid_when_ordered_show_it(self):
        self.assertEqual(self._row("paid"), "Bei Bestellung bezahlt")

    def test_unpaid_invoices_are_open_until_wix_hears_about_it(self):
        self.assertEqual(self._row("unpaid"), "Offen")
        self.assertEqual(self._row("unpaid", paid_state="waiting"), "Wartet auf Bestätigung")
        self.assertEqual(self._row("unpaid", paid_state="done"), "Rechnung bezahlt")

    def test_drafts_and_test_orders_show_nothing(self):
        self.assertEqual(self._row("paid", test=True), "")
