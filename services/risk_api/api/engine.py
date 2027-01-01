"""Mini Aladdin — Phase 2 risk engine.

Pure, deterministic functions over:
  positions      : current holdings [{ticker, quantity, price}]
  price_history  : {ticker: [(date, price), ...]} or {ticker: {date: price}}
                   (use adjusted close; includes benchmark NIFTY50 and rate IN10Y)
  securities     : {ticker: {sector, asset_type, mod_duration, rate_beta}}
  scenarios      : stress scenario definitions [{id, name, description, type, params}]

No I/O, no state, no side effects. numpy + stdlib only so it runs inside a
lightweight serverless function.

Method notes (documented in the UI):
- Returns are simple daily returns from adjusted closes; annualisation 252 days.
- Missing prices: forward-fill up to `max_ffill` trading days, never fabricate.
- A ticker needs `min_obs` valid returns to enter statistical metrics; otherwise
  it is excluded (reported in coverage) and stress uses an assumed beta.
- VaR: historical = empirical quantile of daily returns (direct overlapping
  h-day windows where enough exist, else sqrt(h) scaled); parametric = normal
  z * portfolio sigma from the covariance matrix (complete-case, else
  pairwise covariance repaired to PSD).
"""
from __future__ import annotations

import math
from statistics import NormalDist
from typing import Any

import numpy as np

ENGINE_VERSION = "2.0.0"

DEFAULT_CONFIG: dict[str, Any] = {
    "lookback_days": 252,
    "risk_free_rate": 0.065,
    "trading_days": 252,
    "min_obs": 60,
    "min_pair_obs": 30,
    "max_ffill": 3,
    "confidence_levels": [0.95, 0.99],
    "horizons": [1, 10],
    "benchmark": "NIFTY50",
    "rate_index": "IN10Y",
    "default_beta": 1.0,
}

DEFAULT_SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "nifty_down_20", "name": "Nifty falls 20%", "type": "market_shock",
        "description": "Instant market shock: every holding moves by its beta times a 20% Nifty decline.",
        "params": {"shock_pct": -0.20, "benchmark": "NIFTY50"},
    },
    {
        "id": "march_2020", "name": "Replay March 2020", "type": "historical_replay",
        "description": "What the current portfolio would have done through the Covid crash (Feb–Mar 2020).",
        "params": {"start": "2020-02-01", "end": "2020-03-31", "benchmark": "NIFTY50"},
    },
    {
        "id": "rates_up_1", "name": "Interest rates rise 1%", "type": "rate_shock",
        "description": "Parallel +100 bps shock: bonds by modified duration, equities by estimated 10Y yield sensitivity.",
        "params": {"shock_bps": 100},
    },
]


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _f(x: Any) -> float | None:
    """JSON-safe float (None for NaN / inf)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _num(x: Any) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _conf_key(c: float) -> str:
    return str(int(round(float(c) * 100)))


def _normalize_series(raw: Any) -> dict[str, float]:
    """Accept list[(date, price)], list[dict], or dict[date, price] -> sorted dict."""
    out: dict[str, float] = {}
    if raw is None:
        return out
    if isinstance(raw, dict):
        items = list(raw.items())
    else:
        items = list(raw)
    for item in items:
        if isinstance(item, dict):
            d = item.get("price_date") or item.get("date") or item.get("d")
            v = item.get("adj_close")
            if v is None:
                v = item.get("close")
            if v is None:
                v = item.get("price")
        else:
            try:
                d, v = item[0], item[1]
            except Exception:
                continue
        d = str(d)[:10]
        v = _num(v)
        if d and v is not None and v > 0:
            out[d] = v
    return dict(sorted(out.items()))


def _align(series: dict[str, float], calendar: list[str], max_ffill: int) -> np.ndarray:
    """Align a price series on a trading calendar.

    Forward-fill a missing price only for up to `max_ffill` calendar steps;
    beyond that the value becomes NaN (never fabricated).
    """
    out = np.full(len(calendar), np.nan)
    if not series:
        return out
    last = math.nan
    gap = 0
    started = False
    for i, d in enumerate(calendar):
        if d in series:
            last = series[d]
            gap = 0
            started = True
            out[i] = last
        elif started:
            gap += 1
            out[i] = last if gap <= max_ffill else math.nan
    return out


def _returns(prices: np.ndarray) -> np.ndarray:
    if prices.size < 2:
        return np.array([], dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = prices[1:] / prices[:-1] - 1.0
    r[~np.isfinite(r)] = np.nan
    return r


def ols_beta(y: np.ndarray, x: np.ndarray) -> dict[str, Any] | None:
    """OLS regression y = alpha + beta * x on common finite observations."""
    mask = np.isfinite(x) & np.isfinite(y)
    n = int(mask.sum())
    if n < 3:
        return None
    xx = x[mask]
    yy = y[mask]
    mx = float(xx.mean())
    my = float(yy.mean())
    sxx = float(((xx - mx) ** 2).sum())
    if sxx <= 1e-18:
        return None
    sxy = float(((xx - mx) * (yy - my)).sum())
    syy = float(((yy - my) ** 2).sum())
    beta = sxy / sxx
    r2 = (sxy * sxy) / (sxx * syy) if syy > 1e-18 else 0.0
    return {
        "beta": float(beta),
        "alpha_daily": float(my - beta * mx),
        "r2": float(max(0.0, min(1.0, r2))),
        "n": n,
    }


def _pearson(x: np.ndarray, y: np.ndarray, min_obs: int) -> tuple[float | None, int]:
    mask = np.isfinite(x) & np.isfinite(y)
    n = int(mask.sum())
    if n < min_obs:
        return None, n
    xx = x[mask]
    yy = y[mask]
    sx = float(xx.std(ddof=1))
    sy = float(yy.std(ddof=1))
    if sx <= 1e-18 or sy <= 1e-18:
        return None, n
    c = float(np.corrcoef(xx, yy)[0, 1])
    if not math.isfinite(c):
        return None, n
    return max(-1.0, min(1.0, c)), n


def _month_index(month: str) -> int:
    try:
        y, m = month[:7].split("-")
        return int(y) * 12 + int(m)
    except Exception:
        return -1


def _monthly_last(series: dict[str, float]) -> dict[str, float]:
    out: dict[str, float] = {}
    for d in sorted(series.keys()):
        out[d[:7]] = series[d]
    return out


def estimate_rate_beta(series: dict[str, float], rate_series: dict[str, float],
                       min_months: int = 18) -> dict[str, Any] | None:
    """Regress monthly asset returns on monthly change in the 10Y yield (pp).

    Returns slope in %-return per 1 percentage point yield change, plus n months.
    """
    if not series or not rate_series:
        return None
    asset_m = _monthly_last(series)
    rate_m = _monthly_last(rate_series)
    common = sorted(set(asset_m) & set(rate_m))
    if len(common) < min_months + 1:
        return None
    xs: list[float] = []
    ys: list[float] = []
    for prev, cur in zip(common, common[1:]):
        if _month_index(cur) - _month_index(prev) != 1:
            continue
        p0, p1 = asset_m[prev], asset_m[cur]
        if p0 <= 0 or p1 <= 0:
            continue
        r = p1 / p0 - 1.0
        dy = rate_m[cur] - rate_m[prev]
        if math.isfinite(r) and math.isfinite(dy):
            xs.append(dy)
            ys.append(r)
    if len(xs) < min_months:
        return None
    x = np.asarray(xs, dtype=float)
    y = np.asarray(ys, dtype=float)
    var = float(((x - x.mean()) ** 2).sum())
    if var <= 1e-18:
        return None
    cov = float(((x - x.mean()) * (y - y.mean())).sum())
    return {"rate_beta": cov / var, "months": len(xs)}


def _build_calendar(hist: dict[str, dict[str, float]], benchmark: str,
                    lookback_days: int) -> list[str]:
    bench = hist.get(benchmark) or {}
    if len(bench) >= 2:
        dates = list(bench.keys())
    else:
        all_dates: set[str] = set()
        for s in hist.values():
            all_dates.update(s.keys())
        dates = sorted(all_dates)
    dates = sorted(dates)
    return dates[-(lookback_days + 1):]


# ---------------------------------------------------------------------------
# main entry point
# ---------------------------------------------------------------------------
def compute_risk(
    *,
    positions: list[dict[str, Any]],
    price_history: dict[str, Any],
    securities: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
    scenarios: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    cfg = {**DEFAULT_CONFIG, **(config or {})}
    benchmark = str(cfg.get("benchmark") or "NIFTY50").upper()
    rate_index = str(cfg.get("rate_index") or "IN10Y").upper()
    trading_days = int(cfg["trading_days"])
    min_obs = int(cfg["min_obs"])
    min_pair_obs = int(cfg["min_pair_obs"])
    max_ffill = int(cfg["max_ffill"])
    rf = float(cfg["risk_free_rate"])
    default_beta = float(cfg["default_beta"])
    warnings: list[str] = []

    hist: dict[str, dict[str, float]] = {
        str(t).upper(): _normalize_series(s) for t, s in (price_history or {}).items()
    }
    sec_map: dict[str, dict[str, Any]] = {
        str(k).upper(): (v or {}) for k, v in (securities or {}).items()
    }

    # ---- positions & weights -------------------------------------------------
    pos_rows: list[dict[str, Any]] = []
    total_value = 0.0
    for p in positions or []:
        ticker = str(p.get("ticker") or "").upper().strip()
        if not ticker:
            continue
        qty = _num(p.get("quantity")) or 0.0
        if qty <= 0:
            continue
        price = _num(p.get("price"))
        if (price is None or price <= 0) and hist.get(ticker):
            price = list(hist[ticker].values())[-1]
        if price is None or price <= 0:
            warnings.append(f"{ticker}: no current price — excluded from risk calculations.")
            continue
        value = qty * price
        total_value += value
        pos_rows.append({"ticker": ticker, "quantity": qty, "price": price, "value": value})
    if total_value <= 0 or not pos_rows:
        raise ValueError("Portfolio has no priced positions — add transactions first.")
    for r in pos_rows:
        r["weight"] = r["value"] / total_value

    # ---- calendar, aligned prices, returns ----------------------------------
    calendar = _build_calendar(hist, benchmark, int(cfg["lookback_days"]))
    if len(calendar) < 2:
        raise ValueError("Not enough price history to compute risk — run the history backfill.")

    bench_series = hist.get(benchmark) or {}
    bench_aligned = _align(bench_series, calendar, max_ffill)
    bench_rets = _returns(bench_aligned)
    has_bench = bench_rets.size > 0 and int(np.isfinite(bench_rets).sum()) >= min_obs
    if not has_bench:
        warnings.append(
            f"Benchmark {benchmark} history is missing or too short — beta and market scenarios are limited."
        )

    asset_rets: dict[str, np.ndarray] = {}
    n_valid: dict[str, int] = {}
    for r in pos_rows:
        t = r["ticker"]
        aligned = _align(hist.get(t) or {}, calendar, max_ffill)
        rets = _returns(aligned)
        if rets.size < bench_rets.size:
            padded = np.full(bench_rets.size if bench_rets.size else rets.size, np.nan)
            padded[: rets.size] = rets
            rets = padded
        asset_rets[t] = rets
        n_valid[t] = int(np.isfinite(rets).sum())

    covered = [r["ticker"] for r in pos_rows if n_valid.get(r["ticker"], 0) >= min_obs]
    uncovered = [r["ticker"] for r in pos_rows if r["ticker"] not in covered]
    covered_weight = sum(r["weight"] for r in pos_rows if r["ticker"] in covered)
    if uncovered:
        warnings.append(
            "Insufficient price history (needs {} days) for: {}. Excluded from statistical metrics."
            .format(min_obs, ", ".join(uncovered))
        )
    if covered_weight < 1.0 - 1e-9 and covered_weight > 0:
        warnings.append(
            f"Statistical metrics cover {covered_weight * 100:.1f}% of portfolio value."
        )

    T = max(bench_rets.size, max((a.size for a in asset_rets.values()), default=0))
    port_r = np.full(T, np.nan)
    for i in range(T):
        wsum = 0.0
        rsum = 0.0
        for t in covered:
            arr = asset_rets[t]
            if i < arr.size and np.isfinite(arr[i]):
                w = next(r["weight"] for r in pos_rows if r["ticker"] == t)
                wsum += w
                rsum += w * float(arr[i])
        if wsum > 0:
            port_r[i] = rsum / wsum

    valid_port = np.isfinite(port_r)
    n_obs = int(valid_port.sum())

    # ---- metrics -------------------------------------------------------------
    min_obs_eff = int(cfg["min_obs"])
    metrics: dict[str, Any] | None = None
    if covered and covered_weight > 0 and n_obs >= min_obs_eff:
        r = port_r[valid_port]
        mean_d = float(r.mean())
        std_d = float(r.std(ddof=1)) if n_obs > 1 else 0.0
        ann_ret = mean_d * trading_days
        ann_vol = std_d * math.sqrt(trading_days)
        cum_ret = float(np.prod(1.0 + r) - 1.0)
        sharpe = (ann_ret - rf) / ann_vol if ann_vol > 1e-12 else None
        mar = rf / trading_days
        downside = np.minimum(r - mar, 0.0)
        downside_dev = float(np.sqrt(np.mean(downside ** 2)) * math.sqrt(trading_days))
        sortino = (ann_ret - rf) / downside_dev if downside_dev > 1e-12 else None
        b = ols_beta(port_r, bench_rets) if has_bench and bench_rets.size == port_r.size else None
        metrics = {
            "annualized_return": _f(ann_ret),
            "annualized_volatility": _f(ann_vol),
            "cumulative_return": _f(cum_ret),
            "daily_volatility": _f(std_d),
            "sharpe": _f(sharpe),
            "sortino": _f(sortino),
            "downside_deviation": _f(downside_dev),
            "beta": _f(b["beta"]) if b else None,
            "beta_r2": _f(b["r2"]) if b else None,
            "beta_obs": int(b["n"]) if b else 0,
            "n_observations": n_obs,
            "risk_free_rate": rf,
            "trading_days": trading_days,
        }
    else:
        warnings.append(
            "Not enough overlapping return history to compute risk metrics "
            f"(need {min_obs_eff} observations, have {n_obs})."
        )

    # ---- VaR -----------------------------------------------------------------
    var_block: dict[str, Any] | None = None
    if metrics is not None:
        confs = [float(c) for c in cfg["confidence_levels"]]
        horizons = [int(h) for h in cfg["horizons"]]
        r_valid = port_r[valid_port]
        historical: dict[str, dict[str, Any]] = {}
        for h in horizons:
            dist: np.ndarray | None
            note = "direct"
            if h == 1:
                dist = r_valid
            else:
                if r_valid.size >= h:
                    win = np.lib.stride_tricks.sliding_window_view(port_r, h)
                    ok = np.isfinite(win).all(axis=1)
                    dist = np.prod(1.0 + win[ok], axis=1) - 1.0
                    if dist.size < max(20, min_obs_eff // 2):
                        dist = None
                else:
                    dist = None
                if dist is None:
                    note = "scaled_sqrt_h"
            per_conf: dict[str, Any] = {}
            for c in confs:
                if note == "direct" and dist is not None:
                    loss_pct = -float(np.quantile(dist, 1.0 - c))
                else:
                    q1 = float(np.quantile(r_valid, 1.0 - c))
                    loss_pct = -q1 * math.sqrt(h)
                per_conf[_conf_key(c)] = {
                    "loss_pct": _f(loss_pct),
                    "loss_amount": _f(loss_pct * total_value),
                    "note": note,
                }
            historical[str(h)] = per_conf

        # parametric: covariance matrix of covered assets
        param_notes: dict[str, Any] = {}
        if covered:
            k_tickers = covered
            w_cov = np.array([next(r["weight"] for r in pos_rows if r["ticker"] == t) for t in k_tickers], dtype=float)
            w_cov = w_cov / w_cov.sum()
            K = len(k_tickers)
            R = np.column_stack([asset_rets[t][:T] if asset_rets[t].size >= T else np.pad(asset_rets[t], (0, T - asset_rets[t].size), constant_values=np.nan) for t in k_tickers])
            complete = np.isfinite(R).all(axis=1)
            n_complete = int(complete.sum())
            if K == 1:
                cov = np.atleast_2d(np.cov(R[complete, 0], ddof=1)) if n_complete >= 3 else None
                cov_mode = "complete_cases"
                cov_obs = n_complete
            elif n_complete >= max(3, min_obs_eff // 2):
                cov = np.atleast_2d(np.cov(R[complete], rowvar=False, ddof=1))
                cov_mode = "complete_cases"
                cov_obs = n_complete
            else:
                cov = np.zeros((K, K), dtype=float)
                pair_ok = True
                for i in range(K):
                    for j in range(i, K):
                        mask = np.isfinite(R[:, i]) & np.isfinite(R[:, j])
                        n = int(mask.sum())
                        if n < 3:
                            pair_ok = False
                            continue
                        xi = R[mask, i]
                        xj = R[mask, j]
                        c = float(((xi - xi.mean()) * (xj - xj.mean())).sum() / (n - 1))
                        cov[i, j] = c
                        cov[j, i] = c
                if not pair_ok:
                    cov = None
                else:
                    vals, vecs = np.linalg.eigh(cov)
                    vals = np.clip(vals, 0.0, None)
                    cov = vecs @ np.diag(vals) @ vecs.T
                cov_mode = "pairwise_psd"
                cov_obs = int(n_obs)
            if cov is not None:
                sigma_d = float(math.sqrt(max(0.0, float(w_cov @ cov @ w_cov))))
                parametric: dict[str, dict[str, Any]] = {}
                for h in horizons:
                    per_conf = {}
                    for c in confs:
                        z = float(NormalDist().inv_cdf(c))
                        loss_pct = z * sigma_d * math.sqrt(h)
                        per_conf[_conf_key(c)] = {
                            "loss_pct": _f(loss_pct),
                            "loss_amount": _f(loss_pct * total_value),
                            "note": "normal_approximation",
                        }
                    parametric[str(h)] = per_conf
                param_notes = {"daily_volatility": _f(sigma_d), "covariance_observations": cov_obs,
                               "covariance_method": cov_mode}
            else:
                parametric = {}
                param_notes = {"error": "insufficient_observations_for_covariance"}
        else:
            parametric = {}
            param_notes = {"error": "no_covered_assets"}
        var_block = {
            "historical": historical,
            "parametric": parametric,
            "parametric_notes": param_notes,
            "method_notes": {
                "historical": "Empirical quantile of daily portfolio returns (fat tails captured).",
                "parametric": "Normal approximation: z x portfolio sigma from covariance matrix.",
                "positive_loss": "Losses are reported as positive numbers (a VaR of 2.0% means a loss of 2.0%).",
            },
        }

    # ---- correlation matrix --------------------------------------------------
    corr_tickers = [r["ticker"] for r in pos_rows if n_valid.get(r["ticker"], 0) >= min_pair_obs]
    corr_matrix: list[list[float | None]] = []
    overlap: list[list[int]] = []
    for i, ti in enumerate(corr_tickers):
        row_m: list[float | None] = []
        row_n: list[int] = []
        for j, tj in enumerate(corr_tickers):
            if i == j:
                row_m.append(1.0)
                row_n.append(n_valid.get(ti, 0))
                continue
            c, n = _pearson(asset_rets[ti], asset_rets[tj], min_pair_obs)
            row_m.append(_f(c))
            row_n.append(n)
            if j > i and c is None:
                warnings.append(f"Correlation {ti}–{tj}: insufficient overlapping history.")
        corr_matrix.append(row_m)
        overlap.append(row_n)

    # ---- betas (all positions, with fallback) --------------------------------
    betas: dict[str, dict[str, Any]] = {}
    for r in pos_rows:
        t = r["ticker"]
        b = None
        if has_bench and asset_rets[t].size == bench_rets.size:
            b = ols_beta(asset_rets[t], bench_rets)
        if b and b["n"] >= min_obs_eff:
            betas[t] = {"beta": float(b["beta"]), "source": "estimated", "r2": _f(b["r2"]), "n": int(b["n"])}
        else:
            sec = sec_map.get(t, {})
            atype = str(sec.get("asset_type") or "stock").lower()
            fallback = 0.0 if atype in ("bond", "cash", "debt") else default_beta
            betas[t] = {"beta": fallback, "source": "assumed", "r2": None, "n": int(b["n"]) if b else 0}
            warnings.append(f"{t}: insufficient history for beta — using assumed beta {fallback:.2f}.")

    # ---- stress tests --------------------------------------------------------
    scenario_list = scenarios if scenarios is not None else DEFAULT_SCENARIOS
    stress_results: list[dict[str, Any]] = []
    for sc in scenario_list:
        try:
            stype = sc.get("type")
            if stype == "market_shock":
                res = _stress_market_shock(sc, pos_rows, betas, total_value)
            elif stype == "historical_replay":
                res = _stress_replay(sc, pos_rows, betas, hist, benchmark, total_value, max(5, max_ffill))
            elif stype == "rate_shock":
                res = _stress_rate_shock(sc, pos_rows, sec_map, hist, rate_index, total_value)
            else:
                res = {"id": sc.get("id"), "name": sc.get("name"), "type": stype,
                       "description": sc.get("description"), "error": f"Unknown scenario type: {stype}"}
            res.setdefault("description", sc.get("description"))
            stress_results.append(res)
        except Exception as e:  # a broken scenario never breaks the whole response
            stress_results.append({
                "id": sc.get("id"), "name": sc.get("name"), "type": sc.get("type"),
                "description": sc.get("description"), "error": str(e),
            })

    # ---- assemble ------------------------------------------------------------
    positions_out = []
    for r in pos_rows:
        t = r["ticker"]
        positions_out.append({
            "ticker": t,
            "quantity": _f(r["quantity"]),
            "price": _f(r["price"]),
            "value": _f(r["value"]),
            "weight": _f(r["weight"]),
            "beta": _f(betas[t]["beta"]),
            "beta_source": betas[t]["source"],
            "beta_r2": betas[t]["r2"],
            "included_in_metrics": t in covered,
        })

    return {
        "engine_version": ENGINE_VERSION,
        "as_of": calendar[-1],
        "total_value": _f(total_value),
        "positions": positions_out,
        "weights": {r["ticker"]: _f(r["weight"]) for r in pos_rows},
        "coverage": {
            "covered_weight": _f(covered_weight),
            "excluded": uncovered,
            "n_positions": len(pos_rows),
            "n_covered": len(covered),
        },
        "window": {
            "start": calendar[0],
            "end": calendar[-1],
            "n_days": len(calendar) - 1,
            "lookback_days": int(cfg["lookback_days"]),
            "benchmark": benchmark,
        },
        "metrics": metrics,
        "var": var_block,
        "correlation": {
            "tickers": corr_tickers,
            "matrix": corr_matrix,
            "overlap_days": overlap,
            "min_pair_obs": min_pair_obs,
        },
        "betas": betas,
        "stress": stress_results,
        "warnings": list(dict.fromkeys(warnings)),
    }


# ---------------------------------------------------------------------------
# stress scenario implementations
# ---------------------------------------------------------------------------
def _stress_market_shock(sc, pos_rows, betas, total_value) -> dict[str, Any]:
    params = sc.get("params") or {}
    shock = float(params.get("shock_pct", -0.20))
    rows = []
    warnings: list[str] = []
    total_impact = 0.0
    for r in pos_rows:
        t = r["ticker"]
        b = betas[t]
        impact_pct = b["beta"] * shock
        impact = impact_pct * r["value"]
        total_impact += impact
        if b["source"] == "assumed":
            warnings.append(f"{t}: beta assumed ({b['beta']:.2f}) — no sufficient history.")
        rows.append({
            "ticker": t,
            "value": _f(r["value"]),
            "beta": _f(b["beta"]),
            "beta_source": b["source"],
            "impact_pct": _f(impact_pct),
            "impact_amount": _f(impact),
        })
    rows.sort(key=lambda x: (x["impact_amount"] or 0.0))
    return {
        "id": sc.get("id"), "name": sc.get("name"), "type": "market_shock",
        "total_impact": _f(total_impact),
        "total_impact_pct": _f(total_impact / total_value),
        "positions": rows,
        "warnings": warnings,
        "params": {"shock_pct": shock},
    }


def _stress_replay(sc, pos_rows, betas, hist, benchmark, total_value, ff: int) -> dict[str, Any]:
    params = sc.get("params") or {}
    start = str(params.get("start", "2020-02-01"))
    end = str(params.get("end", "2020-03-31"))
    bench_series = hist.get(benchmark) or {}
    if not bench_series:
        return {"id": sc.get("id"), "name": sc.get("name"), "type": "historical_replay",
                "error": f"Benchmark {benchmark} history missing — run the history backfill."}
    all_dates = sorted(bench_series.keys())
    win_dates = [d for d in all_dates if start <= d <= end]
    if len(win_dates) < 2:
        return {"id": sc.get("id"), "name": sc.get("name"), "type": "historical_replay",
                "error": f"No benchmark history between {start} and {end} — run the history backfill."}
    prior = [d for d in all_dates if d < win_dates[0]]
    calendar = ([prior[-1]] if prior else []) + win_dates
    bench_aligned = _align(bench_series, calendar, ff)
    bench_rets = _returns(bench_aligned)
    T = bench_rets.size
    if T < 1:
        return {"id": sc.get("id"), "name": sc.get("name"), "type": "historical_replay",
                "error": "Not enough benchmark observations in replay window."}

    ticker_daily: dict[str, np.ndarray] = {}
    ticker_source: dict[str, str] = {}
    warnings: list[str] = []
    for r in pos_rows:
        t = r["ticker"]
        aligned = _align(hist.get(t) or {}, calendar, ff)
        ar = _returns(aligned)
        if ar.size < T:
            ar = np.pad(ar, (0, T - ar.size), constant_values=np.nan)
        else:
            ar = ar[:T]
        beta = betas[t]["beta"]
        daily = np.full(T, np.nan)
        actual_days = 0
        total_days = 0
        for i in range(T):
            br = bench_rets[i]
            if not np.isfinite(br):
                continue
            total_days += 1
            if np.isfinite(ar[i]):
                daily[i] = ar[i]
                actual_days += 1
            else:
                daily[i] = beta * float(br)
        if total_days == 0:
            ticker_source[t] = "beta"
        elif actual_days == total_days:
            ticker_source[t] = "actual"
        elif actual_days == 0:
            ticker_source[t] = "beta"
            warnings.append(f"{t}: no price history in replay window — used beta-based estimate.")
        else:
            ticker_source[t] = "mixed"
            warnings.append(f"{t}: partial price history in replay window — beta estimate used on missing days.")
        ticker_daily[t] = daily

    port_daily = np.zeros(T, dtype=float)
    for r in pos_rows:
        arr = ticker_daily[r["ticker"]]
        arr = np.where(np.isfinite(arr), arr, 0.0)
        port_daily += r["weight"] * arr

    curve: list[dict[str, Any]] = [{"date": calendar[0], "value": 100.0}]
    val = 100.0
    peak = 100.0
    max_dd = 0.0
    for i in range(T):
        val = val * (1.0 + float(port_daily[i]))
        peak = max(peak, val)
        dd = val / peak - 1.0
        max_dd = min(max_dd, dd)
        curve.append({"date": calendar[i + 1], "value": _f(val)})

    positions = []
    for r in pos_rows:
        t = r["ticker"]
        arr = ticker_daily[t]
        arr = np.where(np.isfinite(arr), arr, 0.0)
        cum = float(np.prod(1.0 + arr) - 1.0)
        positions.append({
            "ticker": t,
            "value": _f(r["value"]),
            "total_return": _f(cum),
            "impact_amount": _f(r["value"] * cum),
            "data_source": ticker_source[t],
        })
    positions.sort(key=lambda x: (x["impact_amount"] or 0.0))

    bench_valid = bench_rets[np.isfinite(bench_rets)]
    bench_cum = float(np.prod(1.0 + bench_valid) - 1.0) if bench_valid.size else None
    bench_curve = [{"date": calendar[0], "value": 100.0}]
    bval = 100.0
    for i in range(T):
        br = bench_rets[i]
        if np.isfinite(br):
            bval *= 1.0 + float(br)
        bench_curve.append({"date": calendar[i + 1], "value": _f(bval)})
    cumulative = val / 100.0 - 1.0
    return {
        "id": sc.get("id"), "name": sc.get("name"), "type": "historical_replay",
        "total_impact": _f(total_value * cumulative),
        "total_impact_pct": _f(cumulative),
        "max_drawdown": _f(max_dd),
        "benchmark_return": _f(bench_cum),
        "equity_curve": curve,
        "benchmark_curve": bench_curve,
        "positions": positions,
        "warnings": warnings,
        "params": {"start": start, "end": end, "start_value": _f(total_value)},
    }


def _stress_rate_shock(sc, pos_rows, sec_map, hist, rate_index, total_value) -> dict[str, Any]:
    params = sc.get("params") or {}
    shock_bps = float(params.get("shock_bps", 100.0))
    rate_series = hist.get(rate_index) or {}
    rows = []
    warnings: list[str] = []
    total_impact = 0.0
    for r in pos_rows:
        t = r["ticker"]
        sec = sec_map.get(t, {})
        atype = str(sec.get("asset_type") or "stock").lower()
        duration = _num(sec.get("mod_duration")) or 0.0
        override = _num(sec.get("rate_beta"))
        extra: dict[str, Any] = {}
        if duration > 0:
            impact_pct = -duration * shock_bps / 10000.0
            source = "duration"
            extra["mod_duration"] = duration
        elif override is not None:
            impact_pct = override * (shock_bps / 100.0)
            source = "override"
            extra["rate_beta"] = override
        else:
            est = estimate_rate_beta(hist.get(t) or {}, rate_series)
            if est is not None:
                impact_pct = est["rate_beta"] * (shock_bps / 100.0)
                source = "estimated"
                extra["rate_beta"] = _f(est["rate_beta"])
                extra["months"] = est["months"]
            else:
                impact_pct = 0.0
                source = "unavailable"
                if atype in ("bond", "debt"):
                    warnings.append(f"{t}: bond with no modified duration set — rate impact treated as 0.")
                else:
                    warnings.append(
                        f"{t}: no rate sensitivity data — rate impact treated as 0."
                    )
        impact = impact_pct * r["value"]
        total_impact += impact
        rows.append({
            "ticker": t,
            "value": _f(r["value"]),
            "impact_pct": _f(impact_pct),
            "impact_amount": _f(impact),
            "source": source,
            **extra,
        })
    rows.sort(key=lambda x: (x["impact_amount"] or 0.0))
    return {
        "id": sc.get("id"), "name": sc.get("name"), "type": "rate_shock",
        "total_impact": _f(total_impact),
        "total_impact_pct": _f(total_impact / total_value),
        "positions": rows,
        "warnings": warnings,
        "params": {"shock_bps": shock_bps, "rate_index": rate_index},
    }
