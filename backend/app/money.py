"""Money helpers. Amounts are Decimal end to end; ERPNext's JSON floats are
converted through str() so 0.1 stays 0.1.

Rounding mirrors frappe's default "Banker's Rounding": half to even, both
for 2-decimal amounts and for the whole-rupee rounded_total. Confirmed on
the TEST site: every Sales Order with a ±0.50 rounding_adjustment (272 of
272) rounded to the even rupee.
"""

from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

TWO_PLACES = Decimal("0.01")
ZERO = Decimal("0")


def to_decimal(value: Any) -> Decimal:
    """None/""/missing -> 0. Floats go through str() to avoid binary noise."""
    if value is None or value == "":
        return ZERO
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def q2(value: Decimal) -> Decimal:
    """Round to 2 places, half to even (frappe flt())."""
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_EVEN)


def q0(value: Decimal) -> Decimal:
    """Round to the whole rupee, half to even (frappe rounded() with INR's
    smallest_currency_fraction_value = 0), kept at 2 places for display."""
    return value.quantize(Decimal("1"), rounding=ROUND_HALF_EVEN).quantize(TWO_PLACES)


def format_inr(value: Any) -> str:
    """Indian digit grouping with 2 decimals: ₹1,23,456.00 (and -₹1,234.50)."""
    amount = q2(to_decimal(value))
    sign = "-" if amount < 0 else ""
    whole, frac = f"{abs(amount):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups) + "," + tail
    return f"{sign}₹{whole}.{frac}"
