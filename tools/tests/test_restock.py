"""Suggested restock quantity (Task 6.3, 04 §8.3): services/restock.py."""

from __future__ import annotations

import pytest

from services.restock import suggested_quantity


@pytest.mark.parametrize(
    ("adds", "window", "vendor_min", "expected"),
    [
        (3, 7, 1, 6.0),  # 3 x 14 / 7
        (4, 7, 1, 8.0),
        (1, 7, 1, 2.0),
        (5, 3, 1, 24.0),  # 23.33 rounded up
        (3, 7, 10, 10.0),  # the vendor's minimum wins
        (0, 7, 0, 1.0),  # demand from views and clicks only: at least 1
        (0, 7, 4, 4.0),
        (2.5, 7, 0, 5.0),
    ],
)
def test_suggested_quantity(adds, window, vendor_min, expected):
    assert suggested_quantity(adds, window, vendor_min) == expected


def test_the_horizon_scales_the_demand():
    assert suggested_quantity(7, 7, 1, horizon_days=28) == 28.0


@pytest.mark.parametrize(
    ("adds", "window", "vendor_min", "horizon"), [(1, 0, 1, 14), (1, 7, 1, 0), (-1, 7, 1, 14), (1, 7, -1, 14)]
)
def test_unusable_input_is_refused(adds, window, vendor_min, horizon):
    with pytest.raises(ValueError):
        suggested_quantity(adds, window, vendor_min, horizon_days=horizon)
