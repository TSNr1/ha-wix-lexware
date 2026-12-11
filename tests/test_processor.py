import unittest

import corepath  # noqa: F401
from datetime import date

from core.articles import ArticleRef
from core.ledger import DELETED, DRAFT, ERROR, INVOICED, PENDING, REJECTED, SKIPPED, Ledger
from core.lexware import InvoiceSettings
from core.models import parse_order
from core.processor import MODE_APPROVE, MODE_AUTO, Processor
from samples import BOOKING_PREPAYMENT, SHOP_PAYPAL


class FakeClient:
    def __init__(self):
        self.created = []
        self.fail_number = 0
        self.fail_pdf = 0
        self.customers = []      # was find_customers liefert
        self.details = {}        # was get_contact liefert
        self.contacts_created = []
        self.lookups = []
        self.articles = {}       # Artikelnummer -> ID
        self.articles_created = []
        self.price_updates = []

    async def find_customers(self, *, email="", name=""):
        self.lookups.append({"email": email, "name": name})
        return self.customers

    async def get_contact(self, contact_id):
        return self.details.get(contact_id, {})

    async def create_contact(self, payload):
        self.contacts_created.append(payload)
        return f"contact-{len(self.contacts_created)}"

    async def find_article(self, number):
        found = self.articles.get(number)
        if found is None:
            return None
        found = tuple(found) + ("", "", None)[len(found) - 2:]
        return ArticleRef(id=found[0], type=found[1], title=found[2], description=found[3], price=found[4])

    async def update_article_price(self, article_id, amount, vatfree):
        self.price_updates.append((article_id, amount))

    async def create_article(self, payload):
        self.articles_created.append(payload)
        self.articles[payload["articleNumber"]] = (f"art-{len(self.articles_created)}", payload["type"])
        return self.articles[payload["articleNumber"]][0]

    async def create_invoice(self, payload, finalize, preceding_id=""):
        self.created.append((payload, finalize))
        self.preceding = getattr(self, "preceding", []) + [preceding_id]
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
    def __init__(self, mode, stored=None, start_date=None, test_mode=False, test_from=None, test_to=None, sync_prices=False):
        self.client = FakeClient()
        self.saved = []
        self.persisted = 0
        self.messages = []
        self.ledger = Ledger(stored)
        self.processor = Processor(
            self.ledger, self.client, InvoiceSettings(sync_prices=sync_prices), mode, self._persist, self._save_pdf, self._notify,
            start_date=start_date, test_mode=test_mode,
            test_from=test_from, test_to=test_to)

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


class TestMode(unittest.IsolatedAsyncioTestCase):
    __test__ = True

    async def test_creates_only_a_draft_without_number_and_pdf(self):
        s = Setup(MODE_AUTO, test_mode=True)
        entry, _ = await s.receive(SHOP_PAYPAL)
        self.assertTrue(entry.test)
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, DRAFT)
        self.assertFalse(s.client.created[0][1])  # finalize=False
        self.assertEqual((entry.invoice_number, entry.pdf_path, s.saved), ("", "", []))

    async def test_no_approval_and_no_start_date_in_test_mode(self):
        s = Setup(MODE_APPROVE, start_date=date(2026, 12, 8), test_mode=True)
        entry, _ = await s.receive(SHOP_PAYPAL)  # bestellt am 7.12., vor dem Startdatum, und Freigabe-Ablauf
        self.assertEqual(entry.state, "received")
        self.assertEqual(s.messages, [])
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, DRAFT)

    async def test_test_period_limits_test_orders(self):
        # SHOP_PAYPAL ist vom 7.12.2026
        inside = Setup(MODE_AUTO, test_mode=True, test_from=date(2026, 12, 1), test_to=date(2026, 12, 7))
        entry, _ = await inside.receive(SHOP_PAYPAL)
        self.assertEqual(entry.state, "received")
        for kwargs in ({"test_from": date(2026, 12, 8)}, {"test_to": date(2026, 12, 6)}):
            outside = Setup(MODE_AUTO, test_mode=True, **kwargs)
            skipped, _ = await outside.receive(SHOP_PAYPAL)
            self.assertEqual(skipped.state, SKIPPED)
            self.assertTrue(skipped.test)
            self.assertEqual(skipped.order, {})
            # Beim Ausschalten wird auch der ausgelassene Testeintrag vergessen, die Bestellung ist dann wieder frei.
            self.assertEqual(await outside.processor.set_test_mode(False), [skipped.key])

    async def test_switching_off_forgets_test_orders_and_keeps_the_rest(self):
        s = Setup(MODE_AUTO, start_date=date(2026, 12, 8), test_mode=True)
        test_entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(test_entry.key)
        forgotten = await s.processor.set_test_mode(False)
        self.assertEqual(forgotten, [test_entry.key])
        self.assertNotIn(test_entry.key, s.ledger.entries)
        self.assertFalse(s.processor.test_mode)
        # Echt: Dieselbe alte Bestellung liegt jetzt vor dem Startdatum und wird ignoriert, nicht doppelt angelegt.
        again, new = await s.receive(SHOP_PAYPAL)
        self.assertTrue(new)
        self.assertEqual(again.state, SKIPPED)
        self.assertFalse(again.test)

    async def test_live_orders_after_test_mode_are_finalized(self):
        s = Setup(MODE_AUTO, start_date=date(2026, 12, 7), test_mode=True)
        test_entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(test_entry.key)
        await s.processor.set_test_mode(False)
        entry, new = await s.receive(SHOP_PAYPAL)
        self.assertTrue(new)
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, INVOICED)
        self.assertEqual([c[1] for c in s.client.created], [False, True])  # erst Entwurf, dann echte Rechnung

    async def test_test_flag_survives_dump_and_load(self):
        s = Setup(MODE_AUTO, test_mode=True)
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        restored = Setup(MODE_AUTO, stored=s.ledger.dump(), test_mode=False)
        self.assertTrue(restored.ledger.entries[entry.key].test)
        self.assertEqual(await restored.processor.set_test_mode(False), [entry.key])


class StartDate(unittest.IsolatedAsyncioTestCase):
    async def test_order_before_start_date_is_skipped_without_any_effect(self):
        s = Setup(MODE_AUTO, start_date=date(2026, 12, 8))
        entry, new = await s.receive(SHOP_PAYPAL)  # bestellt am 7.12.
        self.assertTrue(new)
        self.assertEqual(entry.state, SKIPPED)
        self.assertIn("2026-12-07", entry.error)
        self.assertIn("2026-12-08", entry.error)
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, SKIPPED)
        self.assertEqual((s.client.created, s.messages, s.saved), ([], [], []))

    async def test_no_customer_data_is_kept_for_skipped_orders(self):
        s = Setup(MODE_AUTO, start_date=date(2026, 12, 8))
        await s.receive(SHOP_PAYPAL)
        import json
        stored = json.dumps(s.ledger.dump())
        self.assertNotIn("erika@example.org", stored)
        self.assertNotIn("Muster", stored)
        self.assertIn("shop:10001", stored)

    async def test_order_on_start_day_is_processed(self):
        s = Setup(MODE_AUTO, start_date=date(2026, 12, 7))
        entry, _ = await s.receive(SHOP_PAYPAL)
        self.assertEqual(entry.state, "received")
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, INVOICED)

    async def test_skipped_order_sent_again_stays_skipped_even_with_earlier_start_date(self):
        s = Setup(MODE_AUTO, start_date=date(2026, 12, 8))
        entry, _ = await s.receive(SHOP_PAYPAL)
        later = Setup(MODE_AUTO, stored=s.ledger.dump(), start_date=date(2026, 1, 1))
        again, new = await later.receive(SHOP_PAYPAL)
        self.assertFalse(new)
        self.assertEqual(again.state, SKIPPED)
        await later.processor.process(entry.key)
        self.assertEqual(later.client.created, [])

    async def test_approval_mode_does_not_ask_about_skipped_orders(self):
        s = Setup(MODE_APPROVE, start_date=date(2026, 12, 8))
        entry, _ = await s.receive(SHOP_PAYPAL)
        self.assertEqual(entry.state, SKIPPED)
        self.assertEqual(s.messages, [])
        with self.assertRaises(ValueError):
            await s.processor.approve(entry.key)

    async def test_start_date_counts_in_local_time(self):
        late_utc = dict(SHOP_PAYPAL, created="2026-12-06T23:30:00+00:00")  # in Berlin schon der 7.12.
        on_time = Setup(MODE_AUTO, start_date=date(2026, 12, 7))
        self.assertEqual((await on_time.receive(late_utc))[0].state, "received")
        too_early = Setup(MODE_AUTO, start_date=date(2026, 12, 8))
        self.assertEqual((await too_early.receive(late_utc))[0].state, SKIPPED)

    async def test_without_start_date_everything_is_processed(self):
        old = dict(SHOP_PAYPAL, created="2020-01-01T10:00:00+01:00")
        s = Setup(MODE_AUTO)
        self.assertEqual((await s.receive(old))[0].state, "received")


if __name__ == "__main__":
    unittest.main()


class ReviewOrders(unittest.IsolatedAsyncioTestCase):
    """Nicht eindeutige Bestellungen: nur Entwurf, auch im echten Betrieb und im Automatikmodus."""

    SAMPLE = {**SHOP_PAYPAL, "review": "Rechnungsadresse unklar"}

    async def test_live_order_with_review_creates_only_a_draft_and_notifies(self):
        s = Setup(MODE_AUTO)
        entry, _ = await s.receive(self.SAMPLE)
        self.assertEqual(entry.state, "received")
        self.assertIn("Rechnungsentwurf bitte prüfen", s.messages[0][0])
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, DRAFT)
        self.assertFalse(s.client.created[0][1])  # finalize=False
        self.assertEqual((entry.invoice_number, entry.pdf_path, s.saved), ("", "", []))

    async def test_review_creates_no_new_contact_but_still_links_a_known_one(self):
        s = Setup(MODE_AUTO)
        entry, _ = await s.receive(self.SAMPLE)
        await s.processor.process(entry.key)
        self.assertEqual((s.client.contacts_created, entry.contact_id), ([], ""))
        s = Setup(MODE_AUTO)
        s.client.customers = [{"id": "known-1"}]
        s.client.details = {"known-1": {"emailAddresses": {"business": [SHOP_PAYPAL["customer"]["email"]]}}}
        entry, _ = await s.receive(self.SAMPLE)
        await s.processor.process(entry.key)
        self.assertEqual((s.client.contacts_created, entry.contact_id), ([], "known-1"))

    async def test_clear_order_still_creates_the_new_contact(self):
        s = Setup(MODE_AUTO)
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        self.assertEqual(len(s.client.contacts_created), 1)

    async def test_review_skips_the_approval_step(self):
        s = Setup(MODE_APPROVE)
        entry, _ = await s.receive(self.SAMPLE)
        self.assertEqual(entry.state, "received")  # nicht PENDING

    async def test_clear_order_is_still_finalized(self):
        s = Setup(MODE_AUTO)
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, INVOICED)
        self.assertTrue(s.client.created[0][1])


class Customers(unittest.IsolatedAsyncioTestCase):
    """Rechnungen gehören zu Kunden in Lexware: vorhandene verwenden, fehlende anlegen, Unklares prüfen lassen."""

    EMAIL = SHOP_PAYPAL["customer"]["email"]

    def known(self, contact_id="c-known", emails=None):
        return {"id": contact_id, "roles": {"customer": {}}, "person": {"lastName": "Muster"},
                "emailAddresses": {"business": emails or [self.EMAIL.upper()]}}

    async def test_existing_customer_is_used_and_nothing_is_created(self):
        s = Setup(MODE_AUTO)
        s.client.customers = [self.known()]
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        self.assertEqual(s.client.created[0][0]["address"], {"contactId": "c-known"})
        self.assertEqual((s.client.contacts_created, entry.contact_id, entry.state), ([], "c-known", INVOICED))

    def stored_address(self, **address):
        contact = self.known()
        contact["addresses"] = {"billing": [{"street": "Trelleborgerstraße 10C", "zip": "18107", "city": "Rostock", **address}]}
        return contact

    async def run_order(self, data, contact):
        s = Setup(MODE_AUTO)
        s.client.customers = [contact]
        entry, _ = await s.receive(data)
        await s.processor.process(entry.key)
        return s, entry

    def with_address(self, street, note=""):
        data = dict(SHOP_PAYPAL, customer=dict(SHOP_PAYPAL["customer"], street=street, zip="18107", city="Rostock"))
        return dict(data, note=note) if note else data

    async def test_different_address_makes_a_draft_and_names_both(self):
        s, entry = await self.run_order(self.with_address("Warnowallee 26"), self.stored_address())
        self.assertEqual((entry.state, entry.contact_id), (DRAFT, "c-known"))
        self.assertFalse(s.client.created[0][1])
        self.assertIn("Warnowallee 26", s.messages[0][1])
        self.assertIn("Trelleborgerstraße 10C", s.messages[0][1])

    async def test_same_address_in_other_spelling_is_still_invoiced(self):
        s, entry = await self.run_order(self.with_address("TRELLEBORGER STR. 10c"), self.stored_address())
        self.assertEqual(entry.state, INVOICED)
        s, entry = await self.run_order(self.with_address("Trelleborgerstraße 10C"), self.known())  # Lexware ohne Adresse
        self.assertEqual(entry.state, INVOICED)

    async def test_note_about_the_address_makes_a_draft_and_creates_no_contact(self):
        note = "Rechnungsadresse: Physiotherapie Meyer, Warnowallee 26, 18107 Rostock"
        s, entry = await self.run_order(self.with_address("Trelleborgerstraße 10C", note), self.stored_address())
        self.assertEqual(entry.state, DRAFT)
        self.assertIn("Warnowallee 26", s.messages[0][1])
        s = Setup(MODE_AUTO)  # neuer Kunde: auch dann kein Kunde mit der falschen Adresse
        entry, _ = await s.receive(self.with_address("Trelleborgerstraße 10C", note))
        await s.processor.process(entry.key)
        self.assertEqual((entry.state, s.client.contacts_created), (DRAFT, []))

    async def test_harmless_note_changes_nothing(self):
        s, entry = await self.run_order(self.with_address("Trelleborgerstraße 10C", "Bitte per Mail senden"), self.stored_address())
        self.assertEqual(entry.state, INVOICED)

    @staticmethod
    def with_article(data, number="KGG-BEIS-0127-EB"):
        return dict(data, items=[dict(data["items"][0], article_number=number, article_title="KGG Beispiel – Early Bird")])

    async def test_event_becomes_a_service_article_and_is_reused(self):
        s = Setup(MODE_AUTO)
        data = self.with_article(dict(SHOP_PAYPAL, source="events"))
        first, _ = await s.receive(data)
        await s.processor.process(first.key)
        article = s.client.articles_created[0]
        self.assertEqual((article["type"], article["articleNumber"], article["unitName"]), ("SERVICE", "KGG-BEIS-0127-EB", "Stück"))
        line = s.client.created[0][0]["lineItems"][0]
        self.assertEqual((line["type"], line["id"]), ("service", "art-1"))
        second, _ = await s.receive(dict(data, order_id="20002"))
        await s.processor.process(second.key)
        self.assertEqual(len(s.client.articles_created), 1)  # der Artikel wird wiederverwendet
        self.assertEqual(s.client.created[1][0]["lineItems"][0]["id"], "art-1")

    async def test_shop_product_becomes_a_product_article(self):
        s = Setup(MODE_AUTO)
        entry, _ = await s.receive(self.with_article(SHOP_PAYPAL))
        await s.processor.process(entry.key)
        self.assertEqual(s.client.articles_created[0]["type"], "PRODUCT")
        self.assertEqual(s.client.created[0][0]["lineItems"][0]["type"], "material")

    async def test_article_of_the_wrong_type_is_not_used(self):
        s = Setup(MODE_AUTO)
        s.client.articles["KGG-BEIS-0127-EB"] = ("art-prod", "PRODUCT")
        entry, _ = await s.receive(self.with_article(dict(SHOP_PAYPAL, source="events")))
        await s.processor.process(entry.key)
        line = s.client.created[0][0]["lineItems"][0]
        self.assertEqual((line["type"], "id" in line, s.client.articles_created), ("custom", False, []))

    async def test_test_mode_uses_existing_articles_but_creates_none(self):
        s = Setup(MODE_AUTO, test_mode=True)
        s.client.articles["KGG-BEIS-0127-EB"] = ("art-old", "SERVICE")
        entry, _ = await s.receive(self.with_article(dict(SHOP_PAYPAL, source="events")))
        await s.processor.process(entry.key)
        self.assertEqual(s.client.articles_created, [])
        self.assertEqual(s.client.created[0][0]["lineItems"][0]["id"], "art-old")
        other, _ = await s.receive(self.with_article(dict(SHOP_PAYPAL, source="events", order_id="20003"), "ANDERE-1"))
        await s.processor.process(other.key)
        self.assertEqual(s.client.created[1][0]["lineItems"][0]["type"], "custom")

    async def test_name_and_description_come_from_the_lexware_article(self):
        s = Setup(MODE_AUTO, test_mode=True)
        s.client.articles["KGG-BEIS-0127-EB"] = (
            "art-old", "SERVICE", "KGG Zertifikat Beispiel 01/2027 – Early Bird", "Einzelticket\n\nTermin: 14.01.2027 - 17.01.2027")
        entry, _ = await s.receive(self.with_article(dict(SHOP_PAYPAL, source="events")))
        await s.processor.process(entry.key)
        line = s.client.created[0][0]["lineItems"][0]
        self.assertEqual(line["name"], "KGG Zertifikat Beispiel 01/2027 – Early Bird")
        self.assertEqual(line["description"], "Einzelticket\n\nTermin: 14.01.2027 - 17.01.2027")

    async def test_article_without_description_keeps_ticket_and_period(self):
        s = Setup(MODE_AUTO, test_mode=True)
        s.client.articles["KGG-BEIS-0127-EB"] = ("art-old", "SERVICE", "Titel aus Lexware", "")
        entry, _ = await s.receive(self.with_article(dict(SHOP_PAYPAL, source="events")))
        await s.processor.process(entry.key)
        line = s.client.created[0][0]["lineItems"][0]
        self.assertEqual(line["name"], "Titel aus Lexware")

    def with_install(self, number="TODAB0150"):
        data = dict(SHOP_PAYPAL, items=[dict(SHOP_PAYPAL["items"][0], unit_gross=549, quantity=1, article_number=number,
                                              article_title="TODAB0150 - Basis", addon_number="INSTALL")])
        return data

    async def test_installation_becomes_its_own_line_with_the_price_from_lexware(self):
        s = Setup(MODE_AUTO, test_mode=True)
        s.client.articles["TODAB0150"] = ("art-basis", "PRODUCT", "TODAB0150 - THEORG Basis 1-5 Mitarbeiter", "Basis Paket", 499.0)
        s.client.articles["INSTALL"] = ("art-inst", "SERVICE", "Installationsservice", "Import in die Praxissoftware", 50.0)
        entry, _ = await s.receive(self.with_install())
        await s.processor.process(entry.key)
        first, second = s.client.created[0][0]["lineItems"]
        self.assertEqual((first["id"], first["type"], first["unitPrice"].get("grossAmount", first["unitPrice"].get("netAmount"))), ("art-basis", "material", 499.0))
        self.assertEqual((second["id"], second["type"], second["name"], second["quantity"]), ("art-inst", "service", "Installationsservice", 1.0))
        self.assertEqual(second["unitPrice"].get("grossAmount", second["unitPrice"].get("netAmount")), 50.0)

    async def test_missing_installation_article_gives_a_single_line_and_a_draft(self):
        s = Setup(MODE_AUTO)
        s.client.articles["TODAB0150"] = ("art-basis", "PRODUCT", "Basis", "", 499.0)
        entry, _ = await s.receive(self.with_install())
        result = await s.processor.process(entry.key)
        lines = s.client.created[0][0]["lineItems"]
        self.assertEqual(len(lines), 1)
        self.assertIn("Installationsservice: Ja", lines[0]["description"])
        self.assertEqual((result.state, s.client.created[0][1]), (DRAFT, False))

    async def test_new_article_gets_the_price_without_installation(self):
        s = Setup(MODE_AUTO)
        s.client.articles["INSTALL"] = ("art-inst", "SERVICE", "Installationsservice", "", 50.0)
        entry, _ = await s.receive(self.with_install())
        await s.processor.process(entry.key)
        created = s.client.articles_created[0]
        self.assertEqual(created["articleNumber"], "TODAB0150")
        self.assertEqual(created["price"].get("grossPrice", created["price"].get("netPrice")), 499.0)

    async def test_prices_follow_wix_only_when_enabled_and_live(self):
        for sync, test, expected in ((True, False, [("art-basis", 499.0)]), (False, False, []), (True, True, [])):
            with self.subTest(sync=sync, test=test):
                s = Setup(MODE_AUTO, test_mode=test, sync_prices=sync)
                s.client.articles["TODAB0150"] = ("art-basis", "PRODUCT", "Basis", "", 449.0)
                s.client.articles["INSTALL"] = ("art-inst", "SERVICE", "Installationsservice", "", 50.0)
                entry, _ = await s.receive(self.with_install())
                await s.processor.process(entry.key)
                self.assertEqual(s.client.price_updates, expected)

    async def test_only_exact_email_matches_count(self):
        s = Setup(MODE_AUTO)
        s.client.customers = [self.known("c-other", ["x" + self.EMAIL])]  # enthält die Adresse nur als Teilstück
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        self.assertEqual(len(s.client.contacts_created), 1)
        self.assertEqual(entry.contact_id, "contact-1")

    async def test_new_customer_is_created_with_role_address_and_email(self):
        s = Setup(MODE_AUTO)
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        payload = s.client.contacts_created[0]
        self.assertEqual(payload["roles"], {"customer": {}})
        self.assertEqual(payload["person"], {"firstName": "Erika", "lastName": "Muster"})
        self.assertEqual(payload["addresses"]["billing"][0]["zip"], "31860")
        self.assertEqual(payload["emailAddresses"], {"business": [self.EMAIL]})
        self.assertEqual(s.client.created[0][0]["address"], {"contactId": "contact-1"})
        self.assertEqual(entry.state, INVOICED)

    async def test_test_mode_uses_existing_customers_but_creates_none(self):
        s = Setup(MODE_AUTO, test_mode=True)
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        self.assertEqual(s.client.contacts_created, [])
        self.assertEqual(s.client.created[0][0]["address"]["name"], "Erika Muster")  # Adresse nur auf der Rechnung
        s2 = Setup(MODE_AUTO, test_mode=True)
        s2.client.customers = [self.known()]
        entry2, _ = await s2.receive(SHOP_PAYPAL)
        await s2.processor.process(entry2.key)
        self.assertEqual(s2.client.created[0][0]["address"], {"contactId": "c-known"})

    async def test_several_matching_customers_make_only_a_draft_and_notify(self):
        s = Setup(MODE_AUTO)
        s.client.customers = [self.known("c1"), self.known("c2")]
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        self.assertEqual((entry.state, entry.draft_only, s.client.created[0][1]), (DRAFT, True, False))
        self.assertEqual(s.client.contacts_created, [])
        self.assertIn("mehrere Kunden", s.messages[-1][1])
        self.assertEqual(s.client.created[0][0]["address"]["name"], "Erika Muster")

    async def test_company_is_found_by_exact_name_only(self):
        sample = {**BOOKING_PREPAYMENT}
        company = sample["customer"].get("company") or sample["customer"]["name"]
        sample = {**sample, "customer": {**sample["customer"], "company": company}}
        s = Setup(MODE_AUTO)
        s.client.customers = [{"id": "c-co", "company": {"name": company.upper()}}, {"id": "c-x", "company": {"name": company + " Nord"}}]
        entry, _ = await s.receive(sample)
        await s.processor.process(entry.key)
        self.assertEqual(s.client.lookups[0], {"email": "", "name": company})
        self.assertEqual(entry.contact_id, "c-co")

    async def test_retry_reuses_the_created_customer(self):
        s = Setup(MODE_AUTO)
        s.client.fail_number = 1
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, ERROR)
        await s.processor.retry(entry.key)
        self.assertEqual(len(s.client.contacts_created), 1)
        self.assertEqual(len(s.client.created), 1)

    async def test_customer_fields_survive_dump_and_load(self):
        s = Setup(MODE_AUTO)
        s.client.customers = [self.known("c1"), self.known("c2")]
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        again = Ledger(s.ledger.dump()).entries[entry.key]
        self.assertEqual((again.contact_id, again.draft_only), ("", True))


class StatusError(Exception):
    def __init__(self, status):
        super().__init__(f"Lexware meldet Fehler {status}")
        self.status = status


class DraftSync(unittest.IsolatedAsyncioTestCase):
    async def _draft(self, mode=MODE_AUTO):
        s = Setup(mode)
        s.mail_calls = []

        async def after(entry, hold=False):
            s.mail_calls.append((entry.key, hold))

        s.processor._after_invoice = None
        entry, _ = await s.receive(SHOP_PAYPAL)
        entry.draft_only = True
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, DRAFT)
        s.processor._after_invoice = after
        return s, entry

    async def test_draft_finished_by_hand_becomes_an_invoice_and_its_mail_is_held(self):
        s, entry = await self._draft()

        async def get_invoice(invoice_id):
            return {"voucherNumber": "RE0042", "voucherStatus": "open"}
        s.client.get_invoice = get_invoice
        self.assertEqual(await s.processor.sync_drafts(), [entry.key])
        self.assertEqual((entry.state, entry.invoice_number), (INVOICED, "RE0042"))
        self.assertEqual(s.saved[-1][0], "RE0042")
        self.assertEqual(s.mail_calls, [(entry.key, True)])

    async def test_draft_that_is_still_a_draft_stays_untouched(self):
        s, entry = await self._draft()

        async def get_invoice(invoice_id):
            return {"voucherStatus": "draft"}
        s.client.get_invoice = get_invoice
        self.assertEqual(await s.processor.sync_drafts(), [])
        self.assertEqual((entry.state, s.mail_calls), (DRAFT, []))

    async def test_deleted_draft_gets_its_own_state_and_can_be_retried(self):
        s, entry = await self._draft()

        async def get_invoice(invoice_id):
            raise StatusError(404)
        s.client.get_invoice = get_invoice
        self.assertEqual(await s.processor.sync_drafts(), [entry.key])
        self.assertEqual((entry.state, entry.invoice_id), (DELETED, ""))
        s.processor._after_invoice = None

        async def get_invoice_ok(invoice_id):
            return {"voucherNumber": "RE0001"}
        s.client.get_invoice = get_invoice_ok
        await s.processor.retry(entry.key)
        self.assertEqual(len(s.client.created), 2)  # ein neuer Entwurf, weil der alte weg ist

    async def test_lexware_trouble_changes_nothing(self):
        s, entry = await self._draft()

        async def get_invoice(invoice_id):
            raise StatusError(500)
        s.client.get_invoice = get_invoice
        self.assertEqual(await s.processor.sync_drafts(), [])
        self.assertEqual(entry.state, DRAFT)

    async def test_test_drafts_are_ignored(self):
        s = Setup(MODE_AUTO, test_mode=True)
        entry, _ = await s.receive(SHOP_PAYPAL)
        await s.processor.process(entry.key)
        self.assertEqual(await s.processor.sync_drafts(), [])


class BookingInvoice(unittest.IsolatedAsyncioTestCase):
    """Rechnung zu einer Terminbuchung: entsteht aus dem Angebot und läuft sonst wie jede andere Rechnung."""

    def setUp(self):
        from core import booking_invoice as bi

        self.data = bi.order_data(
            offer="AN0042", created="2026-12-12T00:40:00+01:00", name="Anna Muster", company="Praxis Beispiel",
            email="praxis@example.com", street="Hauptstr. 1", zip_code="30159", city="Hannover", item="KGG Schulter",
            total=1700.0, days=[date(2027, 3, 1)], code="K7M2QX9D", quotation_id="q-1", extra_km=False, extra_stay=False)

    def make(self, mode=MODE_AUTO, **kw):
        s = Setup(mode, **kw)
        self.built = []

        async def booking_payload(entry):
            self.built.append(entry.key)
            return {"lineItems": ["aus dem Angebot"]}, "q-1"

        s.processor._booking_invoice = booking_payload
        return s

    async def test_invoice_follows_the_quote_and_is_finalized(self):
        s = self.make()
        entry, new = await s.receive(self.data)
        self.assertTrue(new)
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, INVOICED)
        self.assertEqual(s.client.created, [({"lineItems": ["aus dem Angebot"]}, True)])
        self.assertEqual(s.client.preceding, ["q-1"])
        self.assertEqual(entry.invoice_number, "RE0001")
        self.assertEqual((s.client.lookups, s.client.contacts_created, s.client.articles_created), ([], [], []))  # Angebot liefert alles

    async def test_draft_only_stays_a_draft(self):
        s = self.make()
        entry, _ = await s.receive(self.data)
        entry.draft_only = True
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, DRAFT)
        self.assertFalse(s.client.created[0][1])
        self.assertEqual(entry.pdf_path, "")

    async def test_test_mode_creates_only_a_draft(self):
        s = self.make(test_mode=True)
        entry, _ = await s.receive(self.data)
        await s.processor.process(entry.key)
        self.assertEqual((entry.state, entry.test), (DRAFT, True))

    async def test_approval_mode_waits_for_the_approval(self):
        s = self.make(MODE_APPROVE)
        entry, _ = await s.receive(self.data)
        self.assertEqual(entry.state, PENDING)
        self.assertEqual(s.client.created, [])
        await s.processor.approve(entry.key)
        self.assertEqual(entry.state, INVOICED)

    async def test_second_booking_message_creates_no_second_invoice(self):
        s = self.make()
        entry, _ = await s.receive(self.data)
        await s.processor.process(entry.key)
        _, new = await s.receive(self.data)
        await s.processor.process(entry.key)
        self.assertFalse(new)
        self.assertEqual(len(s.client.created), 1)

    async def test_error_is_logged_and_a_retry_does_not_start_over_after_the_invoice(self):
        s = self.make()
        entry, _ = await s.receive(self.data)
        s.client.fail_number = 1
        await s.processor.process(entry.key)
        self.assertEqual(entry.state, ERROR)
        await s.processor.retry(entry.key)
        self.assertEqual(entry.state, INVOICED)
        self.assertEqual(len(s.client.created), 1)  # die Rechnung war schon angelegt
        self.assertEqual(self.built, [entry.key])
