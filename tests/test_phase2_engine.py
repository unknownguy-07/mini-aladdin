"""Phase 2 risk engine tests — golden comparison vs independent pandas/scipy
calculation + invariants + edge cases."""
from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "risk_api" / "api"))

from engine import (  # noqa: E402
    DEFAULT_SCENARIOS,
    ENGINE_VERSION,
    compute_risk,
    estimate_rate_beta,
    ols_beta,
)

GOLDEN = Path(__file__).resolve().parent / "golden"


def load_fixture():
    fixture = json.loads((GOLDEN / "fixture.json").read_text(encoding="utf-8"))
    prices: dict[str, list[tuple[str, float]]] = {}
    with open(GOLDEN / "prices.csv", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            prices.setdefault(row["ticker"], []).append((row["price_date"], float(row["adj_close"])))
    for k in prices:
        prices[k].sort()
    expected = json.loads((GOLDEN / "risk_expected.json").read_text(encoding="utf-8"))
    return fixture, prices, expected


@pytest.fixture(scope="module")
def golden():
    fixture, prices, expected = load_fixture()
    result = compute_risk(
        positions=fixture["positions"],
        price_history=prices,
        securities=fixture["securities"],
        config=fixture["config"],
        scenarios=fixture["scenarios"],
    )
    return fixture, prices, expected, result


# ---------------------------------------------------------------------------
# golden comparison (engine vs spreadsheet)
# ---------------------------------------------------------------------------
def test_engine_version_and_coverage(golden):
    _, _, expected, result = golden
    assert result["engine_version"] == ENGINE_VERSION
    assert result["total_value"] == pytest.approx(expected["total_value"], rel=1e-9)
    assert result["coverage"]["covered_weight"] == pytest.approx(expected["covered_weight"], rel=1e-9)
    assert result["coverage"]["excluded"] == expected["uncovered"]
    assert result["coverage"]["n_positions"] == 4
    for t, w in expected["weights"].items():
        assert result["weights"][t] == pytest.approx(w, rel=1e-9)
    assert result["as_of"] == expected["dates"]["last"]
    assert result["window"]["start"] == expected["dates"]["first"]
    assert result["window"]["n_days"] == expected["n_obs_window"]


def test_golden_metrics(golden):
    _, _, expected, result = golden
    m = result["metrics"]
    for key, val in expected["metrics"].items():
        assert m[key] == pytest.approx(val, rel=1e-7, abs=1e-9), key


def test_golden_var(golden):
    _, _, expected, result = golden
    var = result["var"]
    for method in ("historical", "parametric"):
        for h in ("1", "10"):
            for c in ("95", "99"):
                got = var[method][h][c]
                exp = expected["var"][method][h][c]
                assert got["loss_pct"] == pytest.approx(exp["loss_pct"], rel=1e-7), (method, h, c)
                assert got["loss_amount"] == pytest.approx(exp["loss_amount"], rel=1e-7), (method, h, c)
                assert got["loss_pct"] > 0
    assert var["parametric_notes"]["daily_volatility"] == pytest.approx(expected["var"]["sigma_daily"], rel=1e-7)


def test_golden_correlation(golden):
    _, _, expected, result = golden
    corr = result["correlation"]
    assert corr["tickers"] == expected["correlation"]["tickers"]
    for i, row in enumerate(expected["correlation"]["matrix"]):
        for j, val in enumerate(row):
            got = corr["matrix"][i][j]
            if val is None:
                assert got is None
            else:
                assert got == pytest.approx(val, rel=1e-7, abs=1e-9), (i, j)


def test_golden_market_shock(golden):
    _, _, expected, result = golden
    sc = next(s for s in result["stress"] if s["id"] == "nifty_down_20")
    assert sc["total_impact"] == pytest.approx(expected["stress"]["nifty_down_20"], rel=1e-7)
    assert sc["total_impact_pct"] == pytest.approx(expected["stress"]["nifty_down_20"] / expected["total_value"], rel=1e-7)
    for row in sc["positions"]:
        assert row["beta"] == pytest.approx(expected["betas"][row["ticker"]], rel=1e-7)


def test_golden_march_2020_replay(golden):
    _, _, expected, result = golden
    sc = next(s for s in result["stress"] if s["id"] == "march_2020")
    exp = expected["stress"]["march_2020"]
    assert sc["total_impact_pct"] == pytest.approx(exp["total_impact_pct"], rel=1e-7)
    assert sc["max_drawdown"] == pytest.approx(exp["max_drawdown"], rel=1e-7)
    assert sc["benchmark_return"] == pytest.approx(exp["benchmark_return"], rel=1e-7)
    assert sc["equity_curve"][0]["value"] == pytest.approx(100.0)
    assert sc["equity_curve"][-1]["value"] == pytest.approx(exp["curve_end"], rel=1e-7)
    for row in sc["positions"]:
        t = row["ticker"]
        assert row["total_return"] == pytest.approx(exp["per_ticker_return"][t], rel=1e-7)
        assert row["data_source"] == exp["data_sources"][t]


def test_golden_rates_shock(golden):
    _, _, expected, result = golden
    sc = next(s for s in result["stress"] if s["id"] == "rates_up_1")
    exp = expected["stress"]["rates_up_1"]
    assert sc["total_impact"] == pytest.approx(exp["total_impact"], rel=1e-7)
    for row in sc["positions"]:
        t = row["ticker"]
        assert row["source"] == exp["rows"][t]["source"], t
        assert row["impact_pct"] == pytest.approx(exp["rows"][t]["impact_pct"], rel=1e-6)
    bond = next(r for r in sc["positions"] if r["ticker"] == "BOND")
    assert bond["impact_pct"] == pytest.approx(-0.05)


# ---------------------------------------------------------------------------
# invariants
# ---------------------------------------------------------------------------
def test_var_ordering_and_consistency(golden):
    _, _, _, result = golden
    var = result["var"]
    for method in ("historical", "parametric"):
        for h in ("1", "10"):
            v95 = var[method][h]["95"]["loss_pct"]
            v99 = var[method][h]["99"]["loss_pct"]
            assert v99 >= v95 > 0
    # 10-day >= 1-day for both methods
    assert var["historical"]["10"]["95"]["loss_pct"] >= var["historical"]["1"]["95"]["loss_pct"]
    assert var["parametric"]["10"]["95"]["loss_pct"] > var["parametric"]["1"]["95"]["loss_pct"]


def test_correlation_invariants(golden):
    _, _, _, result = golden
    corr = result["correlation"]
    n = len(corr["tickers"])
    assert n == 4
    for i in range(n):
        assert corr["matrix"][i][i] == pytest.approx(1.0)
        for j in range(n):
            assert corr["matrix"][i][j] == pytest.approx(corr["matrix"][j][i], abs=1e-12)
            assert -1.0 <= corr["matrix"][i][j] <= 1.0


def test_beta_of_single_asset_portfolio(golden):
    fixture, prices, expected, _ = golden
    pos = [p for p in fixture["positions"] if p["ticker"] == "RELIANCE"]
    res = compute_risk(
        positions=pos, price_history=prices, securities=fixture["securities"],
        config=fixture["config"], scenarios=[],
    )
    assert res["metrics"]["beta"] == pytest.approx(expected["betas"]["RELIANCE"], rel=1e-7)
    assert res["coverage"]["covered_weight"] == pytest.approx(1.0)
    assert res["stress"] == []


def test_ols_beta_benchmark_against_itself():
    import numpy as np
    x = np.array([0.01, -0.02, 0.015, 0.005, -0.01, 0.02])
    b = ols_beta(x, x)
    assert b["beta"] == pytest.approx(1.0)
    assert b["r2"] == pytest.approx(1.0)


def test_estimate_rate_beta_synthetic():
    # asset return = -3 * dy -> rate_beta = -3
    months = [f"{y}-{m:02d}" for y in range(2021, 2023) for m in range(1, 13)]
    asset, rate = {}, {}
    price = 100.0
    y = 6.5
    for i, m in enumerate(months):
        asset[f"{m}-01"] = price
        rate[f"{m}-01"] = y
        dy = 0.1 if i % 2 == 0 else -0.07
        price *= 1.0 + (-3.0 * dy) + (0.001 * ((-1) ** i))
        y += dy
    est = estimate_rate_beta(asset, rate)
    assert est is not None
    assert est["rate_beta"] == pytest.approx(-3.0, abs=0.05)
    assert est["months"] == len(months) - 1


def test_insufficient_history_excluded(golden):
    fixture, prices, _, _ = golden
    res = compute_risk(
        positions=[p for p in fixture["positions"] if p["ticker"] == "THIN"],
        price_history=prices, securities=fixture["securities"],
        config=fixture["config"], scenarios=fixture["scenarios"],
    )
    assert res["metrics"] is None
    assert res["coverage"]["covered_weight"] == 0.0
    assert res["coverage"]["excluded"] == ["THIN"]
    assert res["var"] is None
    # fallback beta 1.0 used for market shock
    sc = next(s for s in res["stress"] if s["id"] == "nifty_down_20")
    assert sc["total_impact_pct"] == pytest.approx(-0.20)
    assert any("assumed beta" in w for w in res["warnings"])


def test_no_benchmark_degrades_gracefully(golden):
    fixture, prices, _, _ = golden
    prices2 = {k: v for k, v in prices.items() if k != "NIFTY50"}
    res = compute_risk(
        positions=fixture["positions"], price_history=prices2,
        securities=fixture["securities"], config=fixture["config"],
        scenarios=fixture["scenarios"],
    )
    assert res["metrics"] is not None
    assert res["metrics"]["beta"] is None
    march = next(s for s in res["stress"] if s["id"] == "march_2020")
    assert "error" in march
    rates = next(s for s in res["stress"] if s["id"] == "rates_up_1")
    assert "total_impact" in rates
    assert any("Benchmark" in w for w in res["warnings"])


def test_empty_portfolio_raises():
    with pytest.raises(ValueError):
        compute_risk(positions=[], price_history={}, securities={}, config={})


def test_default_scenarios_shape():
    ids = [s["id"] for s in DEFAULT_SCENARIOS]
    assert ids == ["nifty_down_20", "march_2020", "rates_up_1"]
