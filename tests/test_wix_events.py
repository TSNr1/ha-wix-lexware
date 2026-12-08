import sys
import unittest
from pathlib import Path
import corepath  # noqa: F401

sys.path.insert(0, str(Path(__file__).parent))
from core.address import ADDRESS, AMBIGUOUS, NONE, NOTE, parse_billing_text  # noqa: E402
from core.models import parse_order  # noqa: E402
from core.wix_events import convert, event_period  # noqa: E402

EVENT = {"event": {"title": "KGG Zertifikat Beispielstadt 01/2027",
                   "dateAndTimeSettings": {"startDate": "2027-01-14T08:00:00Z", "endDate": "2027-01-17T16:00:00Z",
                                           "timeZoneId": "Europe/Berlin"}}}


def raw_order(**changes):
    form = [
        {"inputName": "custom-1", "value": "Physiotherapeut", "values": []},
        {"inputName": "custom-2", "value": "", "values": ["Kostenpflichtig buchen!"]},
        {"inputName": "address", "value": "", "values": ["Musterweg 1", "Teststadt ", "Bayern", "Deutschland", "80331"]},
    ]
    order = {
        "orderNumber": "AAAA-BBBB-CCC", "eventId": "ev1", "created": "2026-12-01T11:34:09.405Z",
        "firstName": "Erika ", "lastName": "Muster", "email": "erika@example.org", "status": "PAID", "method": "payPal",
        "totalPrice": {"amount": "460.00"},
        "tickets": [{"guestDetails": {"form": {"inputValues": form}}}],
        "invoice": {"items": [{"name": "Early Bird KGG", "quantity": 1, "price": {"amount": "460.00"}, "total": {"amount": "460.00"}}],
                    "grandTotal": {"amount": "460.00"}},
    }
    order.update(changes)
    return order


def with_billing(text):
    order = raw_order()
    order["tickets"][0]["guestDetails"]["form"]["inputValues"].append({"inputName": "custom-3", "value": text, "values": []})
    return order


class ArticleNumberTests(unittest.TestCase):
    CASES = [
        ("KGG Zertifikat Bensheim 01/2027", "Regulär KGG", "KGG-BENS-0127-R"),
        ("KGG Zertifikat Bensheim 01/2027", "Early Bird KGG", "KGG-BENS-0127-EB"),
        ("KGG Zertifikat Mönchengladbach 5/2027", "Early Bird KGG", "KGG-MOEN-0527-EB"),
        ("KGG Zertifikat Lohmar 09/2027", "Regulär KGG Lohmar", "KGG-LOHM-0927-R"),
        ("Webinar: Screening in Therapie und Training 02/2027", "Screening Webinar", "W-SCRE-0227-SW"),
        ("Webinar: Ortho/Chiru mal anders 4/2027", "Regulär Ortho/Chiru Webinar", "W-ORTH-CHIR-0427-R"),
        ("Zusatzkurs Fachkonzept T-Rena Rheda-Wiedenbrück 04/2027", "Reguläres Ticket", "TREN-RHED-0427-RT"),
    ]

    def test_numbers(self):
        from core.articles import make_number
        for title, ticket, expected in self.CASES:
            self.assertEqual(make_number(title, ticket), expected, (title, ticket))

    def test_never_longer_than_lexware_allows(self):
        from core.articles import MAX_LENGTH, make_number
        self.assertEqual(MAX_LENGTH, 18)
        number = make_number("Außergewöhnlicher Superlangtitel Mönchengladbach Düsseldorf 11/2027", "Sehr Langes Ticket")
        self.assertLessEqual(len(number), MAX_LENGTH)

    def test_different_tickets_give_different_numbers(self):
        from core.articles import make_number
        self.assertNotEqual(make_number("KGG Bonn 01/2027", "Early Bird"), make_number("KGG Bonn 01/2027", "Regulär"))


def ticket(first, last, billing=None, street="Weg 1", zip_code="12345"):
    form = [{"inputName": "custom-168111efb00", "value": "Physiotherapeut", "values": []},
            {"inputName": "address", "value": "", "values": [street, "Ort", "Bayern", "Deutschland", zip_code]}]
    if billing:
        form.append({"inputName": "custom-1681120fed3", "value": billing, "values": []})
    return {"guestDetails": {"firstName": first, "lastName": last, "form": {"inputValues": form}}}


class BuyerNotGuestTests(unittest.TestCase):
    def order(self, billing):
        order = raw_order(firstName="Bernhard", lastName="Münstermann", email="info@praxis.example")
        order["tickets"] = [ticket("Jandrik", "Paulsen", billing, "Wiesengrund 13", "23843"),
                            ticket("Tim ", "Rummelhagen", billing, "Anne-Frank-Straße 9", "22946")]
        return order

    def test_email_from_the_billing_text_becomes_the_contact_email(self):
        payload, _ = convert(self.order(AddressTests.REAL), EVENT)
        self.assertEqual((payload["customer"]["company"], payload["customer"]["email"]),
                         ("Physio ZWEIPUNKTNULL Fleischmann & Mönnich GbR", "verwaltung@physio-zweipunktnull.de"))
        self.assertNotIn("review", payload)
        payload, _ = convert(self.order("Physiopraxis Münstermann\nPoststr. 20, 22946 Trittau"), EVENT)
        self.assertEqual(payload["customer"]["email"], "info@praxis.example")

    def test_billing_field_without_the_word_rechnung_is_found_by_its_id(self):
        payload, _ = convert(self.order("Physiopraxis Münstermann\nPoststr. 20, 22946 Trittau"), EVENT)
        customer = payload["customer"]
        self.assertEqual((customer["company"], customer["street"], customer["zip"], customer["city"]),
                         ("Physiopraxis Münstermann", "Poststr. 20", "22946", "Trittau"))
        self.assertEqual(payload["items"][0]["participants"], "Jandrik Paulsen, Tim Rummelhagen")
        self.assertNotIn("review", payload)

    def test_buyer_differs_from_guest_without_billing_address_needs_review(self):
        payload, _ = convert(self.order(None), EVENT)
        self.assertIn("weicht vom Teilnehmer", payload["review"])

    def test_buyer_who_is_the_guest_needs_no_review(self):
        order = raw_order(firstName="Erika", lastName="Muster")
        order["tickets"] = [ticket("Erika", "Muster")]
        self.assertNotIn("review", convert(order, EVENT)[0])


class DiscountTests(unittest.TestCase):
    def coupon_order(self):
        discount = {"amount": {"amount": "49.00"}, "afterDiscount": {"amount": "441.00"}, "code": "CARE"}
        order = raw_order(totalPrice={"amount": "441.00"})
        order["invoice"] = {"items": [{"name": "Early Bird KGG", "quantity": 1, "price": {"amount": "490.00"},
                                       "total": {"amount": "490.00"}, "discount": discount}],
                            "discount": discount, "grandTotal": {"amount": "441.00"}}
        return order

    def test_coupon_becomes_its_own_negative_line(self):
        payload, _ = convert(self.coupon_order(), EVENT)
        self.assertEqual([(i["name"], i["unit_gross"]) for i in payload["items"]],
                         [("KGG Zertifikat Beispielstadt 01/2027", 490.0), ("Rabatt (Gutscheincode CARE)", -49.0)])
        order = parse_order(payload)
        self.assertEqual(order.review, "")
        self.assertEqual(sum(i.unit_gross * i.quantity for i in order.items), 441)

    def test_total_mismatch_needs_review(self):
        order = self.coupon_order()
        order["invoice"]["grandTotal"] = {"amount": "400.00"}
        payload, _ = convert(order, EVENT)
        self.assertIn("weicht vom Bestellbetrag", payload["review"])


class AddressTests(unittest.TestCase):
    def test_empty_means_none(self):
        self.assertEqual(parse_billing_text("").kind, NONE)

    def test_one_line_with_commas(self):
        b = parse_billing_text("Rechnungsadresse: Physiotherapie Meyer, Warnowallee 26, 18107 Rostock")
        self.assertEqual((b.kind, b.name, b.street, b.zip, b.city),
                         (ADDRESS, "Physiotherapie Meyer", "Warnowallee 26", "18107", "Rostock"))

    def test_multi_line_with_contact_and_email(self):
        b = parse_billing_text("Rechnung bitte an:\n\nExample GmbH\nZ.Hd. Max Beispiel\nmax@example.org\nHauptstr. 25, 41751 Viersen")
        self.assertEqual((b.kind, b.name, b.street, b.zip, b.city), (ADDRESS, "Example GmbH", "Hauptstr. 25", "41751", "Viersen"))
        self.assertIn("Z.Hd. Max Beispiel", b.note)  # erkannt, aber nicht auf die Rechnung übernommen
        self.assertNotIn("@", b.note)

    def test_note_without_zip_is_only_a_note(self):
        b = parse_billing_text("Bitte die Rechnung an meine Praxis schicken")
        self.assertEqual(b.kind, NOTE)

    def test_two_different_zips_are_ambiguous(self):
        self.assertEqual(parse_billing_text("Rechnung an Firma A, Weg 1, 80331 München oder 10115 Berlin").kind, AMBIGUOUS)

    def test_missing_street_is_ambiguous(self):
        self.assertEqual(parse_billing_text("Rechnung an: Firma A, 80331 München").kind, AMBIGUOUS)

    def test_missing_recipient_is_ambiguous(self):
        self.assertEqual(parse_billing_text("Rechnungsadresse: Weg 1, 80331 München").kind, AMBIGUOUS)

    def test_text_after_city_is_ambiguous(self):
        self.assertEqual(parse_billing_text("Rechnung: Firma A, Weg 1, 80331 München, bitte per Post").kind, AMBIGUOUS)

    def test_heading_line_without_colon_is_not_a_recipient(self):
        expected = (ADDRESS, "Physiotherapie Bewegungsfreiraum", "Vorster Straße 498-502", "41169", "Mönchengladbach")
        for heading in ("Rechnungsadresse", "Rechnungsadresse:", "Rechnung bitte an", "Bitte Rechnung an folgende Adresse",
                        "abweichende Rechnungsadresse", "Rechnungsempfänger:"):
            b = parse_billing_text(f"{heading}\nPhysiotherapie Bewegungsfreiraum\nVorster Straße 498-502\n41169 Mönchengladbach")
            self.assertEqual((b.kind, b.name, b.street, b.zip, b.city), expected, heading)

    def test_intro_in_the_same_line_without_colon(self):
        b = parse_billing_text("Rechnung bitte an Firma A, Weg 1, 80331 München")
        self.assertEqual((b.kind, b.name, b.street), (ADDRESS, "Firma A", "Weg 1"))

    def test_a_company_that_starts_like_a_heading_is_still_a_recipient(self):
        b = parse_billing_text("Rechnungswesen Müller GmbH\nWeg 1\n80331 München")
        self.assertEqual((b.kind, b.name), (ADDRESS, "Rechnungswesen Müller GmbH"))

    REAL = ("abweichende Rechnungsadresse an:\nPhysio ZWEIPUNKTNULL Fleischmann & Mönnich GbR\nGeibelstr. 29\n50931 Köln\n\n"
            "Rechnung gerne an verwaltung@physio-zweipunktnull.de .\n\nLieben Dank für die weitere Bearbeitung!")

    def test_heading_and_closing_sentences_are_ignored_and_the_email_is_taken(self):
        b = parse_billing_text(self.REAL)
        self.assertEqual((b.kind, b.name, b.street, b.zip, b.city, b.email),
                         (ADDRESS, "Physio ZWEIPUNKTNULL Fleischmann & Mönnich GbR", "Geibelstr. 29", "50931", "Köln",
                          "verwaltung@physio-zweipunktnull.de"))

    def test_trailing_line_with_digits_or_a_single_word_is_still_ambiguous(self):
        self.assertEqual(parse_billing_text("Firma A\nWeg 1\n80331 München\nTel. 089 123456").kind, AMBIGUOUS)
        self.assertEqual(parse_billing_text("Firma A\nWeg 1\n80331 München\nÖsterreich").kind, AMBIGUOUS)
        self.assertEqual(parse_billing_text("Firma A\nWeg 1\n80331 München\nDeutschland").kind, ADDRESS)


class ConvertTests(unittest.TestCase):
    def test_paypal_order_becomes_a_clean_paid_order(self):
        payload, why = convert(raw_order(), EVENT)
        order = parse_order(payload)
        self.assertEqual((order.source, order.order_id, order.payment_method, order.paid), ("events", "AAAA-BBBB-CCC", "paypal", True))
        self.assertEqual((order.customer.name, order.customer.street, order.customer.zip, order.customer.city, order.customer.country),
                         ("Erika Muster", "Musterweg 1", "80331", "Teststadt", "DE"))
        self.assertEqual(order.service_period, ("2027-01-14", "2027-01-17"))
        self.assertEqual(order.review, "")
        self.assertEqual(order.items[0].name, "KGG Zertifikat Beispielstadt 01/2027")
        self.assertEqual(order.items[0].description, "Ticket: Early Bird KGG")
        self.assertEqual((float(order.items[0].unit_gross), int(order.items[0].tax_rate)), (460.0, 0))

    def test_wix_ids_are_kept_for_reporting_payments(self):
        payload, _ = convert(raw_order(), EVENT)
        self.assertEqual(payload["wix"], {"event_id": "ev1", "order_number": "AAAA-BBBB-CCC"})

    def test_offline_is_prepayment_and_unpaid(self):
        payload, _ = convert(raw_order(status="OFFLINE_PENDING", method="offline"), EVENT)
        order = parse_order(payload)
        self.assertEqual((order.payment_method, order.paid, order.review), ("prepayment", False, ""))

    def test_other_paid_method_counts_as_stripe(self):
        payload, _ = convert(raw_order(method="creditCard"), EVENT)
        self.assertEqual(parse_order(payload).payment_method, "stripe")

    def test_canceled_and_free_orders_are_skipped(self):
        self.assertIsNone(convert(raw_order(status="CANCELED", method=""), EVENT)[0])
        free = raw_order(status="FREE", totalPrice={"amount": "0.00"})
        self.assertIsNone(convert(free, EVENT)[0])

    def test_clear_billing_address_replaces_the_form_address_without_review(self):
        payload, _ = convert(with_billing("Rechnungsadresse: Physiotherapie Meyer, Warnowallee 26, 18107 Rostock"), EVENT)
        order = parse_order(payload)
        self.assertEqual((order.customer.company, order.customer.street, order.customer.zip, order.customer.city),
                         ("Physiotherapie Meyer", "Warnowallee 26", "18107", "Rostock"))
        self.assertEqual(order.items[0].participants, "Erika Muster")
        self.assertEqual(order.review, "")

    def test_items_carry_the_event_id_as_article(self):
        payload, _ = convert(raw_order(), EVENT)
        item = payload["items"][0]
        self.assertEqual(item["article_number"], "KGG-BEIS-0127-EB")
        self.assertEqual(item["article_title"], "KGG Zertifikat Beispielstadt 01/2027 – Early Bird KGG")
        self.assertNotIn("WIX", item["article_number"])

    def test_contact_line_zhd_is_not_put_on_the_invoice(self):
        text = "Rechnung bitte an:\nExample GmbH\nZ.Hd. Max Beispiel\nHauptstr. 25, 41751 Viersen"
        order = parse_order(convert(with_billing(text), EVENT)[0])
        self.assertEqual((order.customer.company, order.customer.street), ("Example GmbH", "Hauptstr. 25"))
        self.assertNotIn("Z.Hd", order.note)
        self.assertEqual(order.review, "")

    def test_note_only_keeps_form_address_and_needs_no_review(self):
        payload, _ = convert(with_billing("Bitte Rechnung per Mail"), EVENT)
        order = parse_order(payload)
        self.assertEqual((order.customer.street, order.review), ("Musterweg 1", ""))
        self.assertIn("Bitte Rechnung per Mail", order.note)

    def test_unclear_billing_address_requires_review(self):
        payload, _ = convert(with_billing("Rechnung an Firma A, 80331 München"), EVENT)
        self.assertIn("Rechnungsadresse unklar", parse_order(payload).review)

    def test_unknown_event_date_requires_review(self):
        payload, _ = convert(raw_order(), None)
        order = parse_order(payload)
        self.assertIn("Termin", order.review)
        self.assertEqual(order.service_period, ("", ""))

    def test_missing_form_address_requires_review(self):
        raw = raw_order()
        raw["tickets"][0]["guestDetails"]["form"]["inputValues"] = []
        self.assertIn("Adresse", parse_order(convert(raw, EVENT)[0]).review)

    def test_tax_from_wix_requires_review(self):
        raw = raw_order()
        raw["invoice"]["items"][0]["tax"] = {"amount": {"amount": "73.45"}, "rate": "19"}
        self.assertIn("Steuer", parse_order(convert(raw, EVENT)[0]).review)

    def test_event_period_uses_the_event_time_zone(self):
        event = {"title": "X", "dateAndTimeSettings": {"startDate": "2027-01-13T23:30:00Z", "timeZoneId": "Europe/Berlin"}}
        self.assertEqual(event_period(event), ("X", "2027-01-14", "2027-01-14"))


if __name__ == "__main__":
    unittest.main()
