import asyncio
import unittest
from datetime import date
from decimal import Decimal

from custom_components.wix_lexware.core.articles import ArticleRef
from custom_components.wix_lexware.core.inhouse import InhouseSettings, norm
from custom_components.wix_lexware.core.quotes import (
    CREATED, DRAFT, ERROR, MODE_APPROVE, MODE_AUTO, PENDING, SKIPPED, QuoteBook, QuoteConfig, QuoteProcessor, overview_rows)

ARTS = {"h": ArticleRef("h", "SERVICE", "Schulung", net=100.0, tax_rate=0.0, unit="UE"),
        "d": ArticleRef("d", "PRODUCT", "Handout", net=10.0, tax_rate=0.0),
        "k": ArticleRef("k", "SERVICE", "Fahrt", net=0.5, tax_rate=0.0),
        "o": ArticleRef("o", "SERVICE", "Spesen", net=20.0, tax_rate=0.0)}


class Client:
    def __init__(self):
        self.created, self.contacts = [], []
        self.customers = []

    async def create_quotation(self, payload, finalize):
        self.created.append((payload, finalize))
        return {"id": "q1"}

    async def get_quotation(self, qid):
        return {"voucherNumber": "AN0001", "expirationDate": "2027-01-07T00:00:00.000+01:00"}

    async def get_quotation_pdf(self, qid):
        return b"%PDF"

    async def get_article(self, aid):
        return ARTS[aid]

    async def find_customers(self, *, email="", name=""):
        return self.customers

    async def get_contact(self, cid):
        return {}

    async def create_contact(self, payload):
        self.contacts.append(payload)
        return "c1"


def sub(i="s1", topics=("KGG",), km_ok=True, participants="8", created="2026-12-08T10:00:00Z"):
    return {"id": i, "createdDate": created, "submissions": {
        "n": "Muster", "v": "Max", "m": "a@b.de", "p": "Praxis", "t": list(topics), "z": participants}}


def make(mode=MODE_AUTO, mail=MODE_AUTO, test=False, km=55.0, start=None):
    client, sent, notes = Client(), [], []
    cfg = QuoteConfig(mode=mode, mail_mode=mail, article_ids={"hours": "h", "handout": "d", "km": "k", "overnight": "o"},
                      field_map={"last_name": "n", "first_name": "v", "email": "m", "practice": "p", "topics": "t",
                                 "participants": "z"}, start_date=start, doodle="https://doodle.example/x", sender="me@x.de")
    settings = InhouseSettings(ue_per_day=10, overnight_multi_km=100, topic_ue={norm("KGG"): Decimal(40)})

    async def distance(inq):
        return (km, "" if km else "keine Route")

    async def noop(): pass
    async def save(name, data): return f"/tmp/{name}.pdf"
    async def notify(t, m): notes.append((t, m))
    async def send(msg, rcpt): sent.append((msg, rcpt))
    proc = QuoteProcessor(QuoteBook(), client, cfg, settings, distance, noop, save, notify, send, test_mode=test)
    return proc, client, sent, notes


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


class FlowTest(unittest.TestCase):
    def test_auto_finalizes_and_mails(self):
        proc, client, sent, _ = make()
        quote, new = run(proc.receive(sub()))
        self.assertTrue(new)
        quote = run(proc.process(quote.key))
        self.assertEqual(quote.state, CREATED)
        self.assertTrue(client.created[0][1])
        self.assertEqual(client.contacts[0]["emailAddresses"], {"business": ["a@b.de"]})
        self.assertEqual(len(sent), 1)
        self.assertIn("AN0001", sent[0][0]["Subject"])
        self.assertIn("https://doodle.example/x", sent[0][0].get_body().get_content())

    def test_duplicate(self):
        proc, *_ = make()
        run(proc.receive(sub()))
        self.assertFalse(run(proc.receive(sub()))[1])

    def test_test_mode_draft_no_mail(self):
        proc, client, sent, _ = make(test=True)
        quote, _ = run(proc.receive(sub()))
        quote = run(proc.process(quote.key))
        self.assertEqual(quote.state, DRAFT)
        self.assertFalse(client.created[0][1])
        self.assertEqual((sent, client.contacts), ([], []))

    def test_fallback_draft_without_distance(self):
        proc, client, sent, notes = make(km=None)
        quote, _ = run(proc.receive(sub()))
        quote = run(proc.process(quote.key))
        self.assertEqual(quote.state, DRAFT)
        self.assertFalse(client.created[0][1])
        self.assertEqual(sent, [])
        self.assertIn("keine Route", quote.review)
        self.assertTrue(notes)

    def test_approve_mode(self):
        proc, client, *_ = make(mode=MODE_APPROVE, mail="approve")
        quote, _ = run(proc.receive(sub()))
        self.assertEqual(quote.state, PENDING)
        quote = run(proc.approve(quote.key))
        self.assertEqual((quote.state, quote.mail_state), (CREATED, "waiting"))
        res = run(proc.send_pending())
        self.assertEqual(res["sent"], [quote.key])

    def test_start_date_skips(self):
        proc, *_ = make(start=date(2027, 1, 1))
        quote, _ = run(proc.receive(sub()))
        self.assertEqual((quote.state, quote.inquiry), (SKIPPED, {}))

    def test_overview(self):
        proc, *_ = make()
        run(proc.receive(sub()))
        self.assertEqual(overview_rows(proc.book)[0]["quelle"], "Angebot")


if __name__ == "__main__":
    unittest.main()
