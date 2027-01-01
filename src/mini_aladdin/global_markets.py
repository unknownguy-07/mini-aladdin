"""Global markets daily data — how world markets move India.

Fetches daily OHLCV for world indices + macro series via yfinance ONLY (no
NSE/BSE/SGX scraping) and stores them in Supabase `global_prices`
(primary key (ticker, date), idempotent upsert). Jobs:

    python -m mini_aladdin.global_markets --job backfill   # one-time 10y load
    python -m mini_aladdin.global_markets --job daily      # last 5 days
    python -m mini_aladdin.global_markets --job report     # quality report only

Env: SUPABASE_URL, SUPABASE_ANON_KEY (optional SUPABASE_SERVICE_ROLE_KEY).

Design rules:
- One bad ticker never aborts the run; failures are logged and reported.
- Volume 0 on indices/FX/yields means "no volume data" -> stored NULL.
- GIFT Nifty is not on yfinance: placeholder source, warning, never invented.
- Pure analytics functions (returns, lag alignment, correlations, beta, gap)
  are separated from I/O so tests need no network.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "global_markets.json"
IST = ZoneInfo("Asia/Kolkata")


# --------------------------------------------------------------------------
# configuration
# --------------------------------------------------------------------------
def load_config(path: Path | None = None) -> dict:
    cfg = json.loads((path or CONFIG_PATH).read_text(encoding="utf-8"))
    for t in cfg["tickers"]:
        t.setdefault("move_flag_pct", cfg["defaults"]["move_flag_pct"])
        t.setdefault("enabled", True)
    return cfg


def market_tz(cfg: dict, ticker_cfg: dict) -> ZoneInfo:
    mkt = cfg["markets"][ticker_cfg["market"]]
    if ticker_cfg["symbol"] in mkt.get("per_ticker_tz", {}):
        return ZoneInfo(mkt["per_ticker_tz"][ticker_cfg["symbol"]])
    return ZoneInfo(mkt["tz"])


def close_time_ist(ticker_cfg: dict, cfg: dict, day: date) -> str:
    """Market local close on `day`, expressed as an IST timestamp (ISO string).

    Needed because US/Singapore/Asia sessions close after (or before) India's;
    storing the IST instant lets cross-market alignment happen without guessing.
    """
    tz = market_tz(cfg, ticker_cfg)
    hh, mm = (ticker_cfg.get("close_local") or "16:00").split(":")
    local = datetime(day.year, day.month, day.day, int(hh), int(mm), tzinfo=tz)
    return local.astimezone(IST).isoformat()


# --------------------------------------------------------------------------
# fetching (yfinance only, retry with backoff, per-ticker isolation)
# --------------------------------------------------------------------------
def fetch_one(symbol: str, period: str, fetcher=None, sleep=time.sleep,
              retries: int = 3) -> object:
    """Fetch one symbol's daily history. Raises only after all retries."""
    if fetcher is None:
        import yfinance as yf

        def fetcher(sym, per):
            return yf.Ticker(sym).history(period=per, interval="1d", auto_adjust=False)
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            hist = fetcher(symbol, period)
            if hist is None or len(hist) == 0:
                raise RuntimeError(f"{symbol}: empty history")
            return hist
        except Exception as exc:  # network / rate limit / delisted
            last_exc = exc
            if attempt < retries - 1:
                sleep(2 ** attempt)  # exponential backoff: 1s, 2s
    raise last_exc  # type: ignore[misc]


def fetch_all(ticker_cfgs: list[dict], period: str, fetcher=None,
              sleep=time.sleep, retries: int = 3) -> tuple[dict, list[dict]]:
    """Fetch every enabled ticker. Returns ({symbol: history}, [failed cfgs])."""
    out: dict = {}
    failed: list[dict] = []
    for t in ticker_cfgs:
        if not t.get("enabled", True):
            continue
        try:
            out[t["symbol"]] = fetch_one(t["symbol"], period, fetcher, sleep, retries)
        except Exception:
            failed.append(t)
    return out, failed


# --------------------------------------------------------------------------
# rows + upsert
# --------------------------------------------------------------------------
def _num(v):
    """Float -> rounded str or None (NaN/inf/None all become NULL)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return round(f, 6)


def rows_from_history(cfg: dict, histories: dict, source: str = "yfinance") -> list[dict]:
    """Convert yfinance frames to upsert row dicts (PK (ticker, date))."""
    rows: list[dict] = []
    by_symbol = {t["symbol"]: t for t in cfg["tickers"]}
    for symbol, hist in histories.items():
        tcfg = by_symbol[symbol]
        fetched_at = datetime.now(IST).isoformat()
        for row in hist.itertuples():
            idx_ts = getattr(row, "Index", None)
            d = idx_ts.date() if hasattr(idx_ts, "date") else idx_ts
            close = _num(getattr(row, "Close", None))
            if close is None or close <= 0:
                continue  # holiday placeholder bar: no data, never fabricate
            adj = _num(getattr(row, "AdjClose", None))
            vol = _num(getattr(row, "Volume", None))
            if vol is not None and vol <= 0:
                vol = None  # indices/FX/yields carry no volume -> NULL, not 0
            rows.append({
                "ticker": symbol,
                "market": tcfg["market"],
                "date": d.isoformat(),
                "open": _num(getattr(row, "Open", None)),
                "high": _num(getattr(row, "High", None)),
                "low": _num(getattr(row, "Low", None)),
                "close": _num(close),
                "adj_close": _num(adj) if adj is not None else _num(close),
                "volume": int(vol) if vol is not None else None,
                "close_time_ist": close_time_ist(tcfg, cfg, d),
                "source": source,
                "fetched_at": fetched_at,
            })
    return rows


def upsert(rows: list[dict], url: str, key: str, service_key: str | None = None,
           client=None, chunk_size: int = 500) -> int:
    """Idempotent upsert via the upsert_global_prices RPC (PK dedupes).

    Rows are sent in chunks so large backfills don't blow up one request.
    """
    if not rows:
        return 0
    if client is None:
        import requests

        def client(method, url_, headers, json_body):
            r = requests.request(method, url_, headers=headers, json=json_body, timeout=120)
            r.raise_for_status()
            return r.json()
    token = service_key or key
    headers = {"apikey": token, "Authorization": f"Bearer {token}",
               "Content-Type": "application/json"}
    total = 0
    for i in range(0, len(rows), chunk_size):
        chunk = rows[i:i + chunk_size]
        total += int(client("POST", f"{url}/rest/v1/rpc/upsert_global_prices",
                            headers, {"p_rows": chunk}) or len(chunk))
    return total


def write_quality_report(report: dict, url: str, key: str,
                         service_key: str | None = None, client=None) -> None:
    if client is None:
        import requests

        def client(method, url_, headers, json_body):
            r = requests.request(method, url_, headers=headers, json=json_body, timeout=60)
            r.raise_for_status()
            return r.json()
    headers = {"apikey": service_key or key,
               "Authorization": f"Bearer {service_key or key}",
               "Content-Type": "application/json"}
    try:
        client("POST", f"{url}/rest/v1/rpc/upsert_quality_report", headers, {"p": report})
    except Exception as exc:
        print(f"[global-markets] quality report write failed: {exc}")


# --------------------------------------------------------------------------
# pure analytics (no I/O — unit-tested without network)
# --------------------------------------------------------------------------
def log_returns(dates: list, closes: dict) -> dict:
    """Daily log returns per date. Holidays simply have no entry (no ffill)."""
    out: dict = {}
    prev = None
    for d in dates:
        c = closes.get(d)
        if c is None:
            prev = None          # gap: next available day has no prior to diff
            continue
        if prev is not None and prev > 0 and c > 0:
            out[d] = math.log(c / prev)
        prev = c
    return out


def align_lag(india_dates: list, us_dates: list) -> dict:
    """Map each India trading day to the latest US trading day STRICTLY before it.

    US closes ~01:30 IST after India's close, so India(t) is compared with
    US(t-1): the most recent completed US session before India opens on t.
    """
    out: dict = {}
    us_sorted = sorted(us_dates)
    for d in india_dates:
        prior = [u for u in us_sorted if u < d]
        out[d] = prior[-1] if prior else None
    return out


def rolling_corr(xs: list, ys: list, window: int) -> list:
    """Rolling Pearson correlation over aligned (x, y) pairs; None until full."""
    out: list = [None] * len(xs)
    n = len(xs)
    for i in range(window - 1, n):
        x = xs[i - window + 1: i + 1]
        y = ys[i - window + 1: i + 1]
        mx = sum(x) / window
        my = sum(y) / window
        cov = sum((a - mx) * (b - my) for a, b in zip(x, y))
        vx = sum((a - mx) ** 2 for a in x)
        vy = sum((b - my) ** 2 for b in y)
        out[i] = cov / math.sqrt(vx * vy) if vx > 0 and vy > 0 else None
    return out


def beta_vs_lagged(india: dict, us: dict) -> float | None:
    """Beta of India returns on the PREVIOUS-day US returns (cov/var)."""
    us_sorted = sorted(us)
    xs: list = []
    ys: list = []
    for d in sorted(india):
        prior = [u for u in us_sorted if u < d]
        if not prior:
            continue
        u = prior[-1]
        if d in india and u in us:
            xs.append(us[u])
            ys.append(india[d])
    n = len(xs)
    if n < 2:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    var = sum((a - mx) ** 2 for a in xs)
    return cov / var if var > 0 else None


def gap_analysis(rows: dict) -> list:
    """NIFTY open vs previous close, against the S&P return of the night before.

    `rows` maps ticker -> {date: {open, close, log_return}}. Returns one entry
    per India trading day with a prior close: gap_pct and the aligned US
    overnight log return (None when no prior US session exists).
    """
    nifty = rows.get("^NSEI", {})
    sp = rows.get("^GSPC", {})
    out: list = []
    sp_dates = sorted(sp)
    prev = None
    for d in sorted(nifty):
        cur = nifty[d]
        if prev is not None and cur.get("open") is not None and prev.get("close"):
            prior = [u for u in sp_dates if u < d]
            us_ret = sp[prior[-1]].get("log_return") if prior else None
            out.append({
                "date": d,
                "gap_pct": (cur["open"] - prev["close"]) / prev["close"],
                "us_prev_return": us_ret,
            })
        prev = cur
    return out


def quality_flags(rows: dict, cfg: dict) -> list:
    """Flag big daily moves and long missing-day streaks for manual review."""
    flags: list = []
    by_symbol = {t["symbol"]: t for t in cfg["tickers"]}
    for symbol, series in rows.items():
        tcfg = by_symbol.get(symbol, {})
        thresh = float(tcfg.get("move_flag_pct", cfg["defaults"]["move_flag_pct"]))
        dates = sorted(series)
        for i, d in enumerate(dates):
            if i == 0:
                continue
            prev_close = series[dates[i - 1]].get("close")
            close = series[d].get("close")
            if prev_close and close:
                move = abs(close / prev_close - 1.0) * 100.0
                if move > thresh:
                    flags.append({"kind": "big_move", "ticker": symbol, "date": d,
                                  "pct": round(move, 2), "threshold": thresh})
        # missing trading days: gaps in the weekday calendar longer than the flag
        max_gap = cfg["defaults"]["missing_days_flag"]
        prev_d = None
        for ds in dates:
            d = date.fromisoformat(ds) if isinstance(ds, str) else ds
            if prev_d is not None:
                gap = (d - prev_d).days
                if gap - 1 > max_gap:          # weekdays missed between sessions
                    flags.append({"kind": "long_gap", "ticker": symbol,
                                  "date": prev_d.isoformat(), "missing_days": gap - 1})
            prev_d = d
    return flags


# --------------------------------------------------------------------------
# jobs
# --------------------------------------------------------------------------
def _series(rows: list[dict]) -> dict:
    """rows -> {ticker: {date: {open, close, log_return}}} for analytics."""
    out: dict = {}
    for r in rows:
        d = r["date"]
        out.setdefault(r["ticker"], {})[d] = {
            "open": r.get("open"), "close": r.get("close"),
            "log_return": None,
        }
    for series in out.values():
        dates = sorted(series)
        rets = log_returns(dates, {d: series[d]["close"] for d in dates})
        for d, v in rets.items():
            series[d]["log_return"] = v
    return out


def _run(job: str, cfg: dict, url: str, key: str, service_key: str | None,
         fetcher=None, sleep=time.sleep) -> dict:
    period = cfg["defaults"]["fetch_period_backfill"] if job == "backfill" \
        else cfg["defaults"]["fetch_period_daily"]
    enabled = [t for t in cfg["tickers"] if t.get("enabled", True)]
    placeholder = [t for t in cfg["tickers"] if not t.get("enabled", True)]
    for t in placeholder:
        print(f"[global-markets] WARNING: {t['symbol']} ({t.get('label')}) is a "
              f"placeholder — {t.get('note', 'no source configured')}. No rows invented.")

    histories, failed = fetch_all(enabled, period, fetcher, sleep,
                                  int(cfg["defaults"]["fetch_retries"]))
    rows = rows_from_history(cfg, histories)
    written = upsert(rows, url, key, service_key) if (url and key) else 0

    series = _series(rows)
    flags = quality_flags(series, cfg)
    for f in failed:
        print(f"[global-markets] FAILED: {f['symbol']} ({f.get('label')})")
    report = {
        "job": job,
        "ok": len(failed) == 0,
        "rows_upserted": written,
        "failed_tickers": [f["symbol"] for f in failed],
        "flags": flags,
        "report": _render_report(job, rows, failed, flags),
    }
    if url and key:
        write_quality_report(report, url, key, service_key)
    return report


def _render_report(job: str, rows: list[dict], failed: list[dict], flags: list) -> str:
    tickers = sorted({r["ticker"] for r in rows})
    lines = [
        f"global-markets {job} run — {len(rows)} rows upserted, "
        f"{len(tickers)} tickers, {len(failed)} failed.",
    ]
    if tickers:
        lines.append("Tickers: " + ", ".join(tickers))
    if failed:
        lines.append("Failed tickers: " + ", ".join(f["symbol"] for f in failed))
    if flags:
        lines.append(f"Flags for manual review ({len(flags)}):")
        for f in flags[:20]:
            if f["kind"] == "big_move":
                lines.append(f"  - {f['ticker']} {f['date']}: move {f['pct']}% "
                             f"> {f['threshold']}% threshold")
            else:
                lines.append(f"  - {f['ticker']}: {f['missing_days']} missing days "
                             f"before {f['date']}")
        if len(flags) > 20:
            lines.append(f"  ... and {len(flags) - 20} more")
    else:
        lines.append("No flags.")
    return "\n".join(lines)


def backfill(cfg: dict | None = None, url: str | None = None, key: str | None = None,
             service_key: str | None = None, fetcher=None, sleep=time.sleep) -> dict:
    cfg = cfg or load_config()
    return _run("backfill", cfg, url or "", key or "", service_key, fetcher, sleep)


def daily_update(cfg: dict | None = None, url: str | None = None, key: str | None = None,
                 service_key: str | None = None, fetcher=None, sleep=time.sleep) -> dict:
    cfg = cfg or load_config()
    return _run("daily", cfg, url or "", key or "", service_key, fetcher, sleep)


def main() -> int:
    ap = argparse.ArgumentParser(description="Mini Aladdin global markets sync")
    ap.add_argument("--job", choices=["backfill", "daily", "report"], default="daily")
    args = ap.parse_args()

    url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    key = os.environ.get("SUPABASE_ANON_KEY", "")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or None
    cfg = load_config()

    if args.job == "report":
        report = {"job": "report", "ok": True, "rows_upserted": 0,
                  "failed_tickers": [], "flags": [],
                  "report": "report-only run (no fetch)."}
        if url and key:
            write_quality_report(report, url, key, service_key)
        print(json.dumps(report, indent=2))
        return 0

    fn = backfill if args.job == "backfill" else daily_update
    result = fn(cfg, url, key, service_key)
    print(result["report"])
    print(json.dumps({k: result[k] for k in ("job", "ok", "rows_upserted",
                                             "failed_tickers")}, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())