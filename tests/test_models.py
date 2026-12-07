import unittest
from decimal import Decimal

import corepath  # noqa: F401
from core.models import OrderError, parse_order
from samples import BOOKING_PREPAYMENT, SHOP_PAYPAL, make


class ParseOrder(unittest.TestCase):
    def test_paypal_order_is_paid_and_country_is_upper_case(self):
        order = parse_order(SHOP_PAYPAL)
        self.assertTrue(order.paid)
        self.assertEqual(order.customer.country, "DE")
        self.assertEqual(order.key, "shop:10001")
        self.assertEqual(order.items[0].unit_gross, Decimal("11.90"))

    def test_prepayment_is_unpaid_by_default_and_company_becomes_name(self):
        order = parse_order(BOOKING_PREPAYMENT)
        self.assertFalse(order.paid)
        self.assertEqual(order.customer.company, "Praxis Mustermann GmbH")
        self.assertEqual(order.customer.name, "Max Mustermann")

    def test_explicit_status_wins(self):
        data = make(BOOKING_PREPAYMENT)
        data["payment"]["status"] = "paid"
        self.assertTrue(parse_order(data).paid)

    def test_rejects_broken_orders(self):
        def broken(change):
            data = make(SHOP_PAYPAL)
            change(data)
            with self.assertRaises(OrderError):
                parse_order(data)

        broken(lambda d: d.update(source="blog"))
        broken(lambda d: d.pop("order_id"))
        broken(lambda d: d.update(created="gestern"))
        broken(lambda d: d["payment"].update(method="bar"))
        broken(lambda d: d["customer"].update(email="keine-adresse"))
        broken(lambda d: d["customer"].update(country="DEU"))
        broken(lambda d: d.update(items=[]))
        broken(lambda d: d["items"][0].update(quantity=0))
        broken(lambda d: d["items"][0].update(unit_gross=-1))
        broken(lambda d: d["items"][0].update(tax_rate=190))
        broken(lambda d: d["items"][0].update(unit_gross="viel"))
        broken(lambda d: d["items"][0].update(unit_gross=True))
        broken(lambda d: d["items"][0].update(unit_gross="NaN"))

    def test_rejects_non_objects(self):
        for payload in (None, [], "text", 5):
            with self.assertRaises(OrderError):
                parse_order(payload)

    def test_service_dates_are_normalised_to_days(self):
        order = parse_order(dict(BOOKING_PREPAYMENT, service_from="2027-05-12T09:00:00+02:00", service_to="2027-05-14"))
        self.assertEqual((order.service_from, order.service_to), ("2027-05-12", "2027-05-14"))
        plain = parse_order(BOOKING_PREPAYMENT)
        self.assertEqual((plain.service_from, plain.service_to), ("", ""))

    def test_rejects_bad_service_dates(self):
        for extra in ({"service_from": "bald"}, {"service_from": 5}, {"service_to": "2027-05-14"},
                      {"service_from": "2027-05-14", "service_to": "2027-05-12"}):
            with self.assertRaises(OrderError, msg=str(extra)):
                parse_order(dict(BOOKING_PREPAYMENT, **extra))

    def test_item_service_dates_are_validated(self):
        item = dict(BOOKING_PREPAYMENT["items"][0])
        order = parse_order(dict(BOOKING_PREPAYMENT, items=[dict(item, service_from="2027-05-12", service_to="2027-05-14")]))
        self.assertEqual(order.item_period(order.items[0]), ("2027-05-12", "2027-05-14"))
        self.assertEqual(order.service_period, ("2027-05-12", "2027-05-14"))
        for extra in ({"service_to": "2027-05-14"}, {"service_from": "2027-05-14", "service_to": "2027-05-12"}):
            with self.assertRaises(OrderError, msg=str(extra)):
                parse_order(dict(BOOKING_PREPAYMENT, items=[dict(item, **extra)]))


if __name__ == "__main__":
    unittest.main()
