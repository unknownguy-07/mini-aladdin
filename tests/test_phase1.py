from datetime import date
from decimal import Decimal
from mini_aladdin.xirr import xirr, xnpv
from mini_aladdin.csv_import import import_csv
from mini_aladdin.analytics import summarize, build_holdings


def test_xirr_simple():
    flows = [(date(2026, 1, 1), -1000.0), (date(2027, 1, 1), 1100.0)]
    r = xirr(flows)
    assert r is not None and abs(r - 0.10) < 0.005


def test_xirr_requires_sign_change():
    assert xirr([(date(2026, 1, 1), -100.0), (date(2027, 1, 1), -50.0)]) is None


def test_csv_import_quarantines_bad_rows():
    csv_text = "date,ticker,type,quantity,price,fees\n2026-01-01,RELIANCE,BUY,10,2500,5\nbad-date,TCS,BUY,5,3500,0\n2026-01-02,UNKNOWN,BUY,1,10,0\n"
    res = import_csv(csv_text, known_tickers={"RELIANCE", "TCS"})
    assert len(res["valid"]) == 1
    assert len(res["quarantined"]) == 2


def test_summary_pnl_and_allocation():
    txns = [
        {"trade_date": date(2026, 1, 1), "ticker": "RELIANCE", "txn_type": "BUY", "quantity": Decimal("10"), "price": Decimal("2500"), "fees": Decimal("0"), "amount": None},
        {"trade_date": date(2026, 1, 2), "ticker": "TCS", "txn_type": "BUY", "quantity": Decimal("5"), "price": Decimal("3500"), "fees": Decimal("0"), "amount": None},
    ]
    prices = {"RELIANCE": Decimal("2700"), "TCS": Decimal("3600")}
    secs = {"RELIANCE": {"sector": "Energy", "asset_type": "stock"}, "TCS": {"sector": "IT", "asset_type": "stock"}}
    s = summarize(txns, prices, secs, as_of=date(2026, 6, 1))
    assert s["total_value"] == 10 * 2700 + 5 * 3600
    assert s["total_cost"] == 10 * 2500 + 5 * 3500
    assert s["unrealized_pnl"] == (2700 - 2500) * 10 + (3600 - 3500) * 5
    assert s["xirr"] is not None
    assert abs(sum(s["allocation"]["by_sector"].values()) - 1.0) < 1e-9


def test_missing_price_flagged_stale_not_zero():
    txns = [{"trade_date": date(2026, 1, 1), "ticker": "X", "txn_type": "BUY", "quantity": Decimal("1"), "price": Decimal("10"), "fees": Decimal("0"), "amount": None}]
    s = summarize(txns, {}, {}, as_of=date(2026, 6, 1))
    assert s["stale_prices"] == ["X"]
    assert s["positions"][0]["value"] is None
