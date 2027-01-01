"""Lazy historical price fetching for the risk API.

When a holding (or the benchmark / rate index) lacks usable price history,
fetch it on demand from public sources and persist via the
`upsert_price_history` RPC (security definer — safe to call with the user's JWT):

- NSE equities / ETFs / indices : Yahoo Finance chart JSON (plain httpx, no yfinance)
- Mutual funds (AMFI:<code>)    : mfapi.in full NAV history
- IN10Y (India 10Y yield)       : FRED INDIRLTLT01STM CSV

Parsing helpers are pure (unit-testable without network). Fetch failures never
raise into the request path — the engine degrades gracefully on missing data.
"""
from __future__ import annotations

import csv
import io
import re
import datetime as dt
from typing import Any

import httpx

DEFAULT_SINCE = "2019-01-01"
SPECIAL_SYMBOLS = {"NIFTY50": "^NSEI"}
RATE_INDEX = "IN10Y"
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=INDIRLTLT01STM"
MFAPI_URL = "https://api.mfapi.in/mf/{code}"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}


# ---------------------------------------------------------------------------
# pure parsers (unit-testable, no network)
# ---------------------------------------------------------------------------
def parse_yahoo_chart(payload: dict, ticker: str, since: str = DEFAULT_SINCE) -> list[dict]:
    """Convert a Yahoo v8 chart JSON response to price_history rows."""
    rows: list[dict] = []
    result = ((payload or {}).get("chart") or {}).get("result")
    if not result:
        return rows
    r0 = result[0] or {}
    timestamps = r0.get("timestamp") or []
    quote = ((r0.get("indicators") or {}).get("quote") or [{}])[0]
    adj = ((r0.get("indicators") or {}).get("adjclose") or [{}])[0]
    closes = quote.get("close") or []
    adjclose = adj.get("adjclose") or []
    dedup: dict[str, dict] = {}
    for i, ts in enumerate(timestamps):
        try:
            d = dt.datetime.fromtimestamp(int(ts), dt.timezone.utc).date().isoformat()
            close = float(closes[i]) if closes[i] is not None else 0.0
            a = float(adjclose[i]) if i < len(adjclose) and adjclose[i] is not None else close
        except (TypeError, ValueError, IndexError):
            continue
        if d < since or close <= 0:
            continue
        if a <= 0 or a != a:  # NaN or missing
            a = close
        dedup[d] = {
            "ticker": ticker, "price_date": d,
            "close": f"{close:.6f}", "adj_close": f"{a:.6f}", "source": "yfinance",
        }
    return [dedup[d] for d in sorted(dedup)]


def parse_mfapi(payload: dict, ticker: str, since: str = DEFAULT_SINCE) -> list[dict]:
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


# ---------------------------------------------------------------------------
# fetchers
# ---------------------------------------------------------------------------
def fetch_yahoo(http: httpx.Client, symbol: str, since: str = DEFAULT_SINCE) -> list[dict]:
    period2 = int(dt.datetime.now(dt.timezone.utc).timestamp())
    try:
        since_d = dt.date.fromisoformat(since)
    except ValueError:
        since_d = dt.date(2019, 1, 1)
    period1 = int(dt.datetime(since_d.year, since_d.month, since_d.day,
                              tzinfo=dt.timezone.utc).timestamp())
    r = http.get(
        YAHOO_CHART_URL.format(symbol=symbol),
        params={"period1": period1, "period2": period2, "interval": "1d", "events": "div,split"},
        headers=UA, timeout=20,
    )
    r.raise_for_status()
    return parse_yahoo_chart(r.json(), symbol, since)


def fetch_amfi(http: httpx.Client, code: str, since: str = DEFAULT_SINCE) -> list[dict]:
    r = http.get(MFAPI_URL.format(code=code), timeout=25)
    r.raise_for_status()
    return parse_mfapi(r.json(), f"AMFI:{code}", since)


def fetch_fred(http: httpx.Client, since: str = DEFAULT_SINCE) -> list[dict]:
    r = http.get(FRED_URL, timeout=25)
    r.raise_for_status()
    return parse_fred_csv(r.text, RATE_INDEX, since)


def fetch_history(http: httpx.Client, ticker: str, since: str = DEFAULT_SINCE) -> list[dict]:
    """Dispatch a ticker to the right source and return history rows (possibly empty)."""
    tu = ticker.upper().strip()
    if tu == RATE_INDEX:
        return fetch_fred(http, since)
    if tu.startswith("AMFI:"):
        code = tu.split(":", 1)[1].strip()
        return fetch_amfi(http, code, since) if code else []
    if tu in SPECIAL_SYMBOLS:
        return fetch_yahoo(http, SPECIAL_SYMBOLS[tu], since)
    if tu.endswith((".NS", ".BO")) or tu.startswith("^"):
        return fetch_yahoo(http, tu, since)
    return fetch_yahoo(http, tu + ".NS", since)


# ---------------------------------------------------------------------------
# persistence + orchestration
# ---------------------------------------------------------------------------
def upsert_history(client: httpx.Client, rows: list[dict], batch_size: int = 1000) -> int:
    """Write rows via the upsert_price_history RPC (user JWT; RLS-safe)."""
    written = 0
    for i in range(0, len(rows), batch_size):
        batch = rows[i:i + batch_size]
        r = client.post("/rpc/upsert_price_history", json={"rows": batch}, timeout=60)
        if r.status_code >= 400:
            raise RuntimeError(f"upsert_price_history failed ({r.status_code}): {r.text[:200]}")
        try:
            written += int(r.json() or 0)
        except Exception:
            written += len(batch)
    return written


def refresh_latest_price(client: httpx.Client, ticker: str, rows: list[dict]) -> None:
    """Keep the Phase 1 `prices` table current after a lazy backfill (best effort)."""
    if not rows or ticker.upper() in ("NIFTY50", RATE_INDEX):
        return
    last = rows[-1]
    try:
        client.post(
            "/rpc/upsert_prices",
            json={"rows": [{"ticker": ticker, "price_date": last["price_date"],
                            "close": last["close"], "source": last["source"]}]},
            timeout=20,
        )
    except Exception:
        pass


def ensure_history(client: httpx.Client, ticker: str,
                   min_rows: int = 60, max_age_days: int = 10,
                   since: str = DEFAULT_SINCE) -> tuple[str, int]:
    """Fetch + persist history for one ticker when coverage is insufficient.

    Returns (status, rows_written) where status is one of:
      ok       — existing coverage is sufficient, nothing fetched
      fetched  — history was fetched and written
      failed   — fetch or write failed (caller degrades gracefully)
    """
    count, latest = _coverage(client, ticker)
    today = dt.date.today()
    stale = True
    if latest:
        try:
            stale = dt.date.fromisoformat(latest) < today - dt.timedelta(days=max_age_days)
        except ValueError:
            stale = True
    if count >= min_rows and not stale:
        return "ok", 0
    try:
        with httpx.Client() as http:
            rows = fetch_history(http, ticker, since)
        if not rows:
            return "failed", 0
        written = upsert_history(client, rows)
        refresh_latest_price(client, ticker, rows)
        return ("fetched", written) if written else ("failed", 0)
    except Exception:
        return "failed", 0


def _coverage(client: httpx.Client, ticker: str) -> tuple[int, str | None]:
    """(row_count, latest_price_date) for a ticker in price_history."""
    try:
        r = client.get(
            "/price_history",
            params={"select": "price_date", "ticker": f"eq.{ticker}",
                    "order": "price_date.desc", "limit": "1"},
            headers={"Prefer": "count=exact"},
            timeout=20,
        )
        if r.status_code >= 400:
            return 0, None
        cr = r.headers.get("content-range", "")
        count = int(cr.split("/")[-1]) if "/" in cr else 0
        rows = r.json()
        latest = str(rows[0]["price_date"])[:10] if rows else None
        return count, latest
    except Exception:
        return 0, None