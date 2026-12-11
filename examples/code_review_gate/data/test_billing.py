"""Regression tests for billing.py (initially failing until the Loam crew fixes the bugs)."""
from decimal import Decimal
import unittest

from billing import calculate_invoice_total


class TestBilling(unittest.TestCase):
    def test_exact_decimal_math(self) -> None:
        items = [
            {"unit_price": "0.10", "qty": 1},
            {"unit_price": "0.20", "qty": 1},
        ]
        self.assertEqual(Decimal(str(calculate_invoice_total(items))), Decimal("0.30"))

    def test_rejects_negative_quantity(self) -> None:
        with self.assertRaises(ValueError):
            calculate_invoice_total([{"unit_price": "10.00", "qty": -2}])

    def test_rejects_invalid_discount(self) -> None:
        with self.assertRaises(ValueError):
            calculate_invoice_total([{"unit_price": "10.00", "qty": 1}], discount_pct=150)


if __name__ == "__main__":
    unittest.main()
