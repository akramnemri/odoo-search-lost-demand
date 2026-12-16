"""Suggested restock quantity of a proposal (Task 6.3, FR9; docs/ai/04_DATA_SEARCH_EVALUATION.md §8.3).

A rule of thumb, not a forecast: the add-to-cart attempts of the window, scaled to the horizon, and at least
the vendor's minimum quantity (and at least 1). Pure Python, no `odoo` import.
"""

from __future__ import annotations

import math

HORIZON_DAYS = 14  # 04 §8.3 default

EXPLANATION = (
    "Rule of thumb, not a forecast: add-to-cart attempts in the detection window x 14 days / window days, "
    "rounded up, and at least the vendor's minimum quantity."
)


def suggested_quantity(
    add_to_cart: float, window_days: int, vendor_min_qty: float, horizon_days: int = HORIZON_DAYS
) -> float:
    """max(vendor minimum, ceil(add_to_cart x horizon / window), 1)."""
    if window_days < 1 or horizon_days < 1:
        raise ValueError("window_days and horizon_days must be at least 1")
    if add_to_cart < 0 or vendor_min_qty < 0:
        raise ValueError("add_to_cart and vendor_min_qty cannot be negative")
    scaled = math.ceil(add_to_cart * horizon_days / window_days)
    return float(max(vendor_min_qty, scaled, 1))
