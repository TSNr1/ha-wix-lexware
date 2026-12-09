import asyncio
import unittest

import corepath  # noqa: F401
from datetime import date, datetime, timedelta
from decimal import Decimal

from core.articles import ArticleRef
from core.inhouse import InhouseSettings, norm
from core.quotes import (
    CREATED, DELETED, DRAFT, ERROR, MODE_APPROVE, MODE_AUTO, PENDING, REJECTED, SKIPPED, QuoteBook, QuoteConfig, QuoteProcessor,
    overview_rows)

ARTS = {"h": ArticleRef("h", "SERVICE", "Schulung", net=100.0, tax_rate=0.0, unit="UE"),
        "d": ArticleRef("d", "PRODUCT", "Handout", net=10.0, tax_rate=0.0),
        "k": ArticleRef("k", "SERVICE", "Fahrt", net=0.5, tax_rate=0.0),
        "o": ArticleRef("o", "SERVICE", "Spesen", net=20.0, tax_rate=0.0),
        "s": ArticleRef("s", "SERVICE", "Screening", net=120.0, tax_rate=0.0, unit="UE"),
        "t": ArticleRef("t", "SERVICE", "Mit Steuer", net=120.0, tax_rate=19.0, unit="UE")}


class LexwareGone(Exception):
    status = 404


class Client:
    def __init__(self):
        self.created, self.contacts = [], []
        self.customers = []
        self.gone, self.status = False, "draft"

    async def create_quotation(self, payload, finalize):
        self.created.append((payload, finalize))
        return {"id": "q1"}

    async def get_quotation(self, qid):
        if self.gone:
            raise LexwareGone()
        return {"voucherNumber": "AN0001", "expirationDate": "2027-01-07T00:00:00.000+01:00", "voucherStatus": self.status}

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


def sub(i="s1", topics=("KGG",), km_ok=True, participants="8", created="2026-12-08T10:00:00Z", wishes=""):
    return {"id": i, "createdDate": created, "submissions": {
        "n": "Muster", "v": "Max", "m": "a@b.de", "p": "Praxis", "t": list(topics), "z": participants, "w": wishes}}


def make(mode=MODE_AUTO, mail=MODE_AUTO, test=False, km=55.0, start=None, topic_articles=None):
    client, sent, notes = Client(), [], []
    cfg = QuoteConfig(mode=mode, mail_mode=mail, article_ids={"handout": "d", "km": "k", "overnight": "o"},
                      topic_articles={norm("KGG"): "h", norm("Screening"): "s"} if topic_articles is None else topic_articles,
                      field_map={"last_name": "n", "first_name": "v", "email": "m", "practice": "p", "topics": "t",
                                 "participants": "z", "notes": "w"}, start_date=start, doodle="https://doodle.example/x", sender="me@x.de")
    settings = InhouseSettings(ue_per_day=10, overnight_multi_km=100, topic_ue={norm("KGG"): Decimal(40), norm("Screening"): Decimal(10)})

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

    def test_each_topic_is_a_line_with_its_own_article(self):
        proc, client, *_ = make()
        quote, _ = run(proc.receive(sub(topics=("Screening", "KGG"))))
        quote = run(proc.process(quote.key))
        self.assertEqual(quote.state, CREATED)
        lines = client.created[0][0]["lineItems"]
        self.assertEqual([(l["id"], l["quantity"]) for l in lines[:2]], [("s", 10.0), ("h", 40.0)])

    def test_topic_without_article_gives_draft_with_reason(self):
        proc, client, sent, _ = make(topic_articles={norm("KGG"): "h"})
        quote, _ = run(proc.receive(sub(topics=("KGG", "Screening"))))
        quote = run(proc.process(quote.key))
        self.assertEqual(quote.state, DRAFT)
        self.assertIn("Für Thema „Screening“ ist kein Lexware-Artikel zugeordnet", quote.review)
        self.assertEqual([l["id"] for l in client.created[0][0]["lineItems"] if l["id"] in ("h", "s")], ["h"])
        self.assertEqual(sent, [])

    def test_no_topic_article_at_all_is_an_error_and_can_be_retried(self):
        proc, client, *_ = make(topic_articles={})
        quote, _ = run(proc.receive(sub()))
        quote = run(proc.process(quote.key))
        self.assertEqual(quote.state, ERROR)
        self.assertIn("kein Lexware-Artikel zugeordnet", quote.error)
        self.assertEqual(client.created, [])
        proc.config = QuoteConfig(**{**proc.config.__dict__, "topic_articles": {norm("KGG"): "h"}})
        quote = run(proc.retry(quote.key))
        self.assertEqual(quote.state, CREATED)

    def test_different_tax_rates_give_draft(self):
        proc, *_ = make(topic_articles={norm("KGG"): "h", norm("Screening"): "t"})
        quote, _ = run(proc.receive(sub(topics=("KGG", "Screening"))))
        quote = run(proc.process(quote.key))
        self.assertEqual(quote.state, DRAFT)
        self.assertIn("unterschiedliche Steuersätze", quote.review)

    def test_wishes_give_draft_push_and_no_mail(self):
        proc, client, sent, notes = make()
        quote, _ = run(proc.receive(sub(wishes="Bitte nur nachmittags")))
        quote = run(proc.process(quote.key))
        self.assertEqual(quote.state, DRAFT)
        self.assertFalse(client.created[0][1])  # nicht fertiggestellt
        self.assertEqual((sent, client.contacts), ([], []))
        self.assertIn("Bitte nur nachmittags", quote.review)
        self.assertEqual(notes[-1][0], "Angebotsentwurf bitte prüfen")
        self.assertIn("Bitte nur nachmittags", notes[-1][1])
        self.assertIn("Bitte nur nachmittags", overview_rows(proc.book)[0]["fehler"])

    def test_empty_wishes_change_nothing(self):
        proc, client, sent, _ = make()
        quote, _ = run(proc.receive(sub(wishes="")))
        self.assertEqual(run(proc.process(quote.key)).state, CREATED)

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
        row = overview_rows(proc.book)[0]
        self.assertEqual((row["bezahlt"], row["mail"]), ("-", ""))
        self.assertRegex(row["eingang"], r"^\d\d\.\d\d\.\d{4} \d\d:\d\d$")


class SyncTest(unittest.TestCase):
    def _draft(self):
        proc, client, sent, notes = make(km=None, mail=MODE_APPROVE)
        quote, _ = run(proc.receive(sub()))
        run(proc.process(quote.key))
        return proc, client, quote

    def test_deleted_in_lexware(self):
        proc, client, quote = self._draft()
        client.gone = True
        self.assertEqual(run(proc.sync()), [quote.key])
        self.assertEqual((quote.state, quote.quotation_id, quote.number), (DELETED, "", ""))
        self.assertEqual(overview_rows(proc.book)[0]["status"], "In Lexware gelöscht")

    def test_nothing_changes_while_still_a_draft(self):
        proc, client, quote = self._draft()
        self.assertEqual(run(proc.sync()), [])
        self.assertEqual(quote.state, DRAFT)

    def test_finished_by_hand(self):
        proc, client, quote = self._draft()
        client.status = "open"
        self.assertEqual(run(proc.sync()), [quote.key])
        self.assertEqual((quote.state, quote.number, quote.mail_state), (CREATED, "AN0001", "waiting"))

    def test_deleted_waiting_mail_is_dropped(self):
        proc, client, sent, _ = make(mail=MODE_APPROVE)
        quote, _ = run(proc.receive(sub()))
        run(proc.process(quote.key))
        self.assertEqual((quote.state, quote.mail_state), (CREATED, "waiting"))
        client.gone = True
        run(proc.sync())
        self.assertEqual((quote.state, quote.mail_state, sent), (DELETED, "", []))

    def test_retry_after_delete_creates_again(self):
        proc, client, quote = self._draft()
        client.gone = True
        run(proc.sync())
        client.gone = False
        quote = run(proc.retry(quote.key))
        self.assertEqual(len(client.created), 2)
        self.assertEqual(quote.state, DRAFT)

    def test_reject_deleted_keeps_request_known(self):
        proc, client, quote = self._draft()
        client.gone = True
        run(proc.sync())
        run(proc.reject(quote.key))
        self.assertEqual(quote.state, REJECTED)
        self.assertFalse(run(proc.receive(sub()))[1])  # der Abruf nimmt sie nicht noch einmal an

    def test_actionable_and_wrong_states(self):
        proc, client, quote = self._draft()
        self.assertEqual(proc.actionable(), [])
        with self.assertRaises(ValueError):
            run(proc.retry(quote.key))
        with self.assertRaises(ValueError):
            run(proc.reject(quote.key))
        client.gone = True
        run(proc.sync())
        self.assertEqual(proc.actionable(), [quote])

    def test_old_rejected_hidden(self):
        proc, client, quote = self._draft()
        client.gone = True
        run(proc.sync())
        run(proc.reject(quote.key))
        late = datetime.fromisoformat(quote.received_at) + timedelta(days=15)
        self.assertEqual(len(overview_rows(proc.book)), 1)
        self.assertEqual(overview_rows(proc.book, now=late), [])


if __name__ == "__main__":
    unittest.main()


class FixedAttachmentsTest(unittest.TestCase):
    def test_quote_mail_carries_chosen_files(self):
        proc, _, sent, _ = make()
        proc.config = QuoteConfig(**{**proc.config.__dict__, "attachments": ("AGB.pdf",)})

        async def reader(names):
            return [(n, b"%PDF agb") for n in names]

        proc._read_attachments = reader
        quote, _ = run(proc.receive(sub()))
        run(proc.process(quote.key))
        self.assertEqual([p.get_filename() for p in sent[0][0].iter_attachments()], ["AN0001.pdf", "AGB.pdf"])

    def test_missing_file_means_no_mail(self):
        from core.attachments import AttachmentError
        proc, _, sent, notes = make()
        proc.config = QuoteConfig(**{**proc.config.__dict__, "attachments": ("AGB.pdf",)})

        async def reader(names):
            raise AttachmentError("Anhang fehlt")

        proc._read_attachments = reader
        quote, _ = run(proc.receive(sub()))
        quote = run(proc.process(quote.key))
        self.assertEqual(sent, [])
        self.assertTrue(notes)
