"""Sample buggy billing calculator for the Loam code_review_gate example."""
from __future__ import annotations


def calculate_invoice_total(items: list[dict], discount_pct: float = 0.0) -> float:
    """Return total invoice amount after applying a percentage discount.

    BUGS intentionally left for the Loam crew to find & fix:
    1. Uses raw binary float math (e.g. 0.1 + 0.2 drift).
    2. Allows negative quantities or unit prices (credit-generation exploit!).
    3. Allows discount_pct > 100 or < 0 (negative totals / price inflation).
    """
    subtotal = 0.0
    for item in items:
        subtotal += item["unit_price"] * item["qty"]
    return subtotal * (1.0 - discount_pct / 100.0)
