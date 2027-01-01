"""Phase 2 backfill parser tests (no network)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mini_aladdin.backfill_history import (  # noqa: E402
    parse_fred_csv,
    parse_mfapi_history,
)


def test_parse_fred_csv_skips_missing_and_sorts():
    text = (
        "observation_date,INDIRLTLT01STM\n"
        "2024-01-01,7.10\n"
        "2024-02-01,.\n"
        "2024-03-01,7.05\n"
        "2018-12-01,7.50\n"
    )
    rows = parse_fred_csv(text, since="2019-01-01")
    assert [r["price_date"] for r in rows] == ["2024-01-01", "2024-03-01"]
    assert [r["ticker"] for r in rows] == ["IN10Y", "IN10Y"]
    assert rows[0]["close"] == "7.100000"
    assert rows[0]["source"] == "fred"


def test_parse_fred_csv_handles_garbage():
    assert parse_fred_csv("") == []
    assert parse_fred_csv("header-only") == []
    rows = parse_fred_csv("date,val\n2020-01-01,abc\n2020-02-01,-1\n2020-03-01,5\n")
    assert len(rows) == 1 and rows[0]["price_date"] == "2020-03-01"


def test_parse_mfapi_history_converts_dates():
    payload = {
        "meta": {"scheme_code": 120503},
        "data": [
            {"date": "31-12-2026", "nav": "512.345"},
            {"date": "30-12-2026", "nav": "510.1"},
            {"date": "10-12-2018", "nav": "200.0"},
            {"date": "bad-date", "nav": "1"},
        ],
    }
    rows = parse_mfapi_history(payload, "AMFI:120503", since="2019-01-01")
    assert [r["price_date"] for r in rows] == ["2026-12-30", "2026-12-31"]
    assert rows[1]["adj_close"] == "512.345000"
    assert rows[0]["source"] == "amfi"
    assert all(r["ticker"] == "AMFI:120503" for r in rows)


def test_parse_mfapi_history_handles_empty():
    assert parse_mfapi_history({}, "AMFI:1") == []
    assert parse_mfapi_history({"data": []}, "AMFI:1") == []
