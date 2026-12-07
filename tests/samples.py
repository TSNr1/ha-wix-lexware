"""Beispielbestellungen im neutralen Format."""
import copy

SHOP_PAYPAL = {
    "source": "shop",
    "order_id": "10001",
    "created": "2026-12-07T08:15:00+01:00",
    "payment": {"method": "paypal"},
    "customer": {"name": "Erika Muster", "email": "erika@example.org", "street": "Hauptstr. 1",
                 "zip": "31860", "city": "Emmerthal", "country": "de"},
    "items": [{"name": "Kursskript", "quantity": 2, "unit_gross": "11.90", "tax_rate": 19}],
}

BOOKING_PREPAYMENT = {
    "source": "booking",
    "order_id": "b-77",
    "created": "2026-12-07T21:30:00",
    "payment": {"method": "prepayment"},
    "customer": {"name": "Max Mustermann", "company": "Praxis Mustermann GmbH", "email": "praxis@example.org"},
    "items": [{"name": "Weiterbildung Modul 1", "description": "12.–14. Mai", "unit_gross": 450, "tax_rate": 0}],
    "note": "Rechnung bitte an die Praxis.",
}


def make(sample):
    return copy.deepcopy(sample)
