"""Daily price sync job — fetch NSE/BSE + AMFI prices and upsert them into Supabase.

Run daily (cron / Task Scheduler / GitHub Actions):
    python -m mini_aladdin.sync_prices

Env (.env in repo root or real env vars):
    SUPABASE_URL, SUPABASE_ANON_KEY
    SUPABASE_SERVICE_ROLE_KEY (optional; if set, writes directly to /rest/v1/prices;
                               otherwise calls the upsert_prices RPC from
                               supabase/price_rpc.sql with the anon key)

Rules:
- Idempotent upsert by (ticker, price_date).
- Missing tickers are reported, never fabricated.
- One bad ticker never aborts the run.
"""
from __future__ import annotations
import argparse, json, os, sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from .prices import fetch_yfinance_prices, fetch_amfi_navs

ROOT = Path(__file__).resolve().parents[2]


def load_dotenv(path: Path | None = None) -> None:
    p = path or (ROOT / ".env")
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _headers(key: str) -> dict:
    return {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def fetch_tickers_from_supabase(url: str, key: str) -> list[str]:
    import requests
    r = requests.get(f"{url}/rest/v1/securities?select=ticker", headers=_headers(key), timeout=30)
    r.raise_for_status()
    return [row["ticker"] for row in r.json() if row.get("ticker")]


def fetch_prices(tickers: list[str]) -> tuple[dict[str, Decimal], list[str]]:
    """Equity/ETF tickers via yfinance; 'AMFI:<code>' tickers via AMFI NAV file."""
    prices: dict[str, Decimal] = {}
    missing: list[str] = []

    yf_tickers = [t for t in tickers if not t.upper().startswith("AMFI:")]
    if yf_tickers:
        prices.update(fetch_yfinance_prices(yf_tickers))
        missing += [t for t in yf_tickers if t not in prices]

    mf = [t for t in tickers if t.upper().startswith("AMFI:")]
    if mf:
        try:
            navs = fetch_amfi_navs()
            for t in mf:
                code = t.split(":", 1)[1].strip()
                if code in navs:
                    prices[t] = navs[code]
                else:
                    missing.append(t)
        except Exception as e:  # network/parse failure -> report, don't crash
            print(f"AMFI fetch failed: {e}", file=sys.stderr)
            missing += mf
    return prices, missing


def upsert_to_supabase(url: str, key: str, service_key: str | None,
                       prices: dict[str, Decimal], price_date: str, source: str) -> int:
    import requests
    rows = [{"ticker": t, "price_date": price_date, "close": str(p), "source": source}
            for t, p in prices.items()]
    if not rows:
        return 0
    if service_key:
        r = requests.post(
            f"{url}/rest/v1/prices?on_conflict=ticker,price_date",
            headers={**_headers(service_key), "Prefer": "resolution=merge-duplicates,return=minimal"},
            json=rows, timeout=30,
        )
        r.raise_for_status()
        return len(rows)
    # Fallback: security-definer RPC callable with the publishable key
    r = requests.post(f"{url}/rest/v1/rpc/upsert_prices", headers=_headers(key),
                      json={"rows": rows}, timeout=30)
    if r.status_code == 404:
        raise RuntimeError("upsert_prices RPC not found — run supabase/price_rpc.sql in the SQL Editor "
                           "or set SUPABASE_SERVICE_ROLE_KEY.")
    r.raise_for_status()
    return int(r.json() or len(rows))


def upsert_history_to_supabase(url: str, key: str, service_key: str | None,
                               prices: dict[str, Decimal], price_date: str, source: str) -> int:
    """Append today's bar to price_history for risk analytics (best effort).

    The dedicated backfill job fills adjusted history; this keeps the series
    growing daily. If the Phase 2 schema/RPC isn't applied yet, return 0 with a
    warning instead of failing the price sync.
    """
    import requests
    rows = [{"ticker": t, "price_date": price_date, "close": str(p), "adj_close": str(p), "source": source}
            for t, p in prices.items()]
    if not rows:
        return 0
    try:
        if service_key:
            r = requests.post(
                f"{url}/rest/v1/price_history?on_conflict=ticker,price_date",
                headers={**_headers(service_key), "Prefer": "resolution=merge-duplicates,return=minimal"},
                json=rows, timeout=30,
            )
            r.raise_for_status()
            return len(rows)
        r = requests.post(f"{url}/rest/v1/rpc/upsert_price_history", headers=_headers(key),
                          json={"rows": rows}, timeout=30)
        if r.status_code == 404:
            print("[sync] price_history RPC missing — run supabase/schema_phase2.sql", file=sys.stderr)
            return 0
        r.raise_for_status()
        return int(r.json() or len(rows))
    except Exception as e:
        print(f"[sync] history append failed (prices still written): {e}", file=sys.stderr)
        return 0


def clean_prices(prices: dict[str, Decimal]) -> tuple[dict[str, Decimal], list[str]]:
    """Drop non-finite or non-positive closes (holiday bars yield NaN).

    Postgres numeric accepts NaN silently, so an unfiltered NaN would poison
    every 'latest price' read until the next good sync overwrote it.
    """
    bad = sorted(t for t, p in prices.items() if not p.is_finite() or p <= 0)
    return {t: p for t, p in prices.items() if t not in bad}, bad


def main() -> int:
    ap = argparse.ArgumentParser(description="Mini Aladdin daily price sync -> Supabase")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--tickers-file", default=None)
    ap.add_argument("--date", default=date.today().isoformat())
    ap.add_argument("--no-history", action="store_true", help="skip appending to price_history")
    args = ap.parse_args()

    load_dotenv()
    url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    key = os.environ.get("SUPABASE_ANON_KEY", "")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or None
    if not url or not key:
        print("SUPABASE_URL and SUPABASE_ANON_KEY required (see .env.example)", file=sys.stderr)
        return 2

    if args.tickers_file:
        tickers = [t.strip() for t in Path(args.tickers_file).read_text().splitlines() if t.strip()]
    else:
        tickers = fetch_tickers_from_supabase(url, key)
    if not tickers:
        print("No tickers in securities table; falling back to tickers.txt", file=sys.stderr)
        tickers = [t.strip() for t in (ROOT / "tickers.txt").read_text().splitlines() if t.strip()]

    prices, missing = fetch_prices(tickers)
    prices, dropped = clean_prices(prices)
    missing += dropped
    source = "amfi" if all(t.upper().startswith("AMFI:") for t in prices) and prices else "yfinance"
    written = 0
    history_written = 0
    if not args.dry_run and prices:
        written = upsert_to_supabase(url, key, service_key, prices, args.date, source)
        if not args.no_history:
            history_written = upsert_history_to_supabase(url, key, service_key, prices, args.date, source)

    print(json.dumps({
        "date": args.date, "tickers": len(tickers), "fetched": len(prices),
        "written": written, "history_written": history_written, "missing": missing,
        "prices": {t: float(p) for t, p in prices.items()},
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
