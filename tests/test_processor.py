import unittest

import corepath  # noqa: F401
from core.ledger import DRAFT, ERROR, INVOICED, PENDING, REJECTED, Ledger
from core.lexware import InvoiceSettings
from core.models import parse_order
from core.processor import MODE_APPROVE, MODE_AUTO, MODE_DRAFT, Processor
from samples import BOOKING_PREPAYMENT, SHOP_PAYPAL


class FakeClient:
    def __init__(self):
        self.created = []
        self.fail_number = 0
        self.fail_pdf = 0

    async def create_invoice(self, payload, finalize):
        self.created.append((payload, finalize))
        return {"id": f"inv-{len(self.created)}"}

    async def get_invoice(self, invoice_id):
        if self.fail_number:
            self.fail_number -= 1
            raise RuntimeError("Lexware nicht erreichbar")
        return {"voucherNumber": "RE0001"}

    async def get_invoice_pdf(self, invoice_id):
        if self.fail_pdf:
            self.fail_pdf -= 1
            raise RuntimeError("PDF nicht bereit")
        return b"%PDF-1.7 test"


class Setup:
    def __init__(self, mode, stored=None):
        self.client = FakeClient()
        self.saved = []
        self.persisted = 0
        self.messages = []
        self.ledger = Ledger(stored)
        self.processor = Processor(
            self.ledger, self.client, InvoiceSettings(), mode, self._persist, self._save_pdf, self._notify)

    async def _persist(self):
        self.persisted += 1

    async def _save_pdf(self, name, data):
        self.saved.append((name, data))
        return f"/config/wix_lexware/{name}.pdf"

    async def _notify(self, title, message):
        self.messages.append((title, message))

    async def receive(self, sample):
        order = parse_order(sample)
        entry, new = await self.processor.receive(order, sample)
        return entry, new


class AutoMode(unittest.IsolatedAsyncioTestCase):
    async def test_full_run_creates_invoice_number_and_pdf(self):
        s = Setup(MODE_AUTO)
        entry, new = await s.receive(SHOP_PAYPAL)
        self.assertTrue(new)
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, INVOICED)
        self.assertEqual(entry.invoice_number, "RE0001")
        self.assertEqual(s.saved, [("RE0001", b"%PDF-1.7 test")])
        self.assertEqual(entry.pdf_path, "/config/wix_lexware/RE0001.pdf")
        self.assertTrue(s.client.created[0][1])  # finalize=True

    async def test_duplicate_webhook_creates_no_second_invoice(self):
        s = Setup(MODE_AUTO)
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        again, new = await s.receive(SHOP_PAYPAL)
        self.assertFalse(new)
        self.assertIs(again, entry)
        await s.processor.process(entry.key)
        self.assertEqual(len(s.client.created), 1)

    async def test_retry_after_failed_pdf_does_not_create_another_invoice(self):
        s = Setup(MODE_AUTO)
        s.client.fail_pdf = 1
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, ERROR)
        self.assertEqual(entry.invoice_id, "inv-1")
        self.assertEqual(entry.invoice_number, "RE0001")
        self.assertIn("PDF nicht bereit", entry.error)
        self.assertEqual(s.messages[-1][0], "Rechnung fehlgeschlagen")
        await s.processor.retry(entry.key)
        self.assertEqual(entry.state, INVOICED)
        self.assertEqual(entry.error, "")
        self.assertEqual(len(s.client.created), 1)

    async def test_retry_after_failed_number_lookup(self):
        s = Setup(MODE_AUTO)
        s.client.fail_number = 1
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, ERROR)
        await s.processor.retry(entry.key)
        self.assertEqual((entry.state, entry.invoice_number, len(s.client.created)), (INVOICED, "RE0001", 1))

    async def test_retry_only_for_failed_orders(self):
        s = Setup(MODE_AUTO)
        entry, _ = await s.receive(SHOP_PAYPAL)
        with self.assertRaises(ValueError):
            await s.processor.retry(entry.key)
        with self.assertRaises(KeyError):
            await s.processor.retry("shop:unbekannt")

    async def test_state_survives_dump_and_load(self):
        s = Setup(MODE_AUTO)
        s.client.fail_pdf = 1
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        restored = Setup(MODE_AUTO, stored=s.ledger.dump())
        again = restored.ledger.entries[entry.key]
        self.assertEqual((again.state, again.invoice_id), (ERROR, "inv-1"))
        await restored.processor.retry(entry.key)
        self.assertEqual(again.state, INVOICED)
        self.assertEqual(restored.client.created, [])


class ApproveMode(unittest.IsolatedAsyncioTestCase):
    async def test_waits_for_approval_then_creates(self):
        s = Setup(MODE_APPROVE)
        entry, _ = await s.receive(BOOKING_PREPAYMENT)
        self.assertEqual(entry.state, PENDING)
        self.assertEqual(s.client.created, [])
        self.assertEqual(s.messages[0][0], "Neue Bestellung wartet auf Freigabe")
        await s.processor.approve(entry.key)
        self.assertEqual(entry.state, INVOICED)
        self.assertEqual(len(s.client.created), 1)

    async def test_reject_creates_nothing_and_blocks_a_second_run(self):
        s = Setup(MODE_APPROVE)
        entry, _ = await s.receive(BOOKING_PREPAYMENT)
        await s.processor.reject(entry.key)
        self.assertEqual(entry.state, REJECTED)
        await s.processor.process(entry.key)
        self.assertEqual(s.client.created, [])
        with self.assertRaises(ValueError):
            await s.processor.approve(entry.key)


class DraftMode(unittest.IsolatedAsyncioTestCase):
    async def test_draft_is_created_without_number_and_pdf(self):
        s = Setup(MODE_DRAFT)
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, DRAFT)
        self.assertFalse(s.client.created[0][1])  # finalize=False
        self.assertEqual((entry.invoice_number, entry.pdf_path, s.saved), ("", "", []))


if __name__ == "__main__":
    unittest.main()
