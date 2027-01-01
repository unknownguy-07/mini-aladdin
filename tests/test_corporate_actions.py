"""Corporate actions (SPLIT / BONUS) — cross-module consistency tests.

Semantics under test (must hold in analytics.py, xirr.py, csv_import.py,
projections.py and the risk API holdings derivation alike):
  * quantity on SPLIT/BONUS is the ratio applied to EXISTING units
    (2 = 1:2 split or 1:1 bonus, 1.5 = 1:2 bonus).
  * Units multiply; total cost is unchanged -> average cost per unit falls.
  * Same-day corporate actions apply BEFORE trades (ex-date basis).
  * SPLIT/BONUS are zero cash flows for XIRR.
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "risk_api" / "api"))

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_ANON_KEY", "test-anon-key")

from mini_aladdin.analytics import build_holdings, summarize          # noqa: E402
from mini_aladdin.csv_import import import_csv                        # noqa: E402
from mini_aladdin.ledger import Ledger                                # noqa: E402
from mini_aladdin.projections import build_positions                  # noqa: E402
from mini_aladdin.xirr import flows_from_transactions, xirr           # noqa: E402

import index as risk_index                                            # noqa: E402


def _tx(d, t, ticker, qty, price="0", fees="0", amount=None):
    return {
        "trade_date": d, "ticker": ticker, "txn_type": t,
        "quantity": Decimal(str(qty)), "price": Decimal(str(price)),
        "fees": Decimal(str(fees)), "amount": amount,
    }


# ---------------------------------------------------------------------------
# analytics.build_holdings
# ---------------------------------------------------------------------------
def test_split_multiplies_units_and_lowers_avg_cost():
    txns = [
        _tx(date(2026, 1, 1), "BUY", "RELIANCE", 10, "2500"),
        _tx(date(2026, 3, 1), "SPLIT", "RELIANCE", 2),
    ]
    h = build_holdings(txns)["RELIANCE"]
    assert h["qty"] == Decimal("20")
    assert h["cost"] == Decimal("25000")          # total cost unchanged
    assert h["cost"] / h["qty"] == Decimal("1250")  # avg cost halved


def test_bonus_1_to_1():
    txns = [
        _tx(date(2026, 1, 1), "BUY", "TCS", 5, "3500"),
        _tx(date(2026, 2, 1), "BONUS", "TCS", 2),  # ratio 2 = 1:1 bonus
    ]
    h = build_holdings(txns)["TCS"]
    assert h["qty"] == Decimal("10")
    assert h["cost"] == Decimal("17500")


def test_fractional_bonus_ratio():
    txns = [
        _tx(date(2026, 1, 1), "BUY", "INFY", 10, "1500"),
        _tx(date(2026, 2, 1), "BONUS", "INFY", "1.5"),  # 1:2 bonus
    ]
    h = build_holdings(txns)["INFY"]
    assert h["qty"] == Decimal("15")
    assert h["cost"] == Decimal("15000")


def test_split_before_sell_uses_post_split_avg_cost():
    txns = [
        _tx(date(2026, 1, 1), "BUY", "X", 10, "1000"),
        _tx(date(2026, 2, 1), "SPLIT", "X", 2),
        _tx(date(2026, 3, 1), "SELL", "X", 10, "600"),
    ]
    h = build_holdings(txns)["X"]
    # post-split avg cost = 500; sold 10 @ 600 -> realized = 6000 - 5000 = 1000
    assert h["qty"] == Decimal("10")
    assert h["cost"] == Decimal("5000")
    assert h["realized"] == Decimal("1000")


def test_same_day_corporate_action_applies_before_trade():
    # BUY is listed FIRST in the input, but the same-day SPLIT must fold before it.
    txns = [
        _tx(date(2026, 1, 1), "BUY", "X", 10, "100"),
        _tx(date(2026, 2, 1), "BUY", "X", 5, "100"),
        _tx(date(2026, 2, 1), "SPLIT", "X", 2),
    ]
    h = build_holdings(txns)["X"]
    assert h["qty"] == Decimal("25")     # split hits only the pre-existing 10 units
    assert h["cost"] == Decimal("1500")


def test_corporate_action_with_no_prior_holding_is_noop():
    txns = [
        _tx(date(2026, 1, 1), "SPLIT", "X", 2),  # nothing held yet
        _tx(date(2026, 1, 2), "BUY", "X", 5, "100"),
    ]
    h = build_holdings(txns)["X"]
    assert h["qty"] == Decimal("5")
    assert h["cost"] == Decimal("500")


# ---------------------------------------------------------------------------
# summarize end-to-end
# ---------------------------------------------------------------------------
def test_summarize_with_split():
    txns = [
        _tx(date(2026, 1, 1), "BUY", "X", 10, "100"),
        _tx(date(2026, 2, 1), "BONUS", "X", 2),
    ]
    s = summarize(txns, {"X": Decimal("80")}, {}, as_of=date(2026, 6, 1))
    p = s["positions"][0]
    assert p["qty"] == 20.0
    assert p["avg_cost"] == 50.0
    assert p["cost"] == 1000.0
    assert s["total_value"] == 1600.0
    assert s["total_cost"] == 1000.0


# ---------------------------------------------------------------------------
# xirr flows
# ---------------------------------------------------------------------------
def test_corporate_actions_are_zero_cash_flows():
    txns = [
        _tx(date(2026, 1, 1), "BUY", "X", 10, "100"),
        _tx(date(2026, 2, 1), "SPLIT", "X", 2),
        _tx(date(2026, 2, 1), "BONUS", "X", 2),
    ]
    flows = flows_from_transactions(txns, 3000.0, date(2026, 6, 1))
    by_date: dict[date, float] = {}
    for d, cf in flows:
        by_date[d] = by_date.get(d, 0.0) + cf
    assert by_date[date(2026, 1, 1)] == -1000.0
    assert by_date[date(2026, 2, 1)] == 0.0
    assert by_date[date(2026, 6, 1)] == 3000.0


def test_xirr_ignores_zero_flows():
    base = [(date(2026, 1, 1), -1000.0), (date(2027, 1, 1), 1100.0)]
    with_ca = base + [(date(2026, 6, 1), 0.0)]
    r1, r2 = xirr(base), xirr(with_ca)
    assert r1 is not None and r2 is not None
    assert abs(r1 - r2) < 1e-9


# ---------------------------------------------------------------------------
# csv_import
# ---------------------------------------------------------------------------
def test_csv_split_bonus_valid_and_price_zeroed():
    csv_text = (
        "date,ticker,type,quantity,price,fees\n"
        "2026-01-01,X,BUY,10,100,0\n"
        "2026-02-01,X,SPLIT,2,999,5\n"
        "2026-02-01,X,BONUS,1.5,0,0\n"
    )
    res = import_csv(csv_text, known_tickers={"X"})
    assert len(res["valid"]) == 3
    split = next(r for r in res["valid"] if r["txn_type"] == "SPLIT")
    assert split["price"] == Decimal("0")     # price forced to zero
    assert split["quantity"] == Decimal("2")


def test_csv_split_requires_positive_ratio():
    csv_text = "date,ticker,type,quantity,price\n2026-02-01,X,SPLIT,0,0\n"
    res = import_csv(csv_text, known_tickers={"X"})
    assert len(res["valid"]) == 0
    assert len(res["quarantined"]) == 1
    assert "ratio" in res["quarantined"][0]["reason"]


# ---------------------------------------------------------------------------
# ledger projections
# ---------------------------------------------------------------------------
def test_projection_corporate_action_scales_lots():
    led = Ledger(os.path.join(tempfile.mkdtemp(), "t.db"))
    led.append("e1", "TRADE_BOOKED", "p1",
               {"ticker": "X", "side": "BUY", "qty": "10", "price": "100"},
               "2026-01-01", "2026-01-01")
    led.append("e2", "CORPORATE_ACTION", "p1",
               {"ticker": "X", "ratio": "2"}, "2026-02-01", "2026-02-01")
    pos = build_positions(led, "p1")
    assert len(pos) == 1
    assert pos[0].qty == Decimal("20")
    assert pos[0].cost_basis == Decimal("1000")   # cost unchanged


# ---------------------------------------------------------------------------
# risk API holdings derivation
# ---------------------------------------------------------------------------
def test_risk_api_holdings_with_split():
    txns = [
        {"ticker": "RELIANCE", "txn_type": "BUY", "quantity": "10", "trade_date": "2026-01-01"},
        {"ticker": "RELIANCE", "txn_type": "SPLIT", "quantity": "2", "trade_date": "2026-03-01"},
    ]
    assert risk_index._holdings_from_txns(txns) == {"RELIANCE": 20.0}


def test_risk_api_holdings_same_day_ca_first():
    txns = [
        {"ticker": "X", "txn_type": "BUY", "quantity": "10", "trade_date": "2026-01-01"},
        {"ticker": "X", "txn_type": "BUY", "quantity": "5", "trade_date": "2026-02-01"},
        {"ticker": "X", "txn_type": "SPLIT", "quantity": "2", "trade_date": "2026-02-01"},
    ]
    assert risk_index._holdings_from_txns(txns) == {"X": 25.0}


def test_risk_api_holdings_sell_after_split():
    txns = [
        {"ticker": "X", "txn_type": "BUY", "quantity": "10", "trade_date": "2026-01-01"},
        {"ticker": "X", "txn_type": "BONUS", "quantity": "2", "trade_date": "2026-02-01"},
        {"ticker": "X", "txn_type": "SELL", "quantity": "15", "trade_date": "2026-03-01"},
    ]
    assert risk_index._holdings_from_txns(txns) == {"X": 5.0}