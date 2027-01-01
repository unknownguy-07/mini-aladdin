"""Mini Aladdin — Phase 2 Risk API (FastAPI).

Stateless service: verifies the caller's Supabase session token, reads only
what that user is allowed to see (RLS), computes risk with the pure engine,
caches the result in risk_snapshots, and returns JSON.

Endpoints:
  GET  /health                 -> service status
  POST /risk {portfolio_id}    -> full risk analytics for one portfolio
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import httpx  # noqa: E402
from fastapi import FastAPI, Header, HTTPException  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from engine import DEFAULT_CONFIG, DEFAULT_SCENARIOS, ENGINE_VERSION, compute_risk  # noqa: E402
from history_fetch import ensure_history  # noqa: E402

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "")
DEFAULT_ORIGINS = "https://mini-aladdin-amber.vercel.app,http://localhost:3000,http://127.0.0.1:3000"
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", DEFAULT_ORIGINS).split(",") if o.strip()]
PAGE_SIZE = 1000
MAX_PAGES = 30

app = FastAPI(title="Mini Aladdin Risk API", version=ENGINE_VERSION)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["authorization", "content-type", "apikey", "x-client-info"],
)


class StripApiPrefixMiddleware:
    """Vercel serves Python functions under /api/index; strip that prefix so
    the normal FastAPI routes (/health, /risk) work in production and locally."""

    PREFIX = "/api/index"

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope.get("type") in ("http", "websocket"):
            path = scope.get("path") or "/"
            if path == self.PREFIX or path.startswith(self.PREFIX + "/"):
                new_path = path[len(self.PREFIX):] or "/"
                scope = dict(scope)
                scope["path"] = new_path
                if scope.get("raw_path"):
                    scope["raw_path"] = new_path.encode("latin-1")
        await self.inner(scope, receive, send)


app.add_middleware(StripApiPrefixMiddleware)


class RiskRequest(BaseModel):
    portfolio_id: str | None = None
    lookback_days: int | None = None
    force: bool = False


def _cfg_or_503() -> tuple[str, str]:
    if not SUPABASE_URL or not SUPABASE_ANON_KEY:
        raise HTTPException(503, "Risk API is not configured (SUPABASE_URL / SUPABASE_ANON_KEY missing).")
    return SUPABASE_URL, SUPABASE_ANON_KEY


def _schema_error(table: str) -> HTTPException:
    return HTTPException(
        409,
        f"Phase 2 schema not found (missing table '{table}'). Run supabase/schema_phase2.sql in the "
        "Supabase SQL Editor, then retry.",
    )


def _auth(client: httpx.Client, authorization: str | None) -> tuple[str, dict[str, Any]]:
    url, key = _cfg_or_503()
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Missing session token.")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(401, "Missing session token.")
    try:
        r = client.get(
            f"{url}/auth/v1/user",
            headers={"apikey": key, "Authorization": f"Bearer {token}"},
            timeout=15,
        )
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Could not reach Supabase auth: {e}")
    if r.status_code != 200:
        raise HTTPException(401, "Session is invalid or expired — sign in again.")
    user = r.json()
    if not isinstance(user, dict) or not user.get("id"):
        raise HTTPException(401, "Session is invalid or expired — sign in again.")
    return token, user


def _client(token: str) -> httpx.Client:
    url, key = _cfg_or_503()
    return httpx.Client(
        base_url=f"{url}/rest/v1",
        headers={"apikey": key, "Authorization": f"Bearer {token}", "Accept": "application/json"},
        timeout=30,
    )


def _get_all(client: httpx.Client, table: str, params: list[tuple[str, str]] | dict[str, str],
             allow_missing: bool = False) -> list[dict[str, Any]]:
    """GET with Range pagination so >1000-row tables are never silently truncated."""
    out: list[dict[str, Any]] = []
    for page in range(MAX_PAGES):
        start = page * PAGE_SIZE
        headers = {
            "Range-Unit": "items",
            "Range": f"{start}-{start + PAGE_SIZE - 1}",
        }
        try:
            r = client.get(f"/{table}", params=params, headers=headers)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Could not reach database: {e}")
        if r.status_code == 404:
            if allow_missing:
                return []
            raise _schema_error(table)
        if r.status_code >= 400:
            raise HTTPException(502, f"Database query failed on {table}: {r.text[:200]}")
        chunk = r.json()
        if not isinstance(chunk, list):
            break
        out.extend(chunk)
        if len(chunk) < PAGE_SIZE:
            break
    return out


def _and_range(start: str | None, end: str | None) -> str | None:
    parts = []
    if start:
        parts.append(f"price_date.gte.{start}")
    if end:
        parts.append(f"price_date.lte.{end}")
    if not parts:
        return None
    return "(" + ",".join(parts) + ")"


def _add_history(client: httpx.Client, hist: dict[str, dict[str, float]], ticker: str,
                 start: str | None = None, end: str | None = None) -> None:
    params: list[tuple[str, str]] = [
        ("select", "price_date,close,adj_close"),
        ("ticker", f"eq.{ticker}"),
        ("order", "price_date.asc"),
    ]
    rng = _and_range(start, end)
    if rng:
        params.append(("and", rng))
    rows = _get_all(client, "price_history", params)
    bucket = hist.setdefault(ticker, {})
    for row in rows:
        d = str(row.get("price_date") or "")[:10]
        raw = row.get("adj_close")
        if raw is None:
            raw = row.get("close")
        try:
            v = float(raw)
        except (TypeError, ValueError):
            continue
        if d and v > 0:
            bucket[d] = v


def _latest_price(client: httpx.Client, ticker: str) -> float | None:
    rows = _get_all(client, "prices", [
        ("select", "price_date,close"),
        ("ticker", f"eq.{ticker}"),
        ("order", "price_date.desc"),
        ("limit", "1"),
    ])
    if not rows:
        return None
    try:
        return float(rows[0]["close"])
    except (TypeError, ValueError, KeyError):
        return None


def _txn_order(t: dict) -> tuple[str, int]:
    """Chronological order; same-day SPLIT/BONUS apply before trades (ex-date basis).

    Matches analytics.py `_ledger_order` and analytics.ts buildHoldings sorting.
    """
    d = str(t.get("trade_date") or "")[:10]
    return (d, 0 if str(t.get("txn_type") or "").upper() in ("SPLIT", "BONUS") else 1)


def _holdings_from_txns(txns: list[dict]) -> dict[str, float]:
    """Fold transactions into per-ticker quantities.

    SPLIT/BONUS: `quantity` is the ratio applied to existing units (2 = 1:2
    split or 1:1 bonus). Units multiply; total cost is unchanged (the engine
    only needs quantities). Only positive net holdings are returned.
    """
    qty: dict[str, float] = {}
    for t in sorted(txns, key=_txn_order):
        ticker = str(t.get("ticker") or "").upper().strip()
        if not ticker:
            continue
        typ = str(t.get("txn_type") or "").upper()
        try:
            q = float(t.get("quantity") or 0)
        except (TypeError, ValueError):
            q = 0.0
        if typ in ("SPLIT", "BONUS"):
            if q > 0:
                qty[ticker] = qty.get(ticker, 0.0) * q
        elif typ == "BUY":
            qty[ticker] = qty.get(ticker, 0.0) + q
        elif typ == "SELL":
            qty[ticker] = qty.get(ticker, 0.0) - q
    return {t: q for t, q in qty.items() if q > 1e-12}


def _compute_portfolio_risk(client: httpx.Client, token: str, user_id: str,
                            portfolio_id: str, lookback_override: int | None,
                            force: bool) -> dict[str, Any]:
    # 1. portfolio ownership
    ports = _get_all(client, "portfolios", [
        ("select", "id,name,user_id"), ("id", f"eq.{portfolio_id}"), ("limit", "1"),
    ])
    if not ports:
        raise HTTPException(404, "Portfolio not found.")
    if ports[0].get("user_id") != user_id:
        raise HTTPException(403, "You do not have access to this portfolio.")
    portfolio_name = ports[0].get("name") or "Portfolio"

    # 2. holdings from the ledger (transactions)
    txns = _get_all(client, "transactions", [
        ("select", "ticker,txn_type,quantity,trade_date"), ("portfolio_id", f"eq.{portfolio_id}"),
        ("order", "trade_date.asc"),
    ])
    holdings = _holdings_from_txns(txns)
    if not holdings:
        raise HTTPException(422, "No holdings to analyse — add a BUY transaction first.")

    # 3. securities metadata
    sec_rows = _get_all(client, "securities", [("select", "ticker,name,sector,asset_type,mod_duration,rate_beta")])
    securities = {str(r["ticker"]).upper(): r for r in sec_rows if r.get("ticker")}
    for t in holdings:
        securities.setdefault(t, {"ticker": t, "asset_type": "stock"})

    # 4. risk settings + scenarios (fallbacks keep the API usable pre-migration)
    cfg = dict(DEFAULT_CONFIG)
    try:
        rows = _get_all(client, "app_settings", [("select", "value"), ("key", "eq.risk")])
        if rows and isinstance(rows[0].get("value"), dict):
            cfg.update(rows[0]["value"])
    except HTTPException as e:
        if e.status_code != 409:
            raise
    if lookback_override is not None:
        cfg["lookback_days"] = max(30, min(int(lookback_override), 1500))
    benchmark = str(cfg.get("benchmark") or "NIFTY50").upper()
    rate_index = str(cfg.get("rate_index") or "IN10Y").upper()

    scenarios = DEFAULT_SCENARIOS
    try:
        rows = _get_all(client, "risk_scenarios", [
            ("select", "id,name,description,type,params,display_order"),
            ("enabled", "eq.true"), ("order", "display_order.asc"),
        ])
        if rows:
            scenarios = rows
    except HTTPException as e:
        if e.status_code != 409:
            raise

    # 4b. lazy auto-backfill: fetch history for any holding / benchmark / rate
    #     index that lacks a usable series, so newly added tickers work without
    #     a developer-run backfill command. Failures degrade gracefully.
    auto_fetched: list[str] = []
    auto_failed: list[str] = []
    for t in sorted(set(holdings) | {benchmark, rate_index}):
        status, _rows = ensure_history(client, t)
        if status == "fetched":
            auto_fetched.append(t)
        elif status == "failed":
            auto_failed.append(t)

    # 5. latest prices (prices table) — fall back to history if missing
    positions = []
    for ticker, q in sorted(holdings.items()):
        price = _latest_price(client, ticker)
        positions.append({"ticker": ticker, "quantity": q, "price": price})

    # 6. price history: recent window, replay windows, rate series
    hist: dict[str, dict[str, float]] = {}
    lookback = int(cfg["lookback_days"])
    today = dt.date.today()
    since_recent = (today - dt.timedelta(days=lookback * 2 + 60)).isoformat()
    hist_tickers = set(holdings) | {benchmark}
    for t in sorted(hist_tickers):
        _add_history(client, hist, t, start=since_recent)
    _add_history(client, hist, rate_index, start="2015-01-01")

    for sc in scenarios:
        if sc.get("type") != "historical_replay":
            continue
        params = sc.get("params") or {}
        start = str(params.get("start") or "2020-02-01")
        end = str(params.get("end") or "2020-03-31")
        # include buffer before start so the first day's return can be computed
        start_buf = (dt.date.fromisoformat(start) - dt.timedelta(days=20)).isoformat()
        replay_bench = str(params.get("benchmark") or benchmark).upper()
        for t in sorted(set(holdings) | {replay_bench}):
            _add_history(client, hist, t, start=start_buf, end=end)

    if not hist.get(benchmark):
        # still let the engine degrade gracefully; note it in warnings

        pass

    # replace None latest prices using history (engine also does this, but keeps response tidy)
    for p in positions:
        if p["price"] is None and hist.get(p["ticker"]):
            p["price"] = list(hist[p["ticker"]].values())[-1]

    # 7. cache lookup
    price_date = None
    for series in hist.values():
        if series:
            m = max(series)
            price_date = m if price_date is None or m > price_date else price_date
    cache_payload = {
        "positions": sorted(
            [[p["ticker"], round(float(p["quantity"]), 8), None if p["price"] is None else round(float(p["price"]), 4)]
             for p in positions]
        ),
        "lookback_days": lookback,
        "benchmark": benchmark,
        "rate_index": rate_index,
        "scenarios": [[s.get("id"), s.get("type"), s.get("params")] for s in scenarios],
        "engine_version": ENGINE_VERSION,
        "config": {k: cfg.get(k) for k in ("risk_free_rate", "min_obs", "max_ffill", "confidence_levels", "horizons")},
    }
    holdings_hash = hashlib.sha256(
        json.dumps(cache_payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:32]

    if not force and price_date:
        try:
            snaps = _get_all(client, "risk_snapshots", [
                ("select", "result,created_at"),
                ("portfolio_id", f"eq.{portfolio_id}"),
                ("holdings_hash", f"eq.{holdings_hash}"),
                ("price_date", f"eq.{price_date}"),
                ("engine_version", f"eq.{ENGINE_VERSION}"),
                ("limit", "1"),
            ])
            if snaps:
                cached = dict(snaps[0]["result"])
                cached["cached"] = True
                cached["computed_at"] = snaps[0].get("created_at")
                cached["portfolio_id"] = portfolio_id
                cached["portfolio_name"] = portfolio_name
                return cached
        except HTTPException as e:
            if e.status_code != 409:
                raise

    # 8. compute
    try:
        result = compute_risk(
            positions=positions,
            price_history=hist,
            securities=securities,
            config=cfg,
            scenarios=scenarios,
        )
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception as e:  # never leak a raw stack trace to the browser
        raise HTTPException(500, f"Risk computation failed: {type(e).__name__}: {e}")

    result["portfolio_id"] = portfolio_id
    result["portfolio_name"] = portfolio_name
    result["cached"] = False
    result["computed_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    result["data_freshness"] = {"latest_price_date": price_date}
    if auto_fetched:
        result["warnings"] = list(result.get("warnings") or []) + [
            "Price history auto-loaded for: " + ", ".join(auto_fetched) + "."
        ]
    if auto_failed:
        result["warnings"] = list(result.get("warnings") or []) + [
            "No public price history found for: " + ", ".join(auto_failed)
            + ". These holdings may be excluded from statistical metrics."
        ]

    # 9. cache write (best effort; never fail the response because caching failed)
    try:
        payload = {
            "portfolio_id": portfolio_id,
            "user_id": user_id,
            "as_of": result.get("as_of"),
            "holdings_hash": holdings_hash,
            "price_date": price_date,
            "engine_version": ENGINE_VERSION,
            "result": result,
        }
        r = client.post(
            "/risk_snapshots",
            params={"on_conflict": "portfolio_id,holdings_hash,price_date,engine_version"},
            headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
            json=payload,
            timeout=20,
        )
        if r.status_code >= 400:
            result["warnings"] = list(result.get("warnings") or []) + [
                f"Result cache not saved ({r.status_code})."
            ]
    except Exception:
        result["warnings"] = list(result.get("warnings") or []) + ["Result cache not saved."]

    return result


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "mini-aladdin-risk",
        "engine_version": ENGINE_VERSION,
        "supabase_configured": bool(SUPABASE_URL and SUPABASE_ANON_KEY),
        "allowed_origins": ALLOWED_ORIGINS,
        "time": dt.datetime.now(dt.timezone.utc).isoformat(),
    }


@app.get("/")
def root() -> dict[str, Any]:
    return health()


@app.post("/risk")
def risk(body: RiskRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    if not body.portfolio_id:
        raise HTTPException(400, "portfolio_id is required.")
    with httpx.Client(timeout=30) as auth_client:
        token, user = _auth(auth_client, authorization)
    with _client(token) as client:
        return _compute_portfolio_risk(
            client, token, str(user["id"]), body.portfolio_id,
            body.lookback_days, bool(body.force),
        )
