from datetime import date, datetime
from zoneinfo import ZoneInfo
import unittest

import corepath  # noqa: F401
from core.lexware import InvoiceSettings, build_invoice
from core.models import parse_order
from samples import BOOKING_PREPAYMENT, SHOP_PAYPAL

NOTES = {"booking": "Steuerfrei nach § 4 Nr. 21 a) bb) UStG.", "shop": "Gemäß § 19 UStG keine Umsatzsteuer."}


class BuildInvoice(unittest.TestCase):
    def test_paid_shop_order(self):
        payload = build_invoice(parse_order(SHOP_PAYPAL), InvoiceSettings(), invoice_date=date(2026, 12, 9))
        self.assertEqual(payload["voucherDate"], "2026-12-09T00:00:00.000+01:00")
        self.assertEqual(payload["shippingConditions"]["shippingDate"], "2026-12-07T00:00:00.000+01:00")
        self.assertEqual(payload["taxConditions"], {"taxType": "gross"})
        self.assertEqual(payload["paymentConditions"]["paymentTermDuration"], 0)
        self.assertIn("PayPal", payload["paymentConditions"]["paymentTermLabel"])
        line = payload["lineItems"][0]
        self.assertEqual(line["quantity"], 2.0)
        self.assertEqual(line["unitPrice"], {"currency": "EUR", "taxRatePercentage": 19.0, "grossAmount": 11.9})
        self.assertEqual(payload["address"], {
            "name": "Erika Muster", "countryCode": "DE", "street": "Hauptstr. 1", "zip": "31860", "city": "Emmerthal"})
        self.assertEqual(payload["remark"], "Bestellung 10001")

    def test_discount_line_has_no_service_period(self):
        data = dict(BOOKING_PREPAYMENT, service_from="2027-05-12", service_to="2027-05-14")
        data["items"] = [data["items"][0], {"name": "Rabatt (Gutscheincode CARE)", "quantity": 1, "unit_gross": -5,
                                            "tax_rate": 0, "discount": True}]
        lines = build_invoice(parse_order(data), InvoiceSettings())["lineItems"]
        self.assertIn("Leistungszeitraum", lines[0]["description"])
        self.assertNotIn("description", lines[1])

    def test_participants_stand_under_the_ticket_line_but_not_under_a_discount(self):
        data = dict(BOOKING_PREPAYMENT, service_from="2027-05-12", service_to="2027-05-14")
        data["items"] = [dict(data["items"][0], participants="Max Mustermann, Eva Muster"),
                         {"name": "Rabatt (Gutscheincode CARE)", "quantity": 1, "unit_gross": -5, "tax_rate": 0,
                          "discount": True, "participants": "Max Mustermann"}]
        lines = build_invoice(parse_order(data), InvoiceSettings())["lineItems"]
        self.assertTrue(lines[0]["description"].endswith("Teilnehmer: Max Mustermann, Eva Muster"))
        self.assertIn("Leistungszeitraum", lines[0]["description"])
        self.assertNotIn("description", lines[1])

    def test_closing_text_comes_last_in_the_remark(self):
        settings = InvoiceSettings(tax_notes=NOTES, closing_text="  Vielen Dank für Ihre Bestellung.  ")
        remark = build_invoice(parse_order(SHOP_PAYPAL), settings)["remark"]
        self.assertEqual(remark, "Gemäß § 19 UStG keine Umsatzsteuer.\nBestellung 10001\nVielen Dank für Ihre Bestellung.")
        self.assertEqual(build_invoice(parse_order(SHOP_PAYPAL), InvoiceSettings())["remark"], "Bestellung 10001")

    def test_prepayment_that_is_already_paid_says_bank_transfer(self):
        paid = {**BOOKING_PREPAYMENT, "payment": {"method": "prepayment", "status": "paid"}}
        label = build_invoice(parse_order(paid), InvoiceSettings())["paymentConditions"]["paymentTermLabel"]
        self.assertEqual(label, "Der Rechnungsbetrag wurde bereits per Überweisung beglichen.")

    def test_prepayment_gets_payment_term_and_company_address(self):
        payload = build_invoice(parse_order(BOOKING_PREPAYMENT), InvoiceSettings(payment_term_days=10))
        self.assertEqual(payload["paymentConditions"]["paymentTermDuration"], 10)
        self.assertIn("10 Tagen", payload["paymentConditions"]["paymentTermLabel"])
        self.assertEqual(payload["address"]["name"], "Praxis Mustermann GmbH")
        self.assertEqual(payload["address"]["supplement"], "Max Mustermann")
        self.assertIn("Rechnung bitte an die Praxis.", payload["remark"])
        self.assertEqual(payload["lineItems"][0]["description"], "12.–14. Mai")

    def test_invoice_date_is_the_day_of_creation_not_the_order_day(self):
        payload = build_invoice(parse_order(SHOP_PAYPAL), InvoiceSettings(), invoice_date=date(2026, 12, 20))
        self.assertEqual(payload["voucherDate"], "2026-12-20T00:00:00.000+01:00")

    def test_without_a_given_day_the_invoice_is_dated_today_in_the_set_timezone(self):
        today = datetime.now(ZoneInfo("Europe/Berlin")).date()
        payload = build_invoice(parse_order(SHOP_PAYPAL), InvoiceSettings())
        self.assertTrue(payload["voucherDate"].startswith(today.isoformat()))

    def test_summer_time_offset(self):
        payload = build_invoice(parse_order(SHOP_PAYPAL), InvoiceSettings(), invoice_date=date(2026, 7, 1))
        self.assertEqual(payload["voucherDate"], "2026-07-01T00:00:00.000+02:00")

    def test_service_date_without_event_stays_the_order_day(self):
        data = dict(SHOP_PAYPAL, created="2026-12-06T23:30:00+00:00")  # in Berlin schon der 7.12.
        payload = build_invoice(parse_order(data), InvoiceSettings(), invoice_date=date(2026, 12, 9))
        self.assertEqual(payload["shippingConditions"]["shippingDate"], "2026-12-07T00:00:00.000+01:00")

    def test_vatfree_only_when_enabled_and_all_items_have_rate_zero(self):
        order = parse_order(BOOKING_PREPAYMENT)
        off = build_invoice(order, InvoiceSettings())
        self.assertEqual(off["taxConditions"], {"taxType": "gross"})
        on = build_invoice(order, InvoiceSettings(vatfree_when_zero=True))
        self.assertEqual(on["taxConditions"], {"taxType": "vatfree"})
        self.assertEqual(on["lineItems"][0]["unitPrice"], {"currency": "EUR", "taxRatePercentage": 0.0, "netAmount": 450.0})

        mixed = dict(BOOKING_PREPAYMENT, items=BOOKING_PREPAYMENT["items"] + [
            {"name": "Buch", "unit_gross": 20, "tax_rate": 7}])
        # Der Steuersatz richtet sich nach der Hauptleistung (teuerste Position): hier die 0-%-Buchung, also steuerfrei für alle.
        result = build_invoice(parse_order(mixed), InvoiceSettings(vatfree_when_zero=True))
        self.assertEqual(result["taxConditions"], {"taxType": "vatfree"})
        self.assertEqual({line["unitPrice"]["taxRatePercentage"] for line in result["lineItems"]}, {0.0})
        # Ist die Position mit Steuer die teuerste, gilt ihr Satz für die ganze Rechnung.
        main_taxed = dict(BOOKING_PREPAYMENT, items=[
            {"name": "Buch", "unit_gross": 500, "tax_rate": 7}, {"name": "Kurs", "unit_gross": 20, "tax_rate": 0}])
        result = build_invoice(parse_order(main_taxed), InvoiceSettings(vatfree_when_zero=True))
        self.assertEqual(result["taxConditions"], {"taxType": "gross"})
        self.assertEqual({line["unitPrice"]["taxRatePercentage"] for line in result["lineItems"]}, {7.0})

    def test_prices_are_rounded_to_cents(self):
        data = dict(SHOP_PAYPAL, items=[{"name": "X", "unit_gross": "9.995", "tax_rate": 19}])
        payload = build_invoice(parse_order(data), InvoiceSettings())
        self.assertEqual(payload["lineItems"][0]["unitPrice"]["grossAmount"], 10.0)

    def test_service_date_defaults_to_order_day(self):
        payload = build_invoice(parse_order(SHOP_PAYPAL), InvoiceSettings())
        self.assertEqual(payload["shippingConditions"],
                         {"shippingDate": "2026-12-07T00:00:00.000+01:00", "shippingType": "service"})

    def test_service_date_from_event(self):
        data = dict(BOOKING_PREPAYMENT, service_from="2027-05-12")
        payload = build_invoice(parse_order(data), InvoiceSettings())
        self.assertEqual(payload["shippingConditions"],
                         {"shippingDate": "2027-05-12T00:00:00.000+02:00", "shippingType": "service"})

    def test_multi_day_event_shows_only_the_first_day_as_service_date(self):
        data = dict(BOOKING_PREPAYMENT, service_from="2027-05-12", service_to="2027-05-14")
        payload = build_invoice(parse_order(data), InvoiceSettings())
        self.assertEqual(payload["shippingConditions"], {
            "shippingDate": "2027-05-12T00:00:00.000+02:00", "shippingType": "service"})
        # Der ganze Zeitraum steht im Text der Position.
        self.assertIn("Leistungszeitraum: 12.05.2027 – 14.05.2027", payload["lineItems"][0]["description"])

    def test_same_day_period_is_a_single_service_date(self):
        data = dict(BOOKING_PREPAYMENT, service_from="2027-05-12", service_to="2027-05-12")
        shipping = build_invoice(parse_order(data), InvoiceSettings())["shippingConditions"]
        self.assertEqual(shipping["shippingType"], "service")
        self.assertNotIn("shippingEndDate", shipping)

    def test_tax_note_depends_on_source(self):
        settings = InvoiceSettings(tax_notes=NOTES)
        booking = build_invoice(parse_order(BOOKING_PREPAYMENT), settings)["remark"]
        shop = build_invoice(parse_order(SHOP_PAYPAL), settings)["remark"]
        events = build_invoice(parse_order(dict(SHOP_PAYPAL, source="events")), settings)["remark"]
        self.assertTrue(booking.startswith("Steuerfrei nach § 4 Nr. 21 a) bb) UStG."))  # Steuerhinweis steht ganz oben
        self.assertTrue(shop.startswith("Gemäß § 19 UStG keine Umsatzsteuer."))
        self.assertNotIn("UStG", events)  # für Events ist hier keiner hinterlegt
        self.assertIn("Rechnung bitte an die Praxis.", booking)

    def test_item_period_in_position_text(self):
        data = dict(BOOKING_PREPAYMENT)
        data["items"] = [dict(data["items"][0], description="Kurs A", service_from="2027-05-12", service_to="2027-05-14"),
                         dict(data["items"][0], name="Kurs B", description="", service_from="2027-06-01")]
        payload = build_invoice(parse_order(data), InvoiceSettings())
        self.assertEqual(payload["lineItems"][0]["description"], "Kurs A\nLeistungszeitraum: 12.05.2027 – 14.05.2027")
        self.assertEqual(payload["lineItems"][1]["description"], "Leistungsdatum: 01.06.2027")
        # Leistungsdatum der Rechnung: nur der erste Tag
        self.assertEqual(payload["shippingConditions"], {
            "shippingDate": "2027-05-12T00:00:00.000+02:00", "shippingType": "service"})

    def test_items_fall_back_to_order_period(self):
        data = dict(BOOKING_PREPAYMENT, service_from="2027-05-12", service_to="2027-05-14")
        payload = build_invoice(parse_order(data), InvoiceSettings())
        self.assertTrue(payload["lineItems"][0]["description"].endswith("Leistungszeitraum: 12.05.2027 – 14.05.2027"))

    def test_no_dates_no_position_text(self):
        payload = build_invoice(parse_order(SHOP_PAYPAL), InvoiceSettings())
        self.assertNotIn("Leistungs", payload["lineItems"][0].get("description", ""))

    def test_empty_tax_note_adds_nothing(self):
        payload = build_invoice(parse_order(SHOP_PAYPAL), InvoiceSettings(tax_notes={"shop": "  "}))
        self.assertEqual(payload["remark"], "Bestellung 10001")


if __name__ == "__main__":
    unittest.main()
