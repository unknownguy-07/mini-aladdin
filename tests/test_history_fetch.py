"""Lazy history fetch parsers (pure, no network) for the risk API service."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "services" / "risk_api" / "api"
sys.path.insert(0, str(SERVICE))

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_ANON_KEY", "test-anon-key")

import history_fetch  # noqa: E402


def test_parse_yahoo_chart_basic():
    # 2026-01-05 and 2026-01-06 (epoch seconds, UTC)
    payload = {
        "chart": {
            "result": [{
                "timestamp": [1767571200, 1767657600],
                "indicators": {
                    "quote": [{"close": [100.0, 110.0, None]}],
                    "adjclose": [{"adjclose": [99.0, 109.0, None]}],
                },
            }],
            "error": None,
        }
    }
    rows = history_fetch.parse_yahoo_chart(payload, "RELIANCE", since="2026-01-01")
    assert len(rows) == 2
    assert rows[0]["ticker"] == "RELIANCE"
    assert rows[0]["close"] == "100.000000"
    assert rows[0]["adj_close"] == "99.000000"
    assert rows[1]["close"] == "110.000000"


def test_parse_yahoo_chart_drops_null_and_nonpositive():
    payload = {
        "chart": {
            "result": [{
                "timestamp": [1767571200, 1767657600],
                "indicators": {
                    "quote": [{"close": [100.0, None]}],
                    "adjclose": [{"adjclose": [None, None]}],
                },
            }],
        }
    }
    rows = history_fetch.parse_yahoo_chart(payload, "X", since="2026-01-01")
    assert len(rows) == 1
    assert rows[0]["adj_close"] == "100.000000"  # falls back to close


def test_parse_yahoo_chart_empty_result():
    assert history_fetch.parse_yahoo_chart({"chart": {"result": None}}, "X") == []
    assert history_fetch.parse_yahoo_chart({}, "X") == []


def test_parse_yahoo_chart_respects_since():
    payload = {
        "chart": {
            "result": [{
                "timestamp": [1735689600, 1767571200],  # 2025-01-01, 2026-01-05
                "indicators": {"quote": [{"close": [50.0, 100.0]}], "adjclose": [{"adjclose": [50.0, 100.0]}]},
            }],
        }
    }
    rows = history_fetch.parse_yahoo_chart(payload, "X", since="2026-01-01")
    assert len(rows) == 1
    assert rows[0]["price_date"] == "2026-01-05"


def test_parse_mfapi():
    payload = {"data": [
        {"date": "06-01-2026", "nav": "120.5"},
        {"date": "05-01-2026", "nav": "119.8"},
        {"date": "01-01-2020", "nav": "80.0"},
    ]}
    rows = history_fetch.parse_mfapi(payload, "AMFI:120503", since="2025-01-01")
    assert len(rows) == 2
    assert rows[0]["price_date"] == "2026-01-05"   # sorted ascending
    assert rows[1]["price_date"] == "2026-01-06"
    assert rows[0]["source"] == "amfi"


def test_parse_fred_csv():
    text = "observation_date,INDIRLTLT01STM\n2026-01-01,6.85\n2025-12-01,6.90\n2025-11-01,.\nbad,1.0\n"
    rows = history_fetch.parse_fred_csv(text, since="2025-12-01")
    assert len(rows) == 2
    assert rows[0]["price_date"] == "2025-12-01"
    assert rows[1]["price_date"] == "2026-01-01"
    assert rows[0]["source"] == "fred"


def test_coverage_parsing_shape():
    # _coverage is network-bound; just ensure it degrades gracefully on a dead client.
    class DeadClient:
        def get(self, *a, **k):
            raise RuntimeError("offline")
    count, latest = history_fetch._coverage(DeadClient(), "X")  # type: ignore[arg-type]
    assert count == 0 and latest is None