"""Generate the deterministic Phase 2 risk fixture + expected values.

The expected values are computed independently with pandas/scipy (a
"spreadsheet" implementation) and saved to risk_expected.json. The engine
test compares its output against these values.

Run:  python tests/golden/generate_fixture.py
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

HERE = Path(__file__).resolve().parent
LOOKBACK = 252
TRADING_DAYS = 252
RF = 0.065
MIN_OBS = 60
MIN_PAIR_OBS = 30
MAX_FFILL = 3
BENCH = "NIFTY50"
RATE = "IN10Y"
DURATION = 5.0

rng = np.random.default_rng(7)
bdate = pd.bdate_range("2019-12-02", "2026-12-31")
months = pd.period_range("2019-12", "2026-12", freq="M")
yield_m: dict[str, float] = {}
y = 6.8
for m in months:
    y = 6.8 + 0.90 * (y - 6.8) + rng.normal(0, 0.22)
    yield_m[str(m)] = round(float(y), 4)
yield_daily = np.array([yield_m[d.strftime("%Y-%m")] for d in bdate], dtype=float)
dy = np.diff(yield_daily, prepend=yield_daily[0])

bench_r = 0.0003 + 0.009 * rng.normal(size=len(bdate))
reliance_r = 1.10 * bench_r + 0.0002 + 0.011 * rng.normal(size=len(bdate))
tcs_r = 0.85 * bench_r + 0.0003 + 0.010 * rng.normal(size=len(bdate))
bond_r = -DURATION * dy / 100.0 + 0.0015 * rng.normal(size=len(bdate))

thin_r = 1.0 * bench_r[-40:] + 0.0002 + 0.012 * rng.normal(size=40)


def path(start: float, returns: np.ndarray) -> np.ndarray:
    return start * np.cumprod(1.0 + returns)


series = {
    BENCH: pd.Series(path(12000.0, bench_r), index=bdate),
    "RELIANCE": pd.Series(path(2500.0, reliance_r), index=bdate),
    "TCS": pd.Series(path(3800.0, tcs_r), index=bdate),
    "BOND": pd.Series(path(1000.0, bond_r), index=bdate),
    "THIN": pd.Series(path(500.0, thin_r), index=bdate[-40:]),
}

# inject realistic gaps (ffill <= 3 must bridge them; > 3 must produce NaN)
drop_re = bdate[1200:1202]  # 2-day gap mid-2024 -> bridged
series["RELIANCE"] = series["RELIANCE"].drop(index=drop_re)
drop_tcs = bdate[1330:1335]  # 5-day gap -> last 2 days missing after ffill limit 3
series["TCS"] = series["TCS"].drop(index=drop_tcs)

# adjusted close differs from close to verify adj_close is used for returns
ADJ_FACTOR = {BENCH: 1.0, "RELIANCE": 0.97, "TCS": 0.985, "BOND": 1.0, "THIN": 1.0}

rows = []
for ticker, s in series.items():
    for d, v in s.items():
        close = round(float(v), 4)
        adj = round(close * ADJ_FACTOR[ticker], 4)
        rows.append({"ticker": ticker, "price_date": d.strftime("%Y-%m-%d"), "close": close, "adj_close": adj})
for m, val in yield_m.items():
    rows.append({"ticker": RATE, "price_date": f"{m}-01", "close": val, "adj_close": val})

prices_df = pd.DataFrame(rows).sort_values(["ticker", "price_date"])
prices_df.to_csv(HERE / "prices.csv", index=False)

# ---- positions & securities (latest close used as current price) -----------
positions = []
for ticker, qty in [("RELIANCE", 100), ("TCS", 40), ("BOND", 500), ("THIN", 20)]:
    last_close = float(series[ticker].iloc[-1])
    positions.append({"ticker": ticker, "quantity": qty, "price": round(last_close, 4)})

securities = {
    "RELIANCE": {"sector": "Energy", "asset_type": "stock"},
    "TCS": {"sector": "IT", "asset_type": "stock"},
    "BOND": {"sector": "Sovereign", "asset_type": "bond", "mod_duration": DURATION},
    "THIN": {"sector": "IT", "asset_type": "stock"},
}

fixture = {
    "positions": positions,
    "securities": securities,
    "config": {
        "lookback_days": LOOKBACK, "risk_free_rate": RF, "trading_days": TRADING_DAYS,
        "min_obs": MIN_OBS, "min_pair_obs": MIN_PAIR_OBS, "max_ffill": MAX_FFILL,
        "confidence_levels": [0.95, 0.99], "horizons": [1, 10],
        "benchmark": BENCH, "rate_index": RATE, "default_beta": 1.0,
    },
    "scenarios": [
        {"id": "nifty_down_20", "name": "Nifty falls 20%", "type": "market_shock",
         "params": {"shock_pct": -0.20}},
        {"id": "march_2020", "name": "Replay March 2020", "type": "historical_replay",
         "params": {"start": "2020-02-01", "end": "2020-03-31"}},
        {"id": "rates_up_1", "name": "Interest rates rise 1%", "type": "rate_shock",
         "params": {"shock_bps": 100}},
    ],
}
(HERE / "fixture.json").write_text(json.dumps(fixture, indent=2), encoding="utf-8")

# ============================================================================
# Independent "spreadsheet" computation of expected values
# ============================================================================
adj_df = prices_df.pivot(index="price_date", columns="ticker", values="adj_close").sort_index()
rate_s = adj_df[RATE].dropna() if RATE in adj_df else pd.Series(dtype=float)

bench_dates = adj_df[BENCH].dropna().index.tolist()
calendar = bench_dates[-(LOOKBACK + 1):]
prices_cal = adj_df.reindex(calendar).ffill(limit=MAX_FFILL)

tickers = ["RELIANCE", "TCS", "BOND", "THIN"]
rets = prices_cal[tickers + [BENCH]].pct_change().iloc[1:]
bench_rets = rets[BENCH]

n_valid = {t: int(rets[t].notna().sum()) for t in tickers}
covered = [t for t in tickers if n_valid[t] >= MIN_OBS]
uncovered = [t for t in tickers if t not in covered]

total_value = sum(p["quantity"] * p["price"] for p in positions)
values = {p["ticker"]: p["quantity"] * p["price"] for p in positions}
weights = {t: v / total_value for t, v in values.items()}
covered_weight = sum(weights[t] for t in covered)

# portfolio returns: daily renormalisation over covered assets with data
port_r = pd.Series(index=rets.index, dtype=float)
for dt in rets.index:
    wsum = 0.0
    rsum = 0.0
    for t in covered:
        r = rets.at[dt, t]
        if pd.notna(r):
            wsum += weights[t]
            rsum += weights[t] * float(r)
    if wsum > 0:
        port_r.at[dt] = rsum / wsum
port_valid = port_r.dropna()

mean_d = float(port_valid.mean())
std_d = float(port_valid.std(ddof=1))
ann_ret = mean_d * TRADING_DAYS
ann_vol = std_d * math.sqrt(TRADING_DAYS)
cum = float(np.prod(1.0 + port_valid.values) - 1.0)
sharpe = (ann_ret - RF) / ann_vol
mar = RF / TRADING_DAYS
downside = np.minimum(port_valid.values - mar, 0.0)
downside_dev = float(np.sqrt(np.mean(downside ** 2)) * math.sqrt(TRADING_DAYS))
sortino = (ann_ret - RF) / downside_dev

# beta via scipy linregress on common valid days
common = port_r.notna() & bench_rets.notna()
lr = stats.linregress(bench_rets[common], port_r[common])
beta = float(lr.slope)
r2 = float(lr.rvalue ** 2)
beta_obs = int(common.sum())

# VaR
r = port_valid.values
hist = {}
for h in (1, 10):
    if h == 1:
        dist = r
    else:
        windows = np.lib.stride_tricks.sliding_window_view(port_r.values, h)
        ok = np.isfinite(windows).all(axis=1)
        dist = np.prod(1.0 + windows[ok], axis=1) - 1.0
    hist[str(h)] = {}
    for c in (0.95, 0.99):
        loss_pct = -float(np.quantile(dist, 1 - c))
        hist[str(h)][str(int(c * 100))] = {"loss_pct": loss_pct, "loss_amount": loss_pct * total_value, "note": "direct"}

R = rets[covered].dropna()
cov = np.cov(R.values, rowvar=False, ddof=1)
w_cov = np.array([weights[t] for t in covered])
w_cov = w_cov / w_cov.sum()
sigma_d = float(math.sqrt(w_cov @ cov @ w_cov))
param = {}
for h in (1, 10):
    param[str(h)] = {}
    for c in (0.95, 0.99):
        z = float(stats.norm.ppf(c))
        loss_pct = z * sigma_d * math.sqrt(h)
        param[str(h)][str(int(c * 100))] = {"loss_pct": loss_pct, "loss_amount": loss_pct * total_value}

# correlation matrix
corr_tickers = [t for t in tickers if n_valid[t] >= MIN_PAIR_OBS]
corr_df = rets[corr_tickers].corr(min_periods=MIN_PAIR_OBS)
corr_matrix = [[None if pd.isna(v) else float(v) for v in row] for row in corr_df.values]

# betas per position (estimated if >= MIN_OBS common days else fallback)
betas = {}
for t in tickers:
    c2 = rets[t].notna() & bench_rets.notna()
    if int(c2.sum()) >= MIN_OBS:
        betas[t] = float(stats.linregress(bench_rets[c2], rets[t][c2]).slope)
    else:
        betas[t] = 0.0 if securities[t]["asset_type"] in ("bond", "cash") else 1.0

# stress 1: market shock
shock = -0.20
mkt_total = sum(weights[t] * betas[t] * shock * total_value for t in tickers)

# stress 2: replay March 2020
bench_all = adj_df[BENCH].dropna()
win = [d for d in bench_all.index if "2020-02-01" <= d <= "2020-03-31"]
prior = [d for d in bench_all.index if d < win[0]]
replay_cal = [prior[-1]] + win
rp = adj_df.reindex(replay_cal).ffill(limit=5)
rp_rets = rp.pct_change().iloc[1:]
b_rets = rp_rets[BENCH]
port_daily = np.zeros(len(b_rets))
ticker_daily = {}
for t in tickers:
    arr = np.full(len(b_rets), np.nan)
    for i, dt in enumerate(b_rets.index):
        v = rp_rets.at[dt, t]
        br = b_rets.loc[dt]
        if pd.notna(br):
            arr[i] = float(v) if pd.notna(v) else betas[t] * float(br)
    ticker_daily[t] = arr
    port_daily += weights[t] * arr
curve = 100.0 * np.cumprod(1.0 + port_daily)
curve = np.concatenate([[100.0], curve])
peaks = np.maximum.accumulate(curve)
max_dd = float(np.min(curve / peaks - 1.0))
replay_cum = float(curve[-1] / 100.0 - 1.0)
replay_bench = float(np.prod(1.0 + b_rets.dropna().values) - 1.0)

# stress 3: rates +100bps
rate_month_last = {}
for d, v in rate_s.sort_index().items():
    rate_month_last[d[:7]] = float(v)


def monthly_last(s: pd.Series) -> dict[str, float]:
    out = {}
    for d, v in s.dropna().sort_index().items():
        key = d.strftime("%Y-%m") if hasattr(d, "strftime") else str(d)[:7]
        out[key] = float(v)
    return out


def month_idx(m: str) -> int:
    y, mm = m.split("-")
    return int(y) * 12 + int(mm)


rate_betas = {}
for t in tickers:
    am = monthly_last(adj_df[t].dropna())
    common_m = sorted(set(am) & set(rate_month_last))
    xs, ys = [], []
    for p, c in zip(common_m, common_m[1:]):
        if month_idx(c) - month_idx(p) != 1:
            continue
        xs.append(rate_month_last[c] - rate_month_last[p])
        ys.append(am[c] / am[p] - 1.0)
    if len(xs) >= 18 and np.var(xs) > 1e-18:
        slope = float(np.cov(xs, ys, ddof=1)[0, 1] / np.var(xs, ddof=1))
        rate_betas[t] = slope
    else:
        rate_betas[t] = None

rate_total = 0.0
rate_rows = {}
for t in tickers:
    md = securities[t].get("mod_duration", 0.0)
    if md and md > 0:
        impact_pct = -md * 100.0 / 10000.0
        src = "duration"
    elif rate_betas[t] is not None:
        impact_pct = rate_betas[t] * 1.0
        src = "estimated"
    else:
        impact_pct = 0.0
        src = "unavailable"
    rate_total += impact_pct * values[t]
    rate_rows[t] = {"impact_pct": impact_pct, "source": src}

expected = {
    "total_value": total_value,
    "covered_weight": covered_weight,
    "covered": covered,
    "uncovered": uncovered,
    "weights": weights,
    "metrics": {
        "annualized_return": ann_ret, "annualized_volatility": ann_vol,
        "cumulative_return": cum, "daily_volatility": std_d,
        "sharpe": sharpe, "sortino": sortino, "downside_deviation": downside_dev,
        "beta": beta, "beta_r2": r2, "beta_obs": beta_obs, "n_observations": int(port_valid.size),
    },
    "var": {"historical": hist, "parametric": param, "sigma_daily": sigma_d},
    "correlation": {"tickers": corr_tickers, "matrix": corr_matrix},
    "betas": betas,
    "stress": {
        "nifty_down_20": mkt_total,
        "march_2020": {
            "total_impact_pct": replay_cum, "max_drawdown": max_dd, "benchmark_return": replay_bench,
            "curve_end": float(curve[-1]),
            "per_ticker_return": {t: float(np.prod(1.0 + ticker_daily[t]) - 1.0) for t in tickers},
            "data_sources": {t: ("beta" if t == "THIN" else "actual") for t in tickers},
        },
        "rates_up_1": {"total_impact": rate_total, "rows": rate_rows},
    },
    "n_obs_window": int(len(rets)),
    "dates": {"first": calendar[0], "last": calendar[-1]},
}
(HERE / "risk_expected.json").write_text(json.dumps(expected, indent=2), encoding="utf-8")
print("fixture written:", HERE)
print(json.dumps({k: expected[k] for k in ("total_value", "covered_weight", "covered", "uncovered")}, indent=2))
print(json.dumps(expected["metrics"], indent=2))
