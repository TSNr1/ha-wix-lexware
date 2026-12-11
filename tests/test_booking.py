"""Terminbuchung: Zugangscode, Kalendertermine, Zusatzkosten und Freigabe nach dem Löschen des Termins."""
import unittest
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import corepath  # noqa: F401

from core import booking
from core.articles import ArticleRef
from core.calendar_sync import BOOKED, FREE, LOCKED
from core.inhouse import Calculation, booking_extras

ZONE = ZoneInfo("Europe/Berlin")
D = date.fromisoformat


class CodeTests(unittest.TestCase):
    def test_codes_are_random_and_readable(self) -> None:
        codes = {booking.new_code() for _ in range(200)}
        self.assertEqual(len(codes), 200)
        for code in codes:
            self.assertEqual(len(code), 8)
            self.assertFalse(set(code) & set("01OIL"))

    def test_marker_roundtrip(self) -> None:
        self.assertEqual(booking.code_in(f"Kundennummer: 5\nAngebot AN0042 · {booking.marker('K7M2QX9D')}"), "K7M2QX9D")
        self.assertEqual(booking.code_in("Kundennummer: 5"), "")
        self.assertEqual(booking.code_in(None), "")


class DaysTests(unittest.TestCase):
    def test_parse_and_join(self) -> None:
        days = booking.parse_days("2027-06-30, 2027-06-29;kaputt 2027-06-29")
        self.assertEqual(days, [D("2027-06-29"), D("2027-06-30")])
        self.assertEqual(booking.join_days(days), "2027-06-29,2027-06-30")

    def test_blocks_break_on_every_missing_day(self) -> None:
        # Freitag, Montag: das Wochenende unterbricht die Kette ebenso wie jede andere Lücke
        self.assertEqual(booking.blocks([D("2027-06-25"), D("2027-06-28")]), [(D("2027-06-25"),) * 2, (D("2027-06-28"),) * 2])
        self.assertEqual(booking.blocks([D("2027-06-29"), D("2027-06-30"), D("2027-07-01"), D("2027-07-05")]),
                         [(D("2027-06-29"), D("2027-07-01")), (D("2027-07-05"), D("2027-07-05"))])

    def test_surcharge(self) -> None:
        together = [D("2027-06-29"), D("2027-06-30"), D("2027-07-01"), D("2027-07-02")]
        self.assertEqual(booking.surcharge(together, 120.0, 0), 0.0)
        two_by_two = [D("2027-06-29"), D("2027-06-30"), D("2027-07-05"), D("2027-07-06")]
        self.assertEqual(booking.surcharge(two_by_two, 120.0, 0), 120.0)
        four_singles = [D("2027-06-29"), D("2027-07-01"), D("2027-07-05"), D("2027-07-07")]
        self.assertEqual(booking.surcharge(four_singles, 120.0, 0), 360.0)
        self.assertEqual(booking.surcharge(two_by_two, 120.0, 35.5), 155.5)  # hohe Anfahrt: weiterer Spesensatz dazu


RECORD = {
    "_id": "rec1", "code": "K7M2QX9D", "angebotsnummer": "AN0042", "kundennummer": "10005", "praxis": "Praxis Beispiel",
    "adresse": "Hauptstr. 1, 30159 Hannover", "ort": "Hannover", "thema": "KGG Schulter", "status": booking.ENTERED,
    "termine": "2027-06-29,2027-06-30,2027-07-05", "eingetragenAm": {"$date": "2026-12-11T20:00:00.000Z"}}


class EventTests(unittest.TestCase):
    def test_one_event_per_block(self) -> None:
        specs = booking.event_specs(RECORD)
        self.assertEqual(len(specs), 2)
        first = specs[0]
        self.assertEqual(first.summary, "Inhouse KGG Schulter Hannover")
        self.assertEqual(first.location, "Praxis Beispiel, Hauptstr. 1, 30159 Hannover")
        self.assertEqual((first.start, first.end), (D("2027-06-29"), D("2027-07-01")))  # Ende ausschließlich
        self.assertIn("Kundennummer: 10005", first.description)
        self.assertEqual(booking.code_in(first.description), "K7M2QX9D")
        self.assertEqual((specs[1].start, specs[1].end), (D("2027-07-05"), D("2027-07-06")))

    def test_nothing_without_days_or_code(self) -> None:
        self.assertEqual(booking.event_specs({**RECORD, "termine": ""}), [])
        self.assertEqual(booking.event_specs({**RECORD, "code": ""}), [])

    def test_no_customer_number_no_line(self) -> None:
        spec = booking.event_specs({**RECORD, "kundennummer": ""})[0]
        self.assertNotIn("Kundennummer", spec.description)


def day_row(day: str, status: str, offer: str = "") -> dict:
    return {"_id": f"row-{day}", "tag": day, "status": status, "angebot": offer, "name": "x" if offer else "", "email": ""}


def marker_event(first: str, last_exclusive: str, code: str = "K7M2QX9D") -> dict:
    return {"start": first, "end": last_exclusive, "summary": "Inhouse", "description": f"Angebot AN0042 · {booking.marker(code)}"}


class ReleaseTests(unittest.TestCase):
    now = datetime(2027, 1, 10, 12, 0, tzinfo=timezone.utc)
    today = D("2027-01-10")
    rows = [day_row("2027-06-29", BOOKED, "AN0042"), day_row("2027-06-30", BOOKED, "AN0042"), day_row("2027-07-05", BOOKED, "AN0042")]

    def plan(self, events, misses=None, record=RECORD, blocked=None, rows=None):
        return booking.release_plan([record], events, blocked or set(), rows or self.rows, self.today, self.now, misses or {}, ZONE)

    def test_present_events_release_nothing(self) -> None:
        events = [marker_event("2027-06-29", "2027-07-01"), marker_event("2027-07-05", "2027-07-06")]
        changes, counts, _ = self.plan(events)
        self.assertEqual((changes, counts), ([], {}))

    def test_first_missing_run_only_counts(self) -> None:
        changes, counts, _ = self.plan([])
        self.assertEqual(changes, [])
        self.assertEqual(counts, {"K7M2QX9D": 1})

    def test_second_missing_run_releases_all_days(self) -> None:
        changes, counts, releases = self.plan([], misses={"K7M2QX9D": 1})
        self.assertEqual([(c.day, c.old, c.new) for c in changes], [
            (D("2027-06-29"), BOOKED, FREE), (D("2027-06-30"), BOOKED, FREE), (D("2027-07-05"), BOOKED, FREE)])
        self.assertEqual(counts, {})
        self.assertTrue(all(c.code == "K7M2QX9D" and c.record_id == "rec1" and c.offer == "AN0042" for c in changes))
        self.assertEqual(len(releases), 3)

    def test_other_entry_on_the_day_locks_instead_of_freeing(self) -> None:
        changes, _, _ = self.plan([], misses={"K7M2QX9D": 1}, blocked={D("2027-06-30")})
        self.assertEqual({c.day: c.new for c in changes}, {D("2027-06-29"): FREE, D("2027-06-30"): LOCKED, D("2027-07-05"): FREE})

    def test_only_the_deleted_block_is_released(self) -> None:
        changes, _, _ = self.plan([marker_event("2027-06-29", "2027-07-01")], misses={"K7M2QX9D": 1})
        self.assertEqual([c.day for c in changes], [D("2027-07-05")])

    def test_grace_period_after_entry(self) -> None:
        fresh = {**RECORD, "eingetragenAm": {"$date": (self.now - timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M:%S.000Z")}}
        changes, counts, _ = self.plan([], misses={"K7M2QX9D": 5}, record=fresh)
        self.assertEqual((changes, counts), ([], {}))

    def test_past_days_are_ignored(self) -> None:
        old = {**RECORD, "termine": "2026-12-01"}
        changes, counts, _ = self.plan([], record=old)
        self.assertEqual((changes, counts), ([], {}))

    def test_foreign_or_changed_rows_are_not_touched(self) -> None:
        rows = [day_row("2027-06-29", BOOKED, "AN0099"), day_row("2027-06-30", FREE), day_row("2027-07-05", BOOKED, "AN0042")]
        changes, _, _ = self.plan([], misses={"K7M2QX9D": 1}, rows=rows)
        self.assertEqual([c.day for c in changes], [D("2027-07-05")])

    def test_only_entered_records_count(self) -> None:
        changes, counts, _ = self.plan([], misses={"K7M2QX9D": 1}, record={**RECORD, "status": booking.BOOKED_CODE})
        self.assertEqual((changes, counts), ([], {}))

    def test_event_of_another_code_does_not_cover(self) -> None:
        changes, _, _ = self.plan([marker_event("2027-06-29", "2027-07-06", code="ZZZZZZZZ")], misses={"K7M2QX9D": 1})
        self.assertEqual(len(changes), 3)


class ExtrasTests(unittest.TestCase):
    km = ArticleRef(id="km-art", title="Inh_KM", unit="km", price=0.5, tax_rate=0, net=0.5, type="service")
    night = ArticleRef(id="night-art", title="Spesen", unit="Tag", price=35.5, tax_rate=0, net=35.5, type="service")
    lines = [
        {"id": "km-art", "quantity": 240.0, "unitPrice": {"grossAmount": 0.5}},
        {"id": "night-art", "quantity": 3.0, "unitPrice": {"grossAmount": 35.5}}]

    def test_stay_and_far_away(self) -> None:
        calc = Calculation(stay=True, extra_day=True)
        self.assertEqual(booking_extras(calc, self.lines, {"km": self.km, "overnight": self.night}), (120.0, 35.5))

    def test_stay_but_not_far_away(self) -> None:
        calc = Calculation(stay=True)
        self.assertEqual(booking_extras(calc, self.lines, {"km": self.km, "overnight": self.night}), (120.0, 0.0))

    def test_no_stay_means_no_extra_trip(self) -> None:
        self.assertEqual(booking_extras(Calculation(), self.lines, {"km": self.km, "overnight": self.night}), (0.0, 0.0))


class RecordTests(unittest.TestCase):
    def test_code_record_fields(self) -> None:
        now = datetime(2026, 12, 11, 22, 0, tzinfo=timezone.utc)
        record = booking.code_record(
            code="K7M2QX9D", number="AN0042", lexware_id="lw-1", customer_number="10005", practice="Praxis Beispiel",
            address="Hauptstr. 1, 30159 Hannover", city="Hannover", topics="KGG Schulter", days=3, total=1234.5678, extra_km=120,
            extra_stay=0, now=now)
        self.assertEqual(record["status"], booking.ACTIVE)
        self.assertEqual(record["endpreis"], 1234.57)
        self.assertEqual(record["erstelltAm"], {"$date": "2026-12-11T22:00:00.000Z"})
        self.assertEqual(record["tage"], 3)


if __name__ == "__main__":
    unittest.main()
