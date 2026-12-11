"""Rechnung zu einer Terminbuchung: Positionen aus dem Angebot, Termine, Zusatzkosten bei getrennten Tagen, Zahlungsziel."""
import unittest
from datetime import date

import corepath  # noqa: F401

from core import booking_invoice as bi
from core.inhouse import QUOTE_PAYMENT_TEXT
from core.lexware import InvoiceSettings
from core.ledger import Ledger
from core.models import parse_order
from core.paid import PAID_AUTO, PaymentSync

D = date.fromisoformat
TODAY = D("2026-12-12")
TOPIC, KM, STAY, HANDOUT = "art-topic", "art-km", "art-stay", "art-handout"


def quotation(tax_type="gross", **extra):
    def line(article, name, qty, price, unit="Stück", desc=""):
        unit_price = {"currency": "EUR", "taxRatePercentage": 0.0, "netAmount": price, "grossAmount": price}
        out = {"id": article, "type": "service", "name": name, "quantity": qty, "unitName": unit, "unitPrice": unit_price,
               "discountPercentage": 0.0, "lineItemAmount": qty * price}
        if desc:
            out["description"] = desc
        return out

    return {
        "address": {"contactId": "c-1", "name": "Praxis Beispiel", "street": "Hauptstr. 1", "zip": "30159", "city": "Hannover"},
        "taxConditions": {"taxType": tax_type},
        "lineItems": [line(TOPIC, "KGG Schulter", 16, 90, "UE", "Steuerfrei nach § 4 Nr. 21 UStG*"),
                      line(HANDOUT, "Handout", 10, 5), line(KM, "Kilometer", 400, 0.3), line(STAY, "Spesen", 2, 28)],
        "totalPrice": {"totalGrossAmount": 1700.0}, **extra}


def build(days, **kw):
    options = dict(topic_ids={TOPIC}, km_id=KM, stay_id=STAY, extra_km=True, extra_stay=False, settings=InvoiceSettings(),
                   offer="AN0042", today=TODAY)
    options.update(kw)
    return bi.build_booking_invoice(quotation(), [D(d) for d in days], **options)


class DateSummaryTests(unittest.TestCase):
    def test_summaries(self) -> None:
        s = lambda *days: bi.date_summary([D(d) for d in days])  # noqa: E731
        self.assertEqual(s("2027-01-09"), "09.01.2027")
        self.assertEqual(s("2027-01-09", "2027-01-10"), "09.–10.01.2027")
        self.assertEqual(s("2027-01-09", "2027-01-10", "2027-01-12"), "09.–10.01. und 12.01.2027")
        self.assertEqual(s("2027-01-09", "2027-01-11", "2027-01-13"), "09.01., 11.01. und 13.01.2027")
        self.assertEqual(s("2027-01-30", "2027-01-31", "2027-02-01"), "30.01.–01.02.2027")
        self.assertEqual(s("2027-12-30", "2027-12-31", "2028-01-01"), "30.12.2027–01.01.2028")
        self.assertEqual(s("2027-12-20", "2028-01-10"), "20.12.2027 und 10.01.2028")
        self.assertEqual(s(), "")


class PaymentTermsTests(unittest.TestCase):
    def test_due_six_weeks_before_first_day(self) -> None:
        label, days = bi.payment_terms(D("2027-03-01"), TODAY)
        self.assertEqual(label, "Zahlbar bis spätestens 18.01.2027, sechs Wochen vor Kursbeginn.")
        self.assertEqual(days, 37)  # 12.12.2026 bis 18.01.2027

    def test_short_notice_is_due_at_once(self) -> None:
        label, days = bi.payment_terms(D("2027-01-09"), TODAY)  # nur 28 Tage Vorlauf
        self.assertEqual(days, 0)
        self.assertIn("sofort fällig", label)

    def test_exactly_six_weeks_is_due_at_once(self) -> None:
        self.assertEqual(bi.payment_terms(D("2027-01-23"), TODAY)[1], 0)

    def test_quote_text_has_no_date(self) -> None:
        self.assertNotRegex(QUOTE_PAYMENT_TEXT, r"\d")


class InvoiceTests(unittest.TestCase):
    def test_contiguous_days_copy_the_quote_and_add_dates_to_the_hourly_rate(self) -> None:
        payload = build(["2027-03-01", "2027-03-02"])
        names = [line["name"] for line in payload["lineItems"]]
        self.assertEqual(names, ["KGG Schulter", "Handout", "Kilometer", "Spesen"])
        topic = payload["lineItems"][0]
        self.assertEqual(topic["description"], "Steuerfrei nach § 4 Nr. 21 UStG*\nTermine: 01.–02.03.2027")
        self.assertEqual((topic["quantity"], topic["unitName"], topic["id"]), (16.0, "UE", TOPIC))
        self.assertNotIn("lineItemAmount", topic)
        self.assertEqual(payload["address"], {"contactId": "c-1"})
        self.assertEqual(payload["taxConditions"], {"taxType": "gross"})
        self.assertEqual(payload["voucherDate"][:10], "2026-12-12")
        self.assertEqual(payload["shippingConditions"]["shippingDate"][:10], "2027-03-01")  # Leistungsdatum: erster Tag
        self.assertEqual(payload["shippingConditions"]["shippingType"], "service")
        self.assertIn("Angebot AN0042", payload["remark"])

    def test_payment_terms_follow_the_first_day(self) -> None:
        payload = build(["2027-03-01"])
        terms = payload["paymentConditions"]
        self.assertEqual(terms["paymentTermDuration"], (D("2027-01-18") - TODAY).days)
        self.assertEqual(terms["paymentTermLabel"], "Zahlbar bis spätestens 18.01.2027, sechs Wochen vor Kursbeginn.")

    def test_separate_days_add_extra_lines_for_every_further_trip(self) -> None:
        payload = build(["2027-03-01", "2027-03-03", "2027-03-05"], extra_stay=True)  # drei Blöcke = zwei weitere Anreisen
        extra = payload["lineItems"][4:]
        self.assertEqual([line["name"] for line in extra], ["Kilometer (zusätzliche Anreise)", "Spesen (zusätzliche Anreise)"])
        self.assertEqual(extra[0]["quantity"], 800.0)   # 400 km des Angebots je weitere Anreise
        self.assertEqual(extra[1]["quantity"], 2.0)     # ein weiterer Spesensatz je weitere Anreise
        self.assertEqual(extra[0]["unitPrice"]["grossAmount"], 0.3)
        self.assertEqual(extra[0]["id"], KM)
        self.assertIn("Termine: 01.03., 03.03. und 05.03.2027", payload["lineItems"][0]["description"])

    def test_extra_trip_total_matches_the_hint_on_the_booking_page(self) -> None:
        from core.booking import surcharge

        days = [D(d) for d in ("2027-03-01", "2027-03-03")]
        payload = build(["2027-03-01", "2027-03-03"], extra_stay=True)
        extra_total = sum(line["quantity"] * (line["unitPrice"].get("grossAmount") or line["unitPrice"]["netAmount"])
                          for line in payload["lineItems"][4:])
        self.assertAlmostEqual(extra_total, surcharge(days, 400 * 0.3, 28.0), places=2)

    def test_no_extra_lines_when_the_days_are_contiguous_or_the_quote_has_no_stay(self) -> None:
        self.assertEqual(len(build(["2027-03-01", "2027-03-02"])["lineItems"]), 4)
        self.assertEqual(len(build(["2027-03-01", "2027-03-03"], extra_km=False, extra_stay=False)["lineItems"]), 4)

    def test_only_spesen_when_there_is_no_stay_but_an_extra_day(self) -> None:
        payload = build(["2027-03-01", "2027-03-03"], extra_km=False, extra_stay=True)
        self.assertEqual([line["name"] for line in payload["lineItems"][4:]], ["Spesen (zusätzliche Anreise)"])

    def test_net_quote_keeps_net_amounts(self) -> None:
        raw = quotation("vatfree")
        raw["lineItems"][0]["unitPrice"]["grossAmount"] = 99.0
        payload = bi.build_booking_invoice(
            raw, [D("2027-03-01")], topic_ids={TOPIC}, km_id=KM, stay_id=STAY, extra_km=False, extra_stay=False,
            settings=InvoiceSettings(), today=TODAY)
        self.assertEqual(payload["taxConditions"], {"taxType": "vatfree"})
        self.assertEqual(payload["lineItems"][0]["unitPrice"], {"currency": "EUR", "taxRatePercentage": 0.0, "netAmount": 90.0})

    def test_address_without_contact_is_copied(self) -> None:
        raw = quotation()
        raw["address"] = {"name": "Praxis Beispiel", "street": "Hauptstr. 1", "zip": "30159", "city": "Hannover", "countryCode": "DE"}
        payload = bi.build_booking_invoice(raw, [D("2027-03-01")], topic_ids={TOPIC}, km_id=KM, stay_id=STAY, extra_km=False,
                                           extra_stay=False, settings=InvoiceSettings(), today=TODAY)
        self.assertEqual(payload["address"]["name"], "Praxis Beispiel")
        self.assertEqual(payload["address"]["zip"], "30159")

    def test_tax_note_and_closing_text_in_the_closing_text(self) -> None:
        payload = build(["2027-03-01"], tax_note="Steuerfrei nach § 4 Nr. 21", settings=InvoiceSettings(closing_text="Vielen Dank!"))
        self.assertEqual(payload["remark"].splitlines(), ["Steuerfrei nach § 4 Nr. 21", "Angebot AN0042", "Vielen Dank!"])

    def test_without_days_or_lines_nothing_is_built(self) -> None:
        with self.assertRaises(ValueError):
            build([])
        with self.assertRaises(ValueError):
            bi.build_booking_invoice({"lineItems": []}, [D("2027-03-01")], topic_ids=set(), km_id="", stay_id="",
                                     extra_km=False, extra_stay=False, settings=InvoiceSettings(), today=TODAY)


class OrderDataTests(unittest.TestCase):
    def data(self, **kw):
        options = dict(offer="AN0042", created="2026-12-12T00:40:00+01:00", name="Anna Muster", company="Praxis Beispiel",
                       email="praxis@example.com", street="Hauptstr. 1", zip_code="30159", city="Hannover", item="KGG Schulter",
                       total=1700.0, days=[D("2027-03-02"), D("2027-03-01")], code="K7M2QX9D", quotation_id="q-1",
                       extra_km=True, extra_stay=False)
        options.update(kw)
        return bi.order_data(**options)

    def test_is_a_valid_unpaid_prepayment_order(self) -> None:
        order = parse_order(self.data())
        self.assertEqual((order.source, order.order_id, order.key), ("inhouse", "AN0042", "inhouse:AN0042"))
        self.assertFalse(order.paid)
        self.assertEqual(order.payment_method, "prepayment")
        self.assertEqual((order.service_from, order.service_to), ("2027-03-01", "2027-03-02"))
        self.assertEqual(order.customer.company, "Praxis Beispiel")

    def test_keeps_what_the_invoice_needs(self) -> None:
        booking = self.data()["booking"]
        self.assertEqual(booking, {"code": "K7M2QX9D", "days": ["2027-03-01", "2027-03-02"], "quotation_id": "q-1",
                                   "offer": "AN0042", "extra_km": True, "extra_stay": False})


class NoPaymentReportTests(unittest.IsolatedAsyncioTestCase):
    async def test_booking_invoices_are_never_reported_to_wix(self) -> None:
        """Zu einer Terminbuchung gibt es in Wix keine Bestellung, die man als bezahlt markieren könnte."""
        from core.ledger import INVOICED

        data = self.data = OrderDataTests().data()
        ledger = Ledger()
        entry, _ = ledger.register(parse_order(data), data)
        entry.state, entry.invoice_id = INVOICED, "inv-1"

        class Lexware:
            async def get_payment(self, voucher_id):
                raise AssertionError("darf nicht abgefragt werden")

        sync = PaymentSync(ledger, Lexware(), None, PAID_AUTO, persist=lambda: None, notify=lambda *a: None)
        self.assertEqual(sync.candidates(), [])


if __name__ == "__main__":
    unittest.main()
