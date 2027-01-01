"""Backfill historical daily prices for risk analytics (Phase 2).

Sources:
- NSE/BSE equities & ETFs : yfinance daily bars (Close + Adj Close)
- Mutual funds (AMFI:<code>): https://api.mfapi.in/mf/<code> full NAV history
- Benchmark NIFTY50       : yfinance ^NSEI
- Rate index IN10Y        : FRED INDIRLTLT01STM (India 10Y G-sec yield, monthly %)

Writes idempotently to Supabase `price_history` via the upsert_price_history
RPC (or a service_role key if provided). Also refreshes the latest row in
`prices` so the Phase 1 dashboard has current prices.

Usage:
    python -m mini_aladdin.backfill_history              # live, all securities + benchmark
    python -m mini_aladdin.backfill_history --dry-run    # fetch and save CSVs locally
    python -m mini_aladdin.backfill_history --tickers RELIANCE,TCS,AMFI:120503
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
import time
from datetime import date
from pathlib import Path

from .prices import yahoo_symbol
from .sync_prices import _headers, load_dotenv

ROOT = Path(__file__).resolve().parents[2]
SPECIAL_SYMBOLS = {"NIFTY50": "^NSEI"}
RATE_INDEX = "IN10Y"
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=INDIRLTLT01STM"
MFAPI_URL = "https://api.mfapi.in/mf/{code}"
DEFAULT_SINCE = "2019-01-01"


# ---------------------------------------------------------------------------
# pure parsers (unit-testable, no network)
# ---------------------------------------------------------------------------
def parse_fred_csv(text: str, ticker: str = RATE_INDEX, since: str = DEFAULT_SINCE) -> list[dict]:
    """Parse FRED fredgraph CSV -> rows. Missing values ('.') are skipped."""
    rows: list[dict] = []
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if not header or len(header) < 2:
        return rows
    for line in reader:
        if len(line) < 2:
            continue
        d = line[0].strip()[:10]
        raw = line[1].strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", d) or d < since or raw in ("", "."):
            continue
        try:
            v = float(raw)
        except ValueError:
            continue
        if v <= 0:
            continue
        rows.append({
            "ticker": ticker, "price_date": d,
            "close": f"{v:.6f}", "adj_close": f"{v:.6f}", "source": "fred",
        })
    rows.sort(key=lambda r: r["price_date"])
    return rows


def parse_mfapi_history(payload: dict, ticker: str, since: str = DEFAULT_SINCE) -> list[dict]:
    """Parse mfapi.in JSON (dates DD-MM-YYYY, newest first) -> rows sorted ascending."""
    rows: list[dict] = []
    for item in (payload or {}).get("data", []) or []:
        try:
            dd, mm, yyyy = str(item["date"]).split("-")
            iso = f"{yyyy}-{mm}-{dd}"
            nav = float(item["nav"])
        except Exception:
            continue
        if iso < since or nav <= 0:
            continue
        rows.append({
            "ticker": ticker, "price_date": iso,
            "close": f"{nav:.6f}", "adj_close": f"{nav:.6f}", "source": "amfi",
        })
    rows.sort(key=lambda r: r["price_date"])
    return rows


def yfinance_history_to_rows(hist, ticker: str, since: str = DEFAULT_SINCE) -> list[dict]:
    """Convert a yfinance OHLC dataframe to rows (uses Adj Close for returns)."""
    rows: list[dict] = []
    if hist is None or getattr(hist, "empty", True):
        return rows
    for idx, rec in hist.iterrows():
        try:
            d = idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10]
            close = float(rec["Close"])
            adj = float(rec["Adj Close"]) if "Adj Close" in hist.columns and rec["Adj Close"] == rec["Adj Close"] else close
        except Exception:
            continue
        if d < since or close <= 0:
            continue
        if adj <= 0 or adj != adj:
            adj = close
        rows.append({
            "ticker": ticker, "price_date": d,
            "close": f"{close:.6f}", "adj_close": f"{adj:.6f}", "source": "yfinance",
        })
    rows.sort(key=lambda r: r["price_date"])
    # de-duplicate dates (keep last)
    dedup: dict[str, dict] = {}
    for r in rows:
        dedup[r["price_date"]] = r
    return [dedup[d] for d in sorted(dedup)]


# ---------------------------------------------------------------------------
# fetchers
# ---------------------------------------------------------------------------
def fetch_yf_history(ticker: str, since: str = DEFAULT_SINCE, exchange: str = "NSE") -> list[dict]:
    import yfinance as yf

    special = SPECIAL_SYMBOLS.get(ticker.upper())
    if special:
        candidates = [special]
    else:
        raw = ticker if ticker.upper().endswith((".NS", ".BO")) else ticker.upper()
        sym = yahoo_symbol(raw, exchange)
        candidates = [sym]
        if exchange.upper() == "NSE" and sym.endswith(".NS"):
            candidates.append(sym[:-3] + ".BO")
    for c in candidates:
        try:
            hist = yf.Ticker(c).history(start=since, interval="1d", auto_adjust=False)
            rows = yfinance_history_to_rows(hist, ticker, since)
            if rows:
                return rows
        except Exception:
            continue
        time.sleep(0.2)
    return []


def fetch_amfi_history(ticker: str, since: str = DEFAULT_SINCE) -> list[dict]:
    import requests

    code = ticker.split(":", 1)[1].strip()
    r = requests.get(MFAPI_URL.format(code=code), timeout=30)
    r.raise_for_status()
    return parse_mfapi_history(r.json(), ticker, since)


def fetch_rate_history(since: str = DEFAULT_SINCE) -> list[dict]:
    import requests

    r = requests.get(FRED_URL, timeout=30)
    r.raise_for_status()
    return parse_fred_csv(r.text, RATE_INDEX, since)


def fetch_all_history(tickers: list[str], since: str = DEFAULT_SINCE, exchange: str = "NSE",
                      include_special: bool = True, sleep_s: float = 0.3) -> tuple[dict[str, list[dict]], list[str]]:
    """Fetch history for every ticker. Returns ({ticker: rows}, missing_tickers)."""
    out: dict[str, list[dict]] = {}
    missing: list[str] = []
    todo = [t.strip() for t in tickers if t and t.strip()]
    if include_special:
        if "NIFTY50" not in [t.upper() for t in todo]:
            todo.append("NIFTY50")
        if RATE_INDEX not in [t.upper() for t in todo]:
            todo.append(RATE_INDEX)

    for t in todo:
        tu = t.upper()
        try:
            if tu == RATE_INDEX:
                rows = fetch_rate_history(since)
            elif tu.startswith("AMFI:"):
                rows = fetch_amfi_history(tu, since)
            else:
                rows = fetch_yf_history(t, since, exchange)
        except Exception as e:
            print(f"[backfill] {t}: fetch failed: {e}", file=sys.stderr)
            rows = []
        if rows:
            out[tu] = rows
        else:
            missing.append(tu)
        time.sleep(sleep_s)
    return out, missing


# ---------------------------------------------------------------------------
# persistence
# ---------------------------------------------------------------------------
def fetch_tickers_from_supabase(url: str, key: str) -> list[str]:
    import requests

    try:
        r = requests.get(f"{url}/rest/v1/securities?select=ticker", headers=_headers(key), timeout=30)
        r.raise_for_status()
        return [row["ticker"] for row in r.json() if row.get("ticker")]
    except Exception:
        return []


def _upsert_batches(url: str, key: str, service_key: str | None, rows: list[dict],
                    batch_size: int = 1000) -> int:
    import requests

    written = 0
    for i in range(0, len(rows), batch_size):
        batch = rows[i:i + batch_size]
        if service_key:
            r = requests.post(
                f"{url}/rest/v1/price_history?on_conflict=ticker,price_date",
                headers={**_headers(service_key), "Prefer": "resolution=merge-duplicates,return=minimal"},
                json=batch, timeout=60,
            )
        else:
            r = requests.post(f"{url}/rest/v1/rpc/upsert_price_history", headers=_headers(key),
                              json={"rows": batch}, timeout=90)
            if r.status_code == 404:
                raise RuntimeError(
                    "upsert_price_history RPC not found — run supabase/schema_phase2.sql in the "
                    "Supabase SQL Editor (or set SUPABASE_SERVICE_ROLE_KEY)."
                )
        if r.status_code >= 400:
            raise RuntimeError(f"write failed ({r.status_code}): {r.text[:300]}")
        if service_key:
            written += len(batch)
        else:
            try:
                written += int(r.json() or 0)
            except Exception:
                written += len(batch)
    return written


def refresh_latest_prices(url: str, key: str, service_key: str | None,
                          history: dict[str, list[dict]]) -> int:
    """Keep the Phase 1 `prices` table in sync with the latest bar of each non-special ticker."""
    import requests

    rows = []
    for ticker, series in history.items():
        if ticker in ("NIFTY50", RATE_INDEX) or not series:
            continue
        last = series[-1]
        rows.append({"ticker": ticker, "price_date": last["price_date"],
                     "close": last["close"], "source": last["source"]})
    if not rows:
        return 0
    if service_key:
        r = requests.post(
            f"{url}/rest/v1/prices?on_conflict=ticker,price_date",
            headers={**_headers(service_key), "Prefer": "resolution=merge-duplicates,return=minimal"},
            json=rows, timeout=60,
        )
        r.raise_for_status()
        return len(rows)
    r = requests.post(f"{url}/rest/v1/rpc/upsert_prices", headers=_headers(key), json={"rows": rows}, timeout=60)
    if r.status_code == 404:
        print("[backfill] upsert_prices RPC missing — re-run supabase/schema_phase2.sql", file=sys.stderr)
        return 0
    r.raise_for_status()
    return int(r.json() or len(rows))


def save_local_csv(ticker: str, rows: list[dict], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", ticker)
    path = out_dir / f"{safe}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["ticker", "price_date", "close", "adj_close", "source"])
        w.writeheader()
        w.writerows(rows)
    return path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description="Mini Aladdin historical price backfill (Phase 2)")
    ap.add_argument("--tickers", default=None, help="comma-separated list (overrides Supabase securities)")
    ap.add_argument("--tickers-file", default=None)
    ap.add_argument("--since", default=DEFAULT_SINCE)
    ap.add_argument("--exchange", default="NSE")
    ap.add_argument("--dry-run", action="store_true", help="fetch only; save CSVs to data/history/")
    ap.add_argument("--out-dir", default=str(ROOT / "data" / "history"))
    ap.add_argument("--sleep", type=float, default=0.3)
    ap.add_argument("--no-special", action="store_true", help="skip NIFTY50 benchmark and IN10Y rate index")
    args = ap.parse_args()

    load_dotenv()
    url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    key = os.environ.get("SUPABASE_ANON_KEY", "")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or None

    if args.tickers:
        tickers = [t.strip() for t in args.tickers.split(",") if t.strip()]
    elif args.tickers_file:
        tickers = [t.strip() for t in Path(args.tickers_file).read_text(encoding="utf-8").splitlines() if t.strip()]
    elif url and key:
        tickers = fetch_tickers_from_supabase(url, key)
    else:
        tickers = []
    if not tickers:
        tf = ROOT / "tickers.txt"
        if tf.exists():
            tickers = [t.strip() for t in tf.read_text(encoding="utf-8").splitlines() if t.strip()]
        if tickers:
            print("[backfill] using tickers.txt", file=sys.stderr)

    if not args.dry_run and (not url or not key):
        print("SUPABASE_URL and SUPABASE_ANON_KEY required unless --dry-run (see .env.example)", file=sys.stderr)
        return 2

    history, missing = fetch_all_history(
        tickers, since=args.since, exchange=args.exchange,
        include_special=not args.no_special, sleep_s=args.sleep,
    )

    total_rows = 0
    if args.dry_run:
        out_dir = Path(args.out_dir)
        for t, rows in history.items():
            save_local_csv(t, rows, out_dir)
            total_rows += len(rows)
        written = 0
    else:
        all_rows = [r for t in sorted(history) for r in history[t]]
        total_rows = len(all_rows)
        written = _upsert_batches(url, key, service_key, all_rows)
        if history:
            refresh_latest_prices(url, key, service_key, history)

    summary = {
        "since": args.since,
        "dry_run": bool(args.dry_run),
        "tickers_requested": len(tickers),
        "series_fetched": len(history),
        "rows": total_rows,
        "rows_written": written,
        "missing": missing,
        "series": {
            t: {"rows": len(rows), "first": rows[0]["price_date"], "last": rows[-1]["price_date"], "source": rows[0]["source"]}
            for t, rows in history.items()
        },
    }
    print(json.dumps(summary, indent=2))
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
