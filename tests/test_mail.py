import asyncio
import unittest

import corepath  # noqa: F401

from core.ledger import DRAFT, INVOICED, MAIL_FAILED, MAIL_SENT, MAIL_WAITING, Entry, Ledger
from core.contacts import primary_email
from core.mail import Details, PLACEHOLDERS, MAIL_APPROVE, MAIL_AUTO, MAIL_OFF, MailSettings, Mailer, build_message, fill, placeholders, why_not


def run(coro):
    return asyncio.run(coro)


def entry(key="events:A-1", state=INVOICED, test=False, pdf="/x/RE1.pdf", email="kunde@example.org", company="Imjo GmbH", **extra):
    return Entry(key=key, state=state, test=test, pdf_path=pdf, invoice_number="RE2026000114", **extra,
                 order={"customer": {"name": "Max Muster", "company": company, "email": email}})


def build(mode, entries, fail=None, lookup=None):
    ledger = Ledger()
    for e in entries:
        ledger.entries[e.key] = e
    sent, notes = [], []

    async def send(message, recipients):
        if fail:
            raise fail
        sent.append((message, recipients))

    async def read_pdf(entry):
        return b"%PDF-1.7 test"

    async def persist():
        pass

    async def notify(title, text):
        notes.append((title, text))

    mailer = Mailer(ledger, MailSettings(sender="info@fieom.de", bcc="info@fieom.de"), mode, send, read_pdf, persist, notify, lookup)
    return mailer, sent, notes


class Message(unittest.TestCase):
    def test_subject_body_and_attachment(self):
        e = shop_entry()
        message = build_message(e, MailSettings(sender="info@fieom.de"), b"%PDF-1.7 test", "kunde@example.org")
        self.assertEqual((message["To"], message["From"], message["Subject"]),
                         ("kunde@example.org", "info@fieom.de", "Rechnung RE0001 zur Bestellung 10001"))
        text = message.get_body().get_content()
        self.assertIn("Ihre Bestellung 10001. Im Anhang finden Sie die Rechnung RE0001 für „KGG Augsburg 03/2027 – Early Bird“.", text)
        self.assertTrue(text.rstrip().endswith("Mit freundlichen Grüßen"))  # keine Signatur und keine Firma hinterlegt
        attachment = list(message.iter_attachments())[0]
        self.assertEqual((attachment.get_content_type(), attachment.get_filename()), ("application/pdf", "RE0001.pdf"))
        self.assertEqual(attachment.get_content(), b"%PDF-1.7 test")

    def test_placeholders_and_unknown_braces(self):
        self.assertEqual(fill("Rechnung {number} für {name}", number="RE1", name="Imjo"), "Rechnung RE1 für Imjo")
        self.assertEqual(fill("Hallo {unbekannt}", number="RE1"), "Hallo {unbekannt}")
        self.assertEqual(fill("kaputt {", number="RE1"), "kaputt {")

    def test_company_name_used_for_the_placeholder(self):
        message = build_message(entry(), MailSettings(sender="a@b.de", body="An {name}"), b"x", "kunde@example.org")
        self.assertEqual(message.get_body().get_content().strip(), "An Imjo GmbH")


class Eligibility(unittest.TestCase):
    def test_reasons(self):
        ok = "kunde@example.org"
        self.assertEqual(why_not(entry(), ok), "")
        self.assertIn("Test", why_not(entry(test=True), ok))
        self.assertIn("nicht fertig", why_not(entry(state=DRAFT), ok))
        self.assertIn("PDF", why_not(entry(pdf=""), ok))
        self.assertIn("E-Mail", why_not(entry(), ""))


class Modes(unittest.TestCase):
    def test_auto_sends_with_bcc_and_records_it(self):
        e = entry()
        mailer, sent, notes = build(MAIL_AUTO, [e])
        run(mailer.after_invoice(e))
        self.assertEqual(sent[0][1], ["kunde@example.org", "info@fieom.de"])
        self.assertEqual((e.mail_state, e.mail_to), (MAIL_SENT, "kunde@example.org"))
        self.assertTrue(e.mail_sent_at)
        self.assertEqual(notes, [])

    def test_mark_sent_records_a_hand_made_mailing_without_sending(self):
        e = entry(mail_state=MAIL_WAITING)
        mailer, sent, _ = build(MAIL_APPROVE, [e])
        run(mailer.mark_sent("events:A-1"))
        self.assertEqual((e.mail_state, e.mail_to, sent), (MAIL_SENT, "von Hand verschickt", []))
        self.assertEqual(mailer.waiting(), [])

    def test_mark_sent_refuses_drafts_and_test_orders(self):
        for e in (entry(state=DRAFT), entry(test=True)):
            mailer, _, _ = build(MAIL_APPROVE, [e])
            with self.assertRaises(ValueError):
                run(mailer.mark_sent("events:A-1"))

    def test_hold_makes_even_automatic_mail_wait(self):
        e = entry()
        mailer, sent, _ = build(MAIL_AUTO, [e])
        run(mailer.after_invoice(e, hold=True))
        self.assertEqual((e.mail_state, sent), (MAIL_WAITING, []))

    def test_approve_waits_then_sends_on_confirmation(self):
        e = entry()
        mailer, sent, notes = build(MAIL_APPROVE, [e])
        run(mailer.after_invoice(e))
        self.assertEqual((e.mail_state, sent), (MAIL_WAITING, []))
        self.assertIn("Rechnungsmails verschicken", notes[0][1])
        run(mailer.send("events:A-1"))
        self.assertEqual(e.mail_state, MAIL_SENT)

    def test_off_does_nothing(self):
        e = entry()
        mailer, sent, _ = build(MAIL_OFF, [e])
        run(mailer.after_invoice(e))
        self.assertEqual((e.mail_state, sent), ("", []))

    def test_never_twice_for_the_same_invoice(self):
        e = entry()
        mailer, sent, _ = build(MAIL_AUTO, [e])
        run(mailer.after_invoice(e))
        run(mailer.after_invoice(e))
        self.assertEqual(len(sent), 1)

    def test_failure_is_reported_and_can_be_retried(self):
        e = entry()
        mailer, sent, notes = build(MAIL_AUTO, [e], fail=OSError("Verbindung abgelehnt"))
        run(mailer.after_invoice(e))
        self.assertEqual(e.mail_state, MAIL_FAILED)
        self.assertIn("Verbindung abgelehnt", e.mail_error)
        self.assertEqual(len(notes), 1)
        mailer._send = lambda message, recipients: asyncio.sleep(0)  # Server wieder erreichbar
        run(mailer.send("events:A-1"))
        self.assertEqual((e.mail_state, e.mail_error), (MAIL_SENT, ""))

    def test_send_refuses_drafts_tests_and_unknown_orders(self):
        mailer, sent, _ = build(MAIL_APPROVE, [entry("events:A-2", state=DRAFT), entry("events:A-3", test=True)])
        for key in ("events:A-2", "events:A-3"):
            with self.assertRaises(ValueError):
                run(mailer.send(key))
        with self.assertRaises(KeyError):
            run(mailer.send("events:nicht-da"))
        self.assertEqual(sent, [])


class Pending(unittest.TestCase):
    def test_sends_waiting_and_failed_and_skips_the_rest(self):
        waiting = entry("events:A-1", mail_state=MAIL_WAITING, received_at="2026-12-01T10:00:00+00:00")
        failed = entry("events:A-2", mail_state=MAIL_FAILED, received_at="2026-12-02T10:00:00+00:00")
        no_address = entry("events:A-3", mail_state=MAIL_WAITING, email="", received_at="2026-12-03T10:00:00+00:00")
        done = entry("events:A-4", mail_state=MAIL_SENT, received_at="2026-12-04T10:00:00+00:00")
        plain = entry("events:A-5", received_at="2026-12-05T10:00:00+00:00")
        mailer, sent, _ = build(MAIL_APPROVE, [waiting, failed, no_address, done, plain])
        result = run(mailer.send_pending())
        self.assertEqual(result, {"sent": ["events:A-1", "events:A-2"], "failed": [], "skipped": ["events:A-3"]})
        self.assertEqual(len(sent), 2)
        self.assertEqual((waiting.mail_state, failed.mail_state, done.mail_state, plain.mail_state),
                         (MAIL_SENT, MAIL_SENT, MAIL_SENT, ""))

    def test_reports_a_failing_server_per_order(self):
        e = entry("events:A-1", mail_state=MAIL_WAITING)
        mailer, sent, _ = build(MAIL_APPROVE, [e], fail=OSError("down"))
        self.assertEqual(run(mailer.send_pending()), {"sent": [], "failed": ["events:A-1"], "skipped": []})


def shop_entry(**extra):
    order = {"source": "shop", "order_id": "10001", "created": "2026-12-01T10:00:00+01:00",
             "payment": {"method": "paypal", "status": "paid"},
             "customer": {"name": "Max Muster", "company": "", "email": "max@example.org"},
             "items": [{"name": "Zubehör", "quantity": 1, "unit_gross": 20, "tax_rate": 0},
                       {"name": "Ticket", "quantity": 2, "unit_gross": 230, "tax_rate": 0,
                        "article_title": "KGG Augsburg 03/2027 – Early Bird"}],
             "service_from": "2027-03-11", "service_to": "2027-03-14"}
    return Entry(key="shop:10001", state=INVOICED, pdf_path="/x/RE1.pdf", invoice_number="RE0001", order=order, **extra)


class Values(unittest.TestCase):
    def test_all_documented_placeholders_exist(self):
        self.assertEqual(set(placeholders(shop_entry())), set(PLACEHOLDERS))

    def test_values_from_lexware(self):
        details = Details(date="2026-11-27T00:00:00.000+01:00", due_date="2026-12-11T00:00:00.000+01:00", total=460.0,
                          pay_text="Zahlbar bis 11.12.2026.", first_name="Maryna", last_name="Kravets")
        v = placeholders(shop_entry(), details)
        self.assertEqual((v["date"], v["due_date"], v["total"]), ("27.11.2026", "11.12.2026", "460,00 €"))
        self.assertEqual((v["first_name"], v["last_name"], v["paid"]), ("Maryna", "Kravets", "Zahlbar bis 11.12.2026."))

    def test_values_from_the_order_when_lexware_is_silent(self):
        v = placeholders(shop_entry())
        self.assertEqual(v["total"], "480,00 €")
        self.assertEqual((v["date"], v["due_date"]), ("siehe Rechnung", "siehe Rechnung"))
        self.assertEqual((v["first_name"], v["last_name"]), ("Max", "Muster"))
        self.assertEqual((v["order_id"], v["number"], v["name"]), ("10001", "RE0001", "Max Muster"))
        self.assertEqual(v["item"], "KGG Augsburg 03/2027 – Early Bird")
        self.assertEqual(v["service_date"], "11.03.2027 – 14.03.2027")
        self.assertIn("beglichen", v["paid"])

    def test_unpaid_and_one_day_event(self):
        e = shop_entry()
        e.order["payment"] = {"method": "prepayment", "status": "unpaid"}
        e.order["service_to"] = ""
        v = placeholders(e)
        self.assertIn("überweisen", v["paid"])
        self.assertEqual(v["service_date"], "11.03.2027")

    def test_broken_order_still_gives_values(self):
        e = entry()
        v = placeholders(e)
        self.assertEqual((v["number"], v["item"], v["service_date"], v["total"]), ("RE2026000114", "", "", "siehe Rechnung"))

    def test_customer_and_order_placeholders(self):
        e = shop_entry()
        e.order["customer"].update({"street": "Hauptstr. 1", "zip": "31860", "city": "Emmerthal", "country": "DE"})
        e.order["note"] = "Bitte Rechnung per Mail"
        e.order["items"][1]["participants"] = "Anna, Ben"
        v = placeholders(e)
        self.assertEqual(v["customer_address"], "Max Muster\nHauptstr. 1\n31860 Emmerthal\nDE")
        self.assertEqual((v["street"], v["zip"], v["city"], v["country"]), ("Hauptstr. 1", "31860", "Emmerthal", "DE"))
        self.assertEqual((v["customer_email"], v["note"], v["participants"]), ("max@example.org", "Bitte Rechnung per Mail", "Anna, Ben"))
        self.assertEqual((v["payment_method"], v["order_date"], v["source"], v["quantity"]), ("PayPal", "01.12.2026", "Shop", "3"))
        self.assertEqual(v["items"], "1 × Zubehör\n2 × KGG Augsburg 03/2027 – Early Bird")
        self.assertRegex(v["today"], r"^\d{2}\.\d{2}\.\d{4}$")

    def test_default_signature_uses_the_company_and_own_signature_wins(self):
        company = {"company": "FIEOM"}
        self.assertEqual(placeholders(shop_entry(), company=company)["signature"], "Mit freundlichen Grüßen\nFIEOM")
        company["signature"] = "Viele Grüße\n{company}"
        self.assertEqual(placeholders(shop_entry(), company=company)["signature"], "Viele Grüße\nFIEOM")

    def test_company_placeholders_and_signature(self):
        company = {"company_name": "FIEOM", "company_owner": "Martin Römhild", "company_phone": "05155 123",
                   "company_signature": "Mit freundlichen Grüßen\n{owner}, {company}\nTel. {company_phone}"}
        from core.mail import COMPANY_FIELDS
        v = placeholders(shop_entry(), company={name: company.get(key, "") for name, key in COMPANY_FIELDS.items()})
        self.assertEqual((v["company"], v["owner"], v["company_web"]), ("FIEOM", "Martin Römhild", ""))
        self.assertEqual(v["signature"], "Mit freundlichen Grüßen\nMartin Römhild, FIEOM\nTel. 05155 123")

    def test_message_uses_the_new_placeholders(self):
        message = build_message(shop_entry(), MailSettings(sender="a@b.de", subject="{item}", body="{total} bis {due_date}; {paid}"),
                                b"x", "max@example.org", placeholders(shop_entry(), Details(total=480.0, due_date="2026-12-11")))
        self.assertEqual(message["Subject"], "KGG Augsburg 03/2027 – Early Bird")
        self.assertIn("480,00 € bis 11.12.2026", message.get_body().get_content())


class Address(unittest.TestCase):
    def test_lexware_address_wins_over_the_wix_address(self):
        async def lookup(e):
            return Details(address="buchhaltung@imjo.example")
        e = entry()
        mailer, sent, _ = build(MAIL_AUTO, [e], lookup=lookup)
        run(mailer.after_invoice(e))
        self.assertEqual(sent[0][0]["To"], "buchhaltung@imjo.example")
        self.assertEqual(sent[0][1], ["buchhaltung@imjo.example", "info@fieom.de"])
        self.assertEqual(e.mail_to, "buchhaltung@imjo.example")

    def test_falls_back_to_wix_when_lexware_has_none_or_fails(self):
        async def none(e):
            return Details()

        async def broken(e):
            raise OSError("Lexware nicht erreichbar")
        for lookup in (none, broken):
            e = entry()
            mailer, sent, _ = build(MAIL_AUTO, [e], lookup=lookup)
            run(mailer.after_invoice(e))
            self.assertEqual(sent[0][0]["To"], "kunde@example.org")

    def test_confirmation_message_names_the_address(self):
        async def lookup(e):
            return Details(address="buchhaltung@imjo.example")
        e = entry()
        mailer, _, notes = build(MAIL_APPROVE, [e], lookup=lookup)
        run(mailer.after_invoice(e))
        self.assertIn("buchhaltung@imjo.example", notes[0][1])

    def test_primary_email_prefers_business_and_ignores_junk(self):
        contact = {"emailAddresses": {"private": ["privat@example.org"], "business": ["kein-at", " firma@example.org "]}}
        self.assertEqual(primary_email(contact), "firma@example.org")
        self.assertEqual(primary_email({"emailAddresses": {"private": ["privat@example.org"]}}), "privat@example.org")
        self.assertEqual(primary_email({}), "")


if __name__ == "__main__":
    unittest.main()


class FixedAttachments(unittest.TestCase):
    def _mailer(self, e, names, reader):
        mailer, sent, notes = build(MAIL_AUTO, [e])
        mailer.settings = MailSettings(sender="info@fieom.de", attachments=names)
        mailer._read_attachments = reader
        return mailer, sent, notes

    def test_attachments_depend_on_the_source(self):
        async def reader(names):
            return [(n, b"%PDF " + n.encode()) for n in names]

        e = entry()  # events:A-1
        mailer, sent, _ = self._mailer(e, {"events": ("AGB Tickets.pdf",), "shop": ("AGB Shop.pdf",)}, reader)
        run(mailer.after_invoice(e))
        self.assertEqual([p.get_filename() for p in sent[0][0].iter_attachments()], ["RE2026000114.pdf", "AGB Tickets.pdf"])
        shop = entry(key="shop:S-1")
        mailer, sent, _ = self._mailer(shop, {"events": ("AGB Tickets.pdf",), "shop": ("AGB Shop.pdf",)}, reader)
        run(mailer.after_invoice(shop))
        self.assertEqual([p.get_filename() for p in sent[0][0].iter_attachments()], ["RE2026000114.pdf", "AGB Shop.pdf"])

    def test_missing_file_stops_the_mail(self):
        from core.attachments import AttachmentError

        async def reader(names):
            raise AttachmentError("Anhang fehlt im Ordner: AGB.pdf")

        e = entry()
        mailer, sent, notes = self._mailer(e, {"events": ("AGB.pdf",)}, reader)
        run(mailer.after_invoice(e))
        self.assertEqual(sent, [])
        self.assertEqual(e.mail_state, MAIL_FAILED)
        self.assertIn("AGB.pdf", e.mail_error)
        self.assertEqual(len(notes), 1)

    def test_nothing_chosen_changes_nothing(self):
        e = entry()
        mailer, sent, _ = build(MAIL_AUTO, [e])
        run(mailer.after_invoice(e))
        self.assertEqual(len(list(sent[0][0].iter_attachments())), 1)
