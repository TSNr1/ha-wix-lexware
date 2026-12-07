import asyncio
import unittest

import corepath  # noqa: F401

from core.ledger import DRAFT, INVOICED, MAIL_FAILED, MAIL_SENT, MAIL_WAITING, Entry, Ledger
from core.mail import MAIL_APPROVE, MAIL_AUTO, MAIL_OFF, MailSettings, Mailer, build_message, fill, why_not


def run(coro):
    return asyncio.run(coro)


def entry(key="events:A-1", state=INVOICED, test=False, pdf="/x/RE1.pdf", email="kunde@example.org", company="Imjo GmbH"):
    return Entry(key=key, state=state, test=test, pdf_path=pdf, invoice_number="RE2026000114",
                 order={"customer": {"name": "Max Muster", "company": company, "email": email}})


def build(mode, entries, fail=None):
    ledger = Ledger()
    for e in entries:
        ledger.entries[e.key] = e
    sent, notes = [], []

    async def send(message, recipients):
        if fail:
            raise fail
        sent.append((message, recipients))

    async def read_pdf(path):
        return b"%PDF-1.7 test"

    async def persist():
        pass

    async def notify(title, text):
        notes.append((title, text))

    mailer = Mailer(ledger, MailSettings(sender="info@fieom.de", bcc="info@fieom.de"), mode, send, read_pdf, persist, notify)
    return mailer, sent, notes


class Message(unittest.TestCase):
    def test_subject_body_and_attachment(self):
        message = build_message(entry(), MailSettings(sender="info@fieom.de"), b"%PDF-1.7 test")
        self.assertEqual((message["To"], message["From"], message["Subject"]), ("kunde@example.org", "info@fieom.de", "Rechnung RE2026000114"))
        self.assertIn("RE2026000114", message.get_body().get_content())
        attachment = list(message.iter_attachments())[0]
        self.assertEqual((attachment.get_content_type(), attachment.get_filename()), ("application/pdf", "RE2026000114.pdf"))
        self.assertEqual(attachment.get_content(), b"%PDF-1.7 test")

    def test_placeholders_and_unknown_braces(self):
        self.assertEqual(fill("Rechnung {number} für {name}", number="RE1", name="Imjo"), "Rechnung RE1 für Imjo")
        self.assertEqual(fill("Hallo {unbekannt}", number="RE1"), "Hallo {unbekannt}")
        self.assertEqual(fill("kaputt {", number="RE1"), "kaputt {")

    def test_company_name_used_for_the_placeholder(self):
        message = build_message(entry(), MailSettings(sender="a@b.de", body="An {name}"), b"x")
        self.assertEqual(message.get_body().get_content().strip(), "An Imjo GmbH")


class Eligibility(unittest.TestCase):
    def test_reasons(self):
        self.assertEqual(why_not(entry()), "")
        self.assertIn("Test", why_not(entry(test=True)))
        self.assertIn("nicht fertig", why_not(entry(state=DRAFT)))
        self.assertIn("PDF", why_not(entry(pdf="")))
        self.assertIn("E-Mail", why_not(entry(email="")))


class Modes(unittest.TestCase):
    def test_auto_sends_with_bcc_and_records_it(self):
        e = entry()
        mailer, sent, notes = build(MAIL_AUTO, [e])
        run(mailer.after_invoice(e))
        self.assertEqual(sent[0][1], ["kunde@example.org", "info@fieom.de"])
        self.assertEqual((e.mail_state, e.mail_to), (MAIL_SENT, "kunde@example.org"))
        self.assertTrue(e.mail_sent_at)
        self.assertEqual(notes, [])

    def test_approve_waits_then_sends_on_confirmation(self):
        e = entry()
        mailer, sent, notes = build(MAIL_APPROVE, [e])
        run(mailer.after_invoice(e))
        self.assertEqual((e.mail_state, sent), (MAIL_WAITING, []))
        self.assertIn("events:A-1", notes[0][1])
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


if __name__ == "__main__":
    unittest.main()
