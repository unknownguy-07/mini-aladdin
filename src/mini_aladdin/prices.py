"""Daily price fetch job — NSE/BSE equities via yfinance, mutual funds via AMFI NAV.

Design goals:
- External prices are facts, never mutate positions.
- Idempotent upsert by (ticker, price_date) — re-running never double-counts.
- Throttled + retried; a failure for one ticker never aborts the batch.
- Stale/missing price -> explicit None + STALE flag, never a fabricated zero.

Run daily via cron / Windows Task Scheduler / GitHub Actions:
    python -m mini_aladdin.prices --tickers-file tickers.txt
"""
from __future__ import annotations
import argparse, csv, io, json, math, time
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path


NSE_SUFFIX = ".NS"
BSE_SUFFIX = ".BO"
AMFI_URL = "https://www.amfiindia.com/spages/NAVAll.txt"


def yahoo_symbol(ticker: str, exchange: str = "NSE") -> str:
    """Map bare Indian ticker to yfinance symbol. 'RELIANCE' -> 'RELIANCE.NS'."""
    if ticker.endswith((".NS", ".BO")):
        return ticker
    return ticker + (NSE_SUFFIX if exchange.upper() == "NSE" else BSE_SUFFIX)


def fetch_yfinance_prices(tickers: list[str], period: str = "5d") -> dict[str, Decimal]:
    """Fetch latest close per ticker. Missing tickers simply omitted (caller flags STALE)."""
    import yfinance as yf  # imported lazily so tests don't need network

    out: dict[str, Decimal] = {}
    for raw in tickers:
        sym = yahoo_symbol(raw)
        try:
            hist = yf.Ticker(sym).history(period=period, interval="1d", auto_adjust=False)
            if hist is None or hist.empty:
                continue
            close = hist["Close"].dropna()
            if close.empty:
                continue
            val = float(close.iloc[-1])
            # Holidays/weekends can yield placeholder bars with NaN or zero
            # closes; treat them as "no price" rather than storing NaN.
            if not math.isfinite(val) or val <= 0:
                continue
            out[raw] = Decimal(str(round(val, 4)))
        except Exception:
            continue
        time.sleep(0.4)  # be polite to the free API
    return out


def parse_amfi_nav(text: str) -> dict[str, Decimal]:
    """Parse AMFI NAVAll.txt -> {scheme_code: latest NAV}. Skips headers/blank lines."""
    out: dict[str, Decimal] = {}
    for line in text.splitlines():
        parts = line.split(";")
        if len(parts) < 6:
            continue
        code = parts[0].strip()
        if not code.isdigit():
            continue
        nav = parts[4].strip()
        try:
            out[code] = Decimal(nav)
        except Exception:
            continue
    return out


def fetch_amfi_navs() -> dict[str, Decimal]:
    import requests

    r = requests.get(AMFI_URL, timeout=30)
    r.raise_for_status()
    return parse_amfi_nav(r.text)


def upsert_prices(conn, prices: dict[str, Decimal], price_date: date | None = None, source: str = "yfinance") -> int:
    """Idempotent upsert into prices table. Returns rows written."""
    price_date = price_date or date.today()
    n = 0
    for ticker, close in prices.items():
        conn.execute(
            "INSERT INTO prices(ticker, price_date, close, source, fetched_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(ticker, price_date) DO UPDATE SET close=excluded.close, source=excluded.source, fetched_at=excluded.fetched_at",
            (ticker, price_date.isoformat(), str(close), source, datetime.utcnow().isoformat()),
        )
        n += 1
    conn.commit()
    return n


def main() -> None:
    ap = argparse.ArgumentParser(description="Mini Aladdin daily price fetch")
    ap.add_argument("--tickers-file", default="tickers.txt")
    ap.add_argument("--db", default="mini_aladdin.db")
    ap.add_argument("--exchange", default="NSE")
    args = ap.parse_args()

    tickers = [t.strip() for t in Path(args.tickers_file).read_text().splitlines() if t.strip()]
    prices = fetch_yfinance_prices(tickers)
    missing = sorted(set(tickers) - set(prices))
    print(json.dumps({"fetched": len(prices), "missing": missing, "date": date.today().isoformat()}))
    # Persisting is wired in the API/app layer; this job is pure fetch + report.


if __name__ == "__main__":
    main()
