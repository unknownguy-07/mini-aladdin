# Mini Aladdin

**Live demo:** https://mini-aladdin-amber.vercel.app

Open-source, from-scratch Aladdin: event-sourced IBOR + factor risk engine.

**The one idea:** one append-only, hash-chained event log is the single source of truth.
Positions, P&L, and factor exposures are projections (derived views) of that log — replay rebuilds them.

See `ARCHITECTURE.md` for the full design and `Mini-Aladdin-POC.docx` for the POC document.

## Phase 1 (Portfolio core) — what exists now
- **Supabase schema** — `supabase/schema.sql` (users via auth, portfolios, transactions, prices, securities, quarantine, holdings view, RLS)
- **XIRR** — `src/mini_aladdin/xirr.py` (money-weighted, Newton-Raphson + bisection fallback)
- **CSV import + validation** — `src/mini_aladdin/csv_import.py` (bad rows quarantined, never crash)
- **Price job** — `src/mini_aladdin/prices.py` (NSE/BSE via yfinance, AMFI NAVs, idempotent upsert)
- **Analytics** — `src/mini_aladdin/analytics.py` (value, P&L, allocation by sector/asset class, XIRR, stale-price flags)
- **API** — `src/mini_aladdin/api.py` (FastAPI, SQLite local store, demo portfolio seeded)
- **Dashboard** — `frontend/` (Next.js + Recharts: total value, P&L, XIRR, sector pie, position bars, holdings table)

## Phase 2 (Risk analytics) — what exists now
- **Risk engine** (`services/risk_api/api/engine.py`) — pure, deterministic, numpy-only: annualized volatility, beta vs Nifty 50 (OLS + R²), Sharpe, Sortino, historical + parametric VaR at 95%/99% (1-day and 10-day), pairwise correlation matrix, stress tests (Nifty −20%, March 2020 replay with equity curve + max drawdown, rates +1% via modified duration / estimated 10Y rate sensitivity).
- **Risk API** (`services/risk_api/`) — FastAPI on Vercel (`https://mini-aladdin-risk.vercel.app`): verifies the Supabase session, reads holdings/history under RLS, caches results in `risk_snapshots` keyed by holdings + price date + engine version.
- **History backfill** (`src/mini_aladdin/backfill_history.py`) — yfinance adjusted history for NSE/BSE, `AMFI:<code>` NAVs from mfapi.in, `NIFTY50` (`^NSEI`), `IN10Y` from FRED (`INDIRLTLT01STM`, monthly India 10Y yield); batched idempotent writes via `upsert_price_history` RPC. The daily price sync now also appends to `price_history`.
- **Schema** (`supabase/schema_phase2.sql`) — `price_history`, `risk_snapshots`, `risk_scenarios` (seeded), `app_settings` (seeded), `securities.mod_duration`/`rate_beta`, RLS, RPCs, and `holdings` view switched to `security_invoker`.
- **Risk tab** in the dashboard — stat tiles (volatility, beta, Sharpe, Sortino), VaR card, correlation heatmap, stress-test table + scenario details with March 2020 chart, coverage & warnings.
- **Data hygiene** — NIFTY 50 trading calendar, gaps forward-filled up to 3 days only, positions with <60 daily returns excluded and flagged (never fabricated zeros).
- **Golden tests** — `tests/golden/` fixture + independent pandas/scipy "spreadsheet" values compared against the engine (`tests/test_phase2_engine.py`).

## Supabase setup (one time)
Run these files in Supabase → SQL Editor, in order:
1. `supabase/schema.sql` — Phase 1 tables, holdings view, RLS
2. `supabase/seed.sql` — securities + starter prices
3. `supabase/schema_phase2.sql` — Phase 2 risk tables, seeds, RPCs, RLS fix (includes `upsert_prices`)

## Load history (one time, after Phase 2 SQL)
```powershell
cd C:\Users\Debashish Dey\opencode\aladdin
$env:PYTHONPATH="src"
& "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe" -m mini_aladdin.backfill_history
```
Fetches ~7 years of daily history for every ticker in `securities`, plus `NIFTY50` and `IN10Y`, writes them idempotently and refreshes latest `prices`. Use `--dry-run` to fetch to `data/history/` without writing, `--tickers RELIANCE,AMFI:120503` to limit.
Mutual funds must be registered in `securities` as `AMFI:<scheme code>` (e.g. `AMFI:120503`). Set `mod_duration` (years) on bond/debt securities so the rate shock uses duration; otherwise the engine estimates sensitivity from the holding's history vs the 10Y yield.

## Run locally
```powershell
# Dashboard (Supabase auth + data)
cd frontend
$env:Path = "C:\Program Files\nodejs;" + $env:Path
npm run dev   # http://localhost:3000  (set NEXT_PUBLIC_RISK_API_URL, see .env.local)

# Risk API locally
cd services\risk_api
$env:SUPABASE_URL="https://zobmlhvjruawwasqdjjk.supabase.co"
$env:SUPABASE_ANON_KEY="<publishable key>"
& "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe" -m uvicorn api.index:app --port 8000 --reload

# Tests (41 passing)
$env:PYTHONPATH="src"
& "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe" -m pytest tests -q

# Daily price sync -> Supabase (NSE/BSE via yfinance, AMFI via MF scheme codes)
$env:PYTHONPATH="src"
& "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe" -m mini_aladdin.sync_prices

# Register Windows daily task (weekdays 18:30)
powershell -ExecutionPolicy Bypass -File scripts\register_daily_prices.ps1
```

GitHub Actions schedule is in `.github/workflows/daily-prices.yml` (needs `SUPABASE_URL` + `SUPABASE_ANON_KEY` repo secrets).
Backend fallback API: `uvicorn mini_aladdin.api:app --port 8000` (SQLite demo).
Risk API production: `https://mini-aladdin-risk.vercel.app` (`/health`, `POST /risk` with `Authorization: Bearer <supabase access token>` and body `{"portfolio_id": "...", "lookback_days": 252, "force": false}`).

## Layout
```
ARCHITECTURE.md        # full design
Mini-Aladdin-POC.docx  # POC document (generated by make_poc_doc.py)
supabase/schema.sql    # Phase 1 Postgres/Supabase schema + RLS
supabase/schema_phase2.sql  # Phase 2 price history, risk cache, scenarios, settings, RPCs
src/mini_aladdin/
  domain.py, ledger.py, projections.py, risk.py   # core IBOR + factor risk
  xirr.py, csv_import.py, prices.py, analytics.py, api.py  # Phase 1
  sync_prices.py, backfill_history.py  # price ingestion + history backfill
services/risk_api/     # Phase 2 FastAPI risk service (engine + Vercel entrypoint)
frontend/              # Next.js dashboard
tests/                 # tests incl. golden spreadsheet comparisons (tests/golden/)
```
