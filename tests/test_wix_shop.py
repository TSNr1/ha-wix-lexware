import sys
import unittest
from pathlib import Path
import corepath  # noqa: F401

sys.path.insert(0, str(Path(__file__).parent))
from core.articles import make_shop_number  # noqa: E402
from core.models import parse_order  # noqa: E402
from core.wix_shop import convert, payment_method  # noqa: E402


def money(value):
    return {"amount": str(value)}


def line(name="THEORG DokuAssistent Basis Paket", price="549.00", quantity=1, options=None, tax="0"):
    return {
        "productName": {"original": name, "translated": name},
        "catalogReference": {"appId": "215238eb-22a5-4c36-9e7b-e7c08025e04e",
                             "options": {"options": options if options is not None else {"Mitarbeiterzahl": "1-5"}}},
        "quantity": quantity, "price": money(price), "priceBeforeDiscounts": money(price),
        "physicalProperties": {"sku": ""},
        "taxInfo": {"taxAmount": money(tax), "taxRate": "0"},
    }


def raw(**changes):
    order = {
        "id": "o-1", "number": "10182", "purchasedDate": "2026-05-27T07:32:45.421Z", "status": "APPROVED",
        "paymentStatus": "PAID",
        "lineItems": [line(), line("THEORG Klemmbrett - Set", "299.99")],
        "buyerInfo": {"email": "erika@example.org"},
        "billingInfo": {"address": {"country": "DE", "city": "Springe", "postalCode": "31832",
                                    "streetAddress": {"number": "1", "name": "Musterstraße"}},
                        "contactDetails": {"firstName": "Erika", "lastName": "Muster"}},
        "shippingInfo": {"title": "Kostenloser Versand", "cost": {"price": money("0.00")}},
        "priceSummary": {"total": money("848.99"), "discount": money("0.00")},
        "appliedDiscounts": [],
    }
    order.update(changes)
    return order


PAYPAL = [{"regularPaymentDetails": {"paymentMethod": "PayPal", "status": "APPROVED"}}]


class ConvertShop(unittest.TestCase):
    def test_wix_id_is_kept_for_reporting_payments(self):
        payload, _ = convert(raw(), PAYPAL)
        self.assertEqual(payload["wix"], {"order_id": "o-1"})

    def test_paid_order_with_two_products(self):
        payload, why = convert(raw(), PAYPAL)
        self.assertEqual(why, "")
        order = parse_order(payload)
        self.assertEqual((payload["source"], payload["order_id"], payload["payment"]),
                         ("shop", "10182", {"method": "paypal", "status": "paid"}))
        self.assertEqual((order.customer.name, order.customer.street, order.customer.zip, order.customer.city),
                         ("Erika Muster", "Musterstraße 1", "31832", "Springe"))
        self.assertEqual([i.name for i in order.items], ["THEORG DokuAssistent Basis Paket", "THEORG Klemmbrett - Set"])
        self.assertEqual(order.items[0].description, "Mitarbeiterzahl: 1-5")
        self.assertEqual(order.items[0].article_number, "TODAB0150")
        self.assertEqual(order.items[0].article_title, "TODAB0150 - THEORG DokuAssistent Basis Paket – Mitarbeiterzahl: 1-5")
        self.assertNotIn("review", payload)

    def test_open_order_without_payment_is_prepayment(self):
        payload, _ = convert(raw(paymentStatus="NOT_PAID"), [])
        self.assertEqual(payload["payment"], {"method": "prepayment", "status": "unpaid"})
        self.assertNotIn("review", payload)

    def test_offline_payment_is_prepayment(self):
        payload, _ = convert(raw(), [{"regularPaymentDetails": {"paymentMethod": "Offline", "offlinePayment": True}}])
        self.assertEqual(payload["payment"], {"method": "prepayment", "status": "paid"})

    def test_card_is_stripe_and_unknown_method_needs_review(self):
        self.assertEqual(payment_method([{"regularPaymentDetails": {"paymentMethod": "CreditCard"}}], "PAID")[0], "stripe")
        payload, _ = convert(raw(), [{"regularPaymentDetails": {"paymentMethod": "Sofortbanking"}}])
        self.assertIn("Zahlart unbekannt (Sofortbanking)", payload["review"])

    def test_skipped_orders(self):
        self.assertIn("erstattet", convert(raw(paymentStatus="FULLY_REFUNDED"), PAYPAL)[1])
        self.assertIn("CANCELED", convert(raw(status="CANCELED"), PAYPAL)[1])

    def test_partial_refund_needs_review(self):
        payload, _ = convert(raw(paymentStatus="PARTIALLY_REFUNDED"), PAYPAL)
        self.assertIn("teilweise erstattet", payload["review"])

    def test_coupon_becomes_a_discount_line(self):
        order = raw(lineItems=[line("THEORG DokuAssistent All in One Paket", "599.00", options={})],
                    priceSummary={"total": money("539.10"), "discount": money("59.90")},
                    appliedDiscounts=[{"coupon": {"code": "CARE"}}])
        payload, _ = convert(order, PAYPAL)
        self.assertEqual(payload["items"][-1], {"name": "Rabatt (Gutscheincode CARE)", "quantity": 1,
                                                "unit_gross": -59.9, "tax_rate": 0, "discount": True})
        self.assertNotIn("review", payload)
        self.assertEqual(parse_order(payload).items[-1].discount, True)

    def test_shipping_costs_become_a_line_and_free_shipping_does_not(self):
        order = raw(shippingInfo={"title": "Standardversand", "cost": {"price": money("4.90")}},
                    priceSummary={"total": money("853.89"), "discount": money("0.00")})
        payload, _ = convert(order, PAYPAL)
        self.assertEqual(payload["items"][-1]["name"], "Standardversand")
        self.assertEqual(len(convert(raw(), PAYPAL)[0]["items"]), 2)

    def test_installation_is_an_addon_and_not_part_of_the_number(self):
        order = raw(lineItems=[line("THEORG DokuAssistent Basis Paket", "549.00",
                                    options={"Mitarbeiterzahl": "1-5", "Installationsservice": "Ja"})],
                    priceSummary={"total": money("549.00"), "discount": money("0.00")})
        item = parse_order(convert(order, PAYPAL)[0]).items[0]
        self.assertEqual((item.article_number, item.addon_number, item.description), ("TODAB0150", "INSTALL", "Mitarbeiterzahl: 1-5"))
        plain = raw(lineItems=[line("THEORG DokuAssistent Basis Paket", "499.00",
                                    options={"Mitarbeiterzahl": "1-5", "Installationsservice": "Nein"})],
                    priceSummary={"total": money("499.00"), "discount": money("0.00")})
        self.assertEqual(parse_order(convert(plain, PAYPAL)[0]).items[0].addon_number, "")

    def test_total_mismatch_and_tax_need_review(self):
        payload, _ = convert(raw(priceSummary={"total": money("800.00"), "discount": money("0.00")}), PAYPAL)
        self.assertIn("weicht vom Bestellbetrag", payload["review"])
        taxed = raw(lineItems=[line(tax="104.31"), line("THEORG Klemmbrett - Set", "299.99")])
        self.assertIn("Wix weist Steuer aus", convert(taxed, PAYPAL)[0]["review"])

    def test_company_and_incomplete_address(self):
        order = raw()
        order["billingInfo"] = {"address": {"country": "DE"}, "contactDetails": {"firstName": "A", "lastName": "B", "company": "Praxis X"}}
        payload, _ = convert(order, PAYPAL)
        self.assertEqual(payload["customer"]["company"], "Praxis X")
        self.assertIn("Rechnungsadresse unvollständig", payload["review"])


class ShopNumbers(unittest.TestCase):
    CASES = [
        ("THEORG DokuAssistent All in One Paket", [("Mitarbeiterzahl", "1-5"), ("Installationsservice", "Ja")], "TODAAIO0150"),
        ("THEORG DokuAssistent All in One Paket", [("Mitarbeiterzahl", "1-5"), ("Installationsservice", "Nein")], "TODAAIO0150"),
        ("THEORG DokuAssistent All in One Paket", [("Mitarbeiterzahl", "20+"), ("Installationsservice", "Nein")], "TODAAIO2000"),
        ("THEORG DokuAssistent Basis Paket", [("Mitarbeiterzahl", "6-10")], "TODAB0610"),
        ("THEORG Klemmbrett - Set", [("Mitarbeiterzahl", "10-20")], "TOKLSet1020"),
        ("TheORG Erstkontaktbogen - Screening", [("Mitarbeiterzahl", "1-5")], "TODAEKF0150"),
        # Ohne bekanntes Kürzel oder ohne Größe entsteht eine Kurzform aus dem Namen
        ("Neues Produkt Blau", [("Mitarbeiterzahl", "1-5")], "PROD-BLAU-1-5"),
        ("TheORG Fallanamnesebogen HWS-Nacken", [], "FALL-HWS-NACK"),
    ]

    def test_numbers(self):
        for product, options, expected in self.CASES:
            with self.subTest(product=product, options=options):
                self.assertEqual(make_shop_number(product, options), expected)

    def test_never_longer_than_eighteen(self):
        number = make_shop_number("Marke Ein sehr langer Produktname mit vielen Woertern",
                                  [("Größe", "Extra groß"), ("Farbe", "Dunkelblau")])
        self.assertLessEqual(len(number), 18)


if __name__ == "__main__":
    unittest.main()


class SkuVsSchemaTests(unittest.TestCase):
    def test_bekanntes_produkt_nutzt_schema_statt_sku_mit_endung(self):
        from core.articles import has_product_code
        self.assertTrue(has_product_code("TheORG Fallanamnesebogen Obere Extremität"))
        self.assertEqual(make_shop_number("TheORG Fallanamnesebogen Obere Extremität",
                                          [("Mitarbeiterzahl", "1-5")]), "OExTO0150")
