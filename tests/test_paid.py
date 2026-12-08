import asyncio
import unittest

import corepath  # noqa: F401

from core.ledger import DRAFT, INVOICED, PAID_DONE, PAID_FAILED, PAID_WAITING, Entry, Ledger
from core.paid import PAID_APPROVE, PAID_AUTO, PAID_OFF, PaymentSync, lexware_paid


def run(coro):
    return asyncio.run(coro)


class FakeLexware:
    def __init__(self, status="balanced", open_amount=0):
        self.payment = {"paymentStatus": status, "openAmount": open_amount}
        self.asked = []

    async def get_payment(self, voucher_id):
        self.asked.append(voucher_id)
        return self.payment


class FakeWix:
    def __init__(self, fail=None, found="ev-9"):
        self.calls = []
        self.fail = fail
        self.found = found

    async def locate_event_order(self, order_number, created):
        return self.found

    async def locate_shop_order(self, number, created):
        return self.found

    async def mark_event_order_paid(self, event_id, order_number):
        self.calls.append(("events", event_id, order_number))
        if self.fail:
            raise self.fail

    async def mark_shop_order_paid(self, order_id):
        self.calls.append(("shop", order_id))
        if self.fail:
            raise self.fail


def entry(key="events:A-1", state=INVOICED, status="unpaid", wix=None, test=False, invoice_id="inv-1"):
    source = key.split(":")[0]
    ids = wix if wix is not None else ({"event_id": "ev-1", "order_number": "A-1"} if source == "events" else {"order_id": "o-1"})
    return Entry(key=key, state=state, invoice_id=invoice_id, invoice_number="RE1", test=test,
                 order={"payment": {"status": status}, "customer": {"name": "Max Muster"}, "wix": ids})


def build(entries, mode, lexware=None, wix=None):
    ledger = Ledger()
    for e in entries:
        ledger.entries[e.key] = e
    sent = []

    async def persist():
        pass

    async def notify(title, message):
        sent.append((title, message))

    sync = PaymentSync(ledger, lexware or FakeLexware(), wix if wix is not None else FakeWix(), mode, persist, notify)
    return sync, sent


class LexwarePaid(unittest.TestCase):
    def test_paid_only_when_balanced_and_nothing_open(self):
        self.assertTrue(lexware_paid({"paymentStatus": "balanced", "openAmount": 0}))
        self.assertTrue(lexware_paid({"paymentStatus": "balanced", "openAmount": "0.00"}))
        self.assertFalse(lexware_paid({"paymentStatus": "openRevenue", "openAmount": 540}))
        self.assertFalse(lexware_paid({"paymentStatus": "balanced", "openAmount": 5}))
        self.assertFalse(lexware_paid({}))


class Check(unittest.TestCase):
    def test_auto_marks_events_order_paid(self):
        e = entry()
        sync, sent = build([e], PAID_AUTO)
        self.assertEqual(run(sync.check()), ["events:A-1"])
        self.assertEqual(sync.wix.calls, [("events", "ev-1", "A-1")])
        self.assertEqual(e.paid_state, PAID_DONE)
        self.assertEqual(sent, [])

    def test_auto_marks_shop_order_paid(self):
        e = entry("shop:10001")
        sync, _ = build([e], PAID_AUTO)
        run(sync.check())
        self.assertEqual(sync.wix.calls, [("shop", "o-1")])
        self.assertEqual(e.paid_state, PAID_DONE)

    def test_approve_waits_and_notifies_once(self):
        e = entry()
        sync, sent = build([e], PAID_APPROVE)
        run(sync.check())
        self.assertEqual(e.paid_state, PAID_WAITING)
        self.assertEqual(sync.wix.calls, [])
        self.assertEqual(len(sent), 1)
        self.assertIn("events:A-1", sent[0][1])
        run(sync.check())  # zweiter Lauf: nichts Neues, keine zweite Meldung
        self.assertEqual(len(sent), 1)

    def test_confirm_marks_after_approval(self):
        e = entry()
        sync, _ = build([e], PAID_APPROVE)
        run(sync.check())
        run(sync.confirm("events:A-1"))
        self.assertEqual(e.paid_state, PAID_DONE)
        self.assertEqual(sync.wix.calls, [("events", "ev-1", "A-1")])

    def test_confirm_refused_when_nothing_waits(self):
        sync, _ = build([entry()], PAID_APPROVE)
        with self.assertRaises(ValueError):
            run(sync.confirm("events:A-1"))
        with self.assertRaises(KeyError):
            run(sync.confirm("events:unbekannt"))

    def test_off_does_nothing(self):
        lex = FakeLexware()
        sync, _ = build([entry()], PAID_OFF, lexware=lex)
        self.assertEqual(run(sync.check()), [])
        self.assertEqual(lex.asked, [])

    def test_still_open_in_lexware_is_left_alone(self):
        e = entry()
        sync, sent = build([e], PAID_AUTO, lexware=FakeLexware("openRevenue", 540))
        self.assertEqual(run(sync.check()), [])
        self.assertEqual((e.paid_state, sent), ("", []))

    def test_only_unpaid_final_real_orders_are_checked(self):
        lex = FakeLexware()
        entries = [entry("events:A-1", status="paid"), entry("events:A-2", state=DRAFT), entry("events:A-3", test=True),
                   entry("events:A-4", invoice_id=""), entry("events:A-5")]
        sync, _ = build(entries, PAID_AUTO, lexware=lex)
        run(sync.check())
        self.assertEqual(len(sync.wix.calls), 1)  # nur A-5: die anderen sind bezahlt, Entwurf, Test oder ohne Rechnung
        self.assertEqual(lex.asked, ["inv-1"])
        self.assertEqual(entries[-1].paid_state, PAID_DONE)
        self.assertTrue(all(e.paid_state == "" for e in entries[:-1]))

    def test_voucher_id_limits_the_check(self):
        a, b = entry("events:A-1", invoice_id="inv-a"), entry("shop:2", invoice_id="inv-b")
        sync, _ = build([a, b], PAID_AUTO)
        run(sync.check("inv-b"))
        self.assertEqual((a.paid_state, b.paid_state), ("", PAID_DONE))

    def test_wix_error_is_reported_and_kept(self):
        e = entry()
        sync, sent = build([e], PAID_AUTO, wix=FakeWix(fail=RuntimeError("428")))
        run(sync.check())
        self.assertEqual(e.paid_state, PAID_FAILED)
        self.assertIn("428", e.paid_error)
        self.assertEqual(len(sent), 1)
        run(sync.check())  # kein erneuter Versuch von allein
        self.assertEqual(len(sent), 1)

    def test_missing_wix_ids_are_looked_up_in_wix(self):
        events, shop = entry(wix={}), entry("shop:10001", wix={})
        sync, _ = build([events, shop], PAID_AUTO)
        run(sync.check())
        self.assertEqual(sync.wix.calls, [("events", "ev-9", "A-1"), ("shop", "ev-9")])
        self.assertEqual((events.paid_state, shop.paid_state), (PAID_DONE, PAID_DONE))

    def test_order_not_found_in_wix_asks_for_manual_marking(self):
        e = entry(wix={})
        sync, sent = build([e], PAID_AUTO, wix=FakeWix(found=""))
        run(sync.check())
        self.assertEqual(e.paid_state, PAID_FAILED)
        self.assertIn("von Hand", sent[0][1])
        self.assertEqual(sync.wix.calls, [])


if __name__ == "__main__":
    unittest.main()


class WaitingAndAll(unittest.TestCase):
    def test_waiting_lists_waiting_and_failed_only(self):
        a, b, c = entry("events:A-1"), entry("events:A-2"), entry("events:A-3")
        a.paid_state, b.paid_state = PAID_WAITING, PAID_FAILED
        sync, _ = build([a, b, c], PAID_APPROVE)
        self.assertEqual([e.key for e in sync.waiting()], ["events:A-1", "events:A-2"])

    def test_confirm_all_reports_everything_waiting(self):
        a, b = entry("events:A-1"), entry("events:A-2", wix={"event_id": "ev-2", "order_number": "A-2"})
        a.paid_state = b.paid_state = PAID_WAITING
        wix = FakeWix()
        sync, _ = build([a, b], PAID_APPROVE, wix=wix)
        result = run(sync.confirm_all())
        self.assertEqual(result, {"done": ["events:A-1", "events:A-2"], "failed": []})
        self.assertEqual((a.paid_state, b.paid_state), (PAID_DONE, PAID_DONE))
        self.assertEqual(len(wix.calls), 2)

    def test_confirm_all_keeps_going_after_a_failure(self):
        a, b = entry("events:A-1"), entry("events:A-2")
        a.paid_state = b.paid_state = PAID_WAITING
        sync, _ = build([a, b], PAID_APPROVE, wix=FakeWix(fail=RuntimeError("down")))
        result = run(sync.confirm_all())
        self.assertEqual(result["failed"], ["events:A-1", "events:A-2"])
        self.assertEqual(a.paid_state, PAID_FAILED)
