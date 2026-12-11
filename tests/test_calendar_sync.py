import unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo

import corepath  # noqa: F401

from core.calendar_sync import BOOKED, FREE, LOCKED, blocked_days, describe, event_days, make_plan, range_for

BERLIN = ZoneInfo("Europe/Berlin")


def row(day, status, item=None):
    return {"_id": item or f"id-{day}", "tag": day, "status": status}


class EventDays(unittest.TestCase):
    def test_all_day_event_end_is_exclusive(self):
        self.assertEqual(event_days({"start": "2027-06-29", "end": "2027-06-30"}, BERLIN), {date(2027, 6, 29)})

    def test_multi_day_all_day_event(self):
        days = event_days({"start": "2027-06-29", "end": "2027-07-03"}, BERLIN)
        self.assertEqual(days, {date(2027, 6, 29), date(2027, 6, 30), date(2027, 7, 1), date(2027, 7, 2)})

    def test_timed_event_blocks_its_day(self):
        self.assertEqual(event_days({"start": "2027-06-29T10:00:00+02:00", "end": "2027-06-29T11:00:00+02:00"}, BERLIN),
                         {date(2027, 6, 29)})

    def test_event_ending_at_midnight_does_not_take_the_next_day(self):
        self.assertEqual(event_days({"start": "2027-06-29T18:00:00+02:00", "end": "2027-06-30T00:00:00+02:00"}, BERLIN),
                         {date(2027, 6, 29)})

    def test_timed_event_over_midnight_takes_both_days(self):
        days = event_days({"start": "2027-06-29T22:00:00+02:00", "end": "2027-06-30T02:00:00+02:00"}, BERLIN)
        self.assertEqual(days, {date(2027, 6, 29), date(2027, 6, 30)})

    def test_utc_time_is_read_in_local_zone(self):
        # 22:30 UTC am 28.06. ist 00:30 am 29.06. in Berlin
        days = event_days({"start": "2027-06-28T22:30:00+00:00", "end": "2027-06-28T23:30:00+00:00"}, BERLIN)
        self.assertEqual(days, {date(2027, 6, 29)})

    def test_garbage_gives_nothing(self):
        self.assertEqual(event_days({"start": "kaputt"}, BERLIN), set())
        self.assertEqual(event_days({}, BERLIN), set())

    def test_end_before_start_still_blocks_the_start_day(self):
        self.assertEqual(event_days({"start": "2027-06-29", "end": "2027-06-28"}, BERLIN), {date(2027, 6, 29)})

    def test_blocked_days_merges_calendars(self):
        events = [{"start": "2027-06-29", "end": "2027-06-30"}, {"start": "2027-07-01", "end": "2027-07-02"}]
        self.assertEqual(blocked_days(events, BERLIN), {date(2027, 6, 29), date(2027, 7, 1)})


class Planning(unittest.TestCase):
    today = date(2026, 12, 11)

    def test_free_day_with_entry_gets_locked(self):
        plan = make_plan([row("2027-06-29", FREE)], {date(2027, 6, 29)}, self.today)
        self.assertEqual([(c.day, c.old, c.new) for c in plan.to_lock], [(date(2027, 6, 29), FREE, LOCKED)])
        self.assertFalse(plan.to_unlock)

    def test_locked_day_without_entry_gets_released(self):
        plan = make_plan([row("2027-06-29", LOCKED)], set(), self.today)
        self.assertEqual([(c.new) for c in plan.to_unlock], [FREE])

    def test_booked_day_is_never_touched(self):
        plan = make_plan([row("2027-06-29", BOOKED), row("2027-06-30", BOOKED)], {date(2027, 6, 29)}, self.today)
        self.assertFalse(plan)
        self.assertEqual(plan.booked, 2)

    def test_in_sync_is_empty(self):
        plan = make_plan([row("2027-06-29", LOCKED), row("2027-06-30", FREE)], {date(2027, 6, 29)}, self.today)
        self.assertFalse(plan)
        self.assertEqual(plan.considered, 2)

    def test_past_days_are_ignored_but_today_counts(self):
        rows = [row("2026-12-10", FREE), row("2026-12-11", FREE)]
        plan = make_plan(rows, {date(2026, 12, 10), date(2026, 12, 11)}, self.today)
        self.assertEqual([c.day for c in plan.to_lock], [date(2026, 12, 11)])

    def test_calendar_days_without_row_add_nothing(self):
        plan = make_plan([row("2027-06-29", FREE)], {date(2027, 8, 1)}, self.today)
        self.assertFalse(plan)

    def test_unknown_status_and_bad_rows_are_skipped(self):
        rows = [row("2027-06-29", "komisch"), row("kaputt", FREE), {"tag": "2027-06-30", "status": FREE}]
        plan = make_plan(rows, {date(2027, 6, 29), date(2027, 6, 30)}, self.today)
        self.assertFalse(plan)
        self.assertEqual(plan.unknown, 1)

    def test_rows_come_out_sorted(self):
        plan = make_plan([row("2027-07-02", FREE), row("2027-06-29", FREE)], {date(2027, 7, 2), date(2027, 6, 29)}, self.today)
        self.assertEqual([c.day for c in plan.to_lock], [date(2027, 6, 29), date(2027, 7, 2)])

    def test_describe(self):
        plan = make_plan([row("2027-06-29", FREE), row("2027-06-30", LOCKED)], {date(2027, 6, 29)}, self.today)
        text = describe(plan)
        self.assertIn("Sperren (1): 29.06.2027", text)
        self.assertIn("Freigeben (1): 30.06.2027", text)
        self.assertEqual(describe(make_plan([], set(), self.today)), "Nichts zu ändern.")


class Window(unittest.TestCase):
    def test_range_runs_from_today_to_day_after_last_row(self):
        rows = [row("2026-12-01", FREE), row("2027-12-31", FREE), row("2027-01-09", FREE)]
        start, end = range_for(rows, date(2026, 12, 11), BERLIN)
        self.assertEqual(start, datetime(2026, 12, 11, tzinfo=BERLIN))
        self.assertEqual(end, datetime(2028, 1, 1, tzinfo=BERLIN))

    def test_no_future_rows_no_range(self):
        self.assertIsNone(range_for([row("2026-12-01", FREE)], date(2026, 12, 11), BERLIN))


if __name__ == "__main__":
    unittest.main()
