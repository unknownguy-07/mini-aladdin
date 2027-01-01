"""Tests for mini_aladdin.global_markets — all offline (no network).

Covers: upsert idempotency, lag alignment (India t vs US t-1), holiday
handling, correlation/beta on hand-calculated data, gap analysis, quality
flags, row conversion, and config invariants.
"""
import math
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mini_aladdin.global_markets import (  # noqa: E402
    align_lag, backfill, beta_vs_lagged, close_time_ist, gap_analysis,
    load_config, log_returns, quality_flags, rolling_corr, rows_from_history,
    upsert, fetch_all,
)


# ---------------------------------------------------------------- helpers
def d(s):  # "2024-01-02" -> date
    return date.fromisoformat(s)


# ---------------------------------------------------------------- config
def test_config_has_expected_tickers_and_placeholder():
    cfg = load_config()
    symbols = {t["symbol"] for t in cfg["tickers"]}
    for s in ("^NSEI", "^BSESN", "^NSEBANK", "^INDIAVIX", "^GSPC", "^IXIC",
              "^DJI", "^VIX", "^STI", "^N225", "^HSI", "USDINR=X", "BZ=F",
              "^TNX", "DX-Y.NYB"):
        assert s in symbols, s
    gift = next(t for t in cfg["tickers"] if t["symbol"] == "GIFT-NIFTY")
    assert gift["enabled"] is False          # placeholder: never invented
    assert gift.get("note")


def test_hsi_uses_hong_kong_timezone():
    cfg = load_config()
    hsi = next(t for t in cfg["tickers"] if t["symbol"] == "^HSI")
    assert close_time_ist(hsi, cfg, d("2024-01-02")) == "2024-01-02T13:30:00+05:30"


def test_close_time_ist_us_winter_and_india():
    cfg = load_config()
    gspc = next(t for t in cfg["tickers"] if t["symbol"] == "^GSPC")
    nsei = next(t for t in cfg["tickers"] if t["symbol"] == "^NSEI")
    # Jan (EST): 16:00 US close = 02:30 IST next day
    assert close_time_ist(gspc, cfg, d("2024-01-02")) == "2024-01-03T02:30:00+05:30"
    # India closes 15:30 IST same day
    assert close_time_ist(nsei, cfg, d("2024-01-02")) == "2024-01-02T15:30:00+05:30"


# ---------------------------------------------------------------- returns & holidays
def test_log_returns_no_ffill_across_gap():
    """A missing day must NOT be forward-filled: when a date in the series has
    no close, the prior resets to None, so the next session gets no return."""
    dates = [d("2024-01-02"), d("2024-01-03"), d("2024-01-04")]  # Jan 3 = holiday
    closes = {d("2024-01-02"): 100.0, d("2024-01-04"): 110.0}    # Jan 3 missing
    rets = log_returns(dates, closes)
    assert d("2024-01-04") not in rets            # no prior -> NULL, not fabricated
    assert d("2024-01-03") not in rets
    # With consecutive sessions the return is computed normally:
    dates2 = [d("2024-01-02"), d("2024-01-03"), d("2024-01-04")]
    closes2 = {dates2[0]: 100.0, dates2[1]: 105.0, dates2[2]: 105.0 * math.e}
    rets2 = log_returns(dates2, closes2)
    assert math.isclose(rets2[dates2[1]], math.log(1.05))
    assert math.isclose(rets2[dates2[2]], 1.0)


def test_align_lag_india_t_vs_us_t_minus_1():
    """India(t) must pair with the latest US session STRICTLY before t."""
    india = [d("2024-01-01"), d("2024-01-02"), d("2024-01-03")]
    us = [d("2024-01-01"), d("2024-01-02")]
    aligned = align_lag(india, us)
    assert aligned[d("2024-01-01")] is None        # no US session before it yet
    assert aligned[d("2024-01-02")] == d("2024-01-01")
    assert aligned[d("2024-01-03")] == d("2024-01-02")


def test_align_lag_us_holiday_no_forward_fill():
    """US closed on Feb 2 (holiday). India trading Feb 2 must map to the
    prior completed US session (Feb 1), not to a fabricated Feb 2 value."""
    india = [d("2024-02-02")]
    us = [d("2024-02-01"), d("2024-02-05")]        # no US session on Feb 2
    aligned = align_lag(india, us)
    assert aligned[d("2024-02-02")] == d("2024-02-01")


# ---------------------------------------------------------------- correlation
def test_rolling_corr_hand_calculated():
    xs = [0.01, 0.02, -0.01]
    ys = [0.02, 0.01, -0.02]
    out = rolling_corr(xs, ys, 3)
    # Hand calculation: cov=0.000533333, var_x=0.000466667, var_y=0.000866667
    expected = 0.0005333333 / math.sqrt(0.0004666667 * 0.0008666667)
    assert out[0] is None and out[1] is None       # not full window yet
    assert math.isclose(out[2], expected, rel_tol=1e-6)
    assert math.isclose(out[2], 0.838619, abs_tol=1e-5)


def test_rolling_corr_window_two():
    out = rolling_corr([1.0, 2.0, 3.0], [2.0, 4.0, 8.0], 2)
    # last two points: x=[2,3], y=[4,8]; corr of perfectly ordered pairs = 1
    assert math.isclose(out[2], 1.0, rel_tol=1e-9)


# ---------------------------------------------------------------- beta
def test_beta_vs_lagged_hand_calculated():
    india = {d("2024-01-03"): 0.005, d("2024-01-04"): 0.020}
    us = {d("2024-01-02"): 0.010, d("2024-01-03"): 0.030}
    # India(Jan3) pairs with US(Jan2); India(Jan4) pairs with US(Jan3).
    # xs=[0.01,0.03], ys=[0.005,0.02]: mx=0.02, my=0.0125
    # cov = (-0.01)(-0.0075) + (0.01)(0.0075) = 0.00015; var = 0.0002
    assert math.isclose(beta_vs_lagged(india, us), 0.75, rel_tol=1e-9)


def test_beta_insufficient_points_returns_none():
    assert beta_vs_lagged({d("2024-01-02"): 0.01}, {d("2024-01-01"): 0.02}) is None


# ---------------------------------------------------------------- gap analysis
def test_gap_analysis_alignment():
    nifty = {
        d("2024-01-02"): {"open": 21500.0, "close": 21400.0, "log_return": None},
        d("2024-01-03"): {"open": 21800.0, "close": 21900.0, "log_return": None},
    }
    sp = {
        d("2024-01-02"): {"open": 4700.0, "close": 4750.0, "log_return": math.log(4750 / 4700)},
        d("2024-01-03"): {"open": 4750.0, "close": 4800.0, "log_return": math.log(4800 / 4750)},
    }
    out = gap_analysis({"^NSEI": nifty, "^GSPC": sp})
    assert len(out) == 1                            # only day 2 has a prior close
    entry = out[0]
    assert entry["date"] == d("2024-01-03")
    assert math.isclose(entry["gap_pct"], (21800 - 21400) / 21400)
    # US overnight return must be the Jan 2 S&P session (strictly before Jan 3)
    assert entry["us_prev_return"] == math.log(4750 / 4700)


# ---------------------------------------------------------------- rows / upsert
def _hist_frame(rows):
    """rows: list of (date_str, open, high, low, close, adj, volume) -> DataFrame."""
    return pd.DataFrame(
        [r[1:] for r in rows],
        columns=["Open", "High", "Low", "Close", "AdjClose", "Volume"],
        index=pd.to_datetime([r[0] for r in rows]),
    )


def test_rows_from_history_skips_nan_and_zero_volume_becomes_null():
    cfg = {"tickers": [{"symbol": "^NSEI", "market": "IN", "close_local": "15:30"}],
           "markets": {"IN": {"tz": "Asia/Kolkata"}},
           "defaults": {"move_flag_pct": 15.0}}
    hist = _hist_frame([
        ("2024-01-02", 100, 101, 99, 100.5, 100.5, 5000),
        ("2024-01-03", float("nan"), float("nan"), float("nan"), float("nan"), float("nan"), 0),
        ("2024-01-04", 101, 102, 100, 101.5, 101.5, 0),     # volume 0 -> NULL
    ])
    rows = rows_from_history(cfg, {"^NSEI": hist})
    assert len(rows) == 2                              # NaN bar dropped
    assert rows[0]["volume"] == 5000
    assert rows[1]["volume"] is None                    # 0 volume -> NULL
    assert rows[1]["date"] == "2024-01-04"
    assert rows[0]["close_time_ist"] == "2024-01-02T15:30:00+05:30"


def test_upsert_idempotent_no_duplicates():
    """Simulate the PK (ticker, date) upsert with a stub client: re-upserting
    the same rows must not create duplicates."""
    db = {}                                            # (ticker, date) -> row

    def fake_client(method, url_, headers, json_body):
        assert url_.endswith("/rpc/upsert_global_prices")
        for r in json_body["p_rows"]:
            key = (r["ticker"], r["date"])
            db[key] = r                                # ON CONFLICT DO UPDATE
        return len(json_body["p_rows"])

    rows = [
        {"ticker": "^NSEI", "market": "IN", "date": "2024-01-02",
         "open": "1", "high": "2", "low": "0.5", "close": "1.5",
         "adj_close": "1.5", "volume": "10", "close_time_ist": "x",
         "source": "yfinance", "fetched_at": "2024-01-02T10:00:00+05:30"},
    ]
    n1 = upsert(rows, "https://db.test", "key", client=fake_client)
    n2 = upsert(rows, "https://db.test", "key", client=fake_client)   # same rows again
    assert n1 == 1 and n2 == 1
    assert len(db) == 1                                # no duplicate created
    assert db[("^NSEI", "2024-01-02")]["close"] == "1.5"


def test_upsert_chunks_large_backfills():
    """A 1200-row backfill must be split into 500-row chunks (3 calls)."""
    calls = []

    def fake_client(method, url_, headers, json_body):
        calls.append(len(json_body["p_rows"]))
        return len(json_body["p_rows"])

    rows = [{"ticker": "^NSEI", "date": f"2024-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}"}
            for i in range(1200)]
    n = upsert(rows, "https://db.test", "key", client=fake_client, chunk_size=500)
    assert calls == [500, 500, 200]
    assert n == 1200


def test_fetch_all_one_bad_ticker_does_not_crash():
    good = _hist_frame([("2024-01-02", 1, 2, 0.5, 1.5, 1.5, 100)])
    cfgs = [
        {"symbol": "^NSEI", "market": "IN", "enabled": True},
        {"symbol": "BZ=F", "market": "MACRO", "enabled": True},
        {"symbol": "GIFT-NIFTY", "market": "IN", "enabled": False},
    ]

    def fetcher(sym, per):
        if sym == "BZ=F":
            raise RuntimeError("empty history")
        return good

    out, failed = fetch_all(cfgs, "5d", fetcher, sleep=lambda s: None, retries=1)
    assert set(out) == {"^NSEI"}
    assert [f["symbol"] for f in failed] == ["BZ=F"]


def test_backfill_job_report_shape_offline():
    cfg = load_config()
    good = _hist_frame([("2024-01-02", 1, 2, 0.5, 1.5, 1.5, 100)])

    def fetcher(sym, per):
        if sym == "BZ=F":
            raise RuntimeError("empty")
        return good

    report = backfill(cfg, url="", key="", fetcher=fetcher, sleep=lambda s: None)
    assert report["ok"] is False                       # BZ=F failed
    assert report["failed_tickers"] == ["BZ=F"]
    assert isinstance(report["flags"], list)
    assert "^NSEI" in report["report"]


def test_quality_flags_accepts_string_dates_from_rows():
    """_series() produces ISO-string dates; gap detection must parse them
    (regression: TypeError str - str in the live daily run)."""
    cfg = {"tickers": [{"symbol": "^NSEI", "market": "IN"}],
           "defaults": {"move_flag_pct": 6, "missing_days_flag": 5}}
    series = {"^NSEI": {
        "2024-01-02": {"close": 100.0, "open": 99.0, "log_return": None},
        "2024-01-15": {"close": 112.0, "open": 110.0, "log_return": None},  # 12-day gap, +12% move
    }}
    flags = quality_flags(series, cfg)
    kinds = [(f["kind"], f["ticker"]) for f in flags]
    assert ("long_gap", "^NSEI") in kinds
    big = [f for f in flags if f["kind"] == "big_move"]
    assert big and big[0]["pct"] > 6                   # 100 -> 103 flagged at 6%