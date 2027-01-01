"""Regression tests for the NaN-price bug (2027-01-02 incident).

A holiday bar from Yahoo yielded NaN closes; Postgres numeric accepts NaN
silently, poisoning every "latest price" read (dashboard showed Rs NaN).
"""
from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mini_aladdin.sync_prices import clean_prices  # noqa: E402


def test_clean_prices_drops_nan_and_nonpositive():
    prices = {
        "RELIANCE": Decimal("1231.0"),
        "TCS": Decimal("NaN"),          # holiday bar
        "INFY": Decimal("-5"),          # nonsense
        "HDFCBANK": Decimal("847.9"),
        "X": Decimal("Infinity"),
    }
    kept, bad = clean_prices(prices)
    assert kept == {"RELIANCE": Decimal("1231.0"), "HDFCBANK": Decimal("847.9")}
    assert bad == ["INFY", "TCS", "X"]


def test_clean_prices_keeps_all_good():
    prices = {"A": Decimal("1"), "B": Decimal("2.5")}
    kept, bad = clean_prices(prices)
    assert kept == prices
    assert bad == []