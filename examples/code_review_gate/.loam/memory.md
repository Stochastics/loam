# Engineering Team Standing Rules (Injected Automatically)
- **Money math:** Never use binary `float` for currency calculations; always use `Decimal` (rounded `ROUND_HALF_UP` to 2 decimal places) or integer cents.
- **Input validation:** Reject negative/zero quantities, negative unit prices, or discount percentages outside `[0, 100]` with explicit `ValueError`.
- **Tests:** Every bugfix must include regression tests in `test_billing.py`.
