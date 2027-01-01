# Mini Aladdin — Architecture (from scratch)

## 1. The one principle that makes it fool-proof
**One append-only, immutable event log is the single source of truth.**
Positions, P&L, cash, factor exposures are *projections* (derived views) of that log — never independently mutated. If any projection is wrong, replay the log and rebuild it. There is one writer. Nothing is created or destroyed inside the system except by an event. Corrections are new events, never edits.

## 2. Data-first IBOR (canonical model, before any platform)
Define the canonical position definition *independent* of the UI/API. A position is identified by: portfolio + security (golden-copy reference) + quantity + lot + state (trade-date / settled / projected). All modules use the same definition. This is Aladdin's "language of the portfolio".

## 3. Domain-driven bounded contexts (BlackRock's DDD, simplified)
Each domain owns its entities and publishes its own events. No domain reaches into another's tables.

| Domain | Owns | Publishes |
|---|---|---|
| Portfolio Services | Portfolio, Account | PortfolioCreated |
| Reference Data | Security golden copy (ticker, sector, currency, asset type) | SecurityRegistered |
| Trade Capture | Trade, lot | TradeBooked, TradeSettled |
| Pricing | Price observations (external facts) | PriceRecorded |
| Risk Analytics | (pure functions, no state) | — |
| Portfolio Analytics | Performance, rebalance targets | — |

Dependency rule: Portfolio Analytics depends on Trade Capture + Pricing, never the reverse. Risk depends on projections + prices only.

## 4. Write side vs Read side (CQRS + transactional outbox)
- **Write side (commands):** append a trade event. The event is written to the log *and* to an outbox row in the *same* transaction. Only after commit does the outbox publish. No event is ever lost or double-published (idempotent by event_id).
- **Read side (queries):** projections fold the log into current holdings, cash, and factor exposures. Projections are rebuildable; they can be cached and invalidated, never trusted blindly.

## 5. Tamper-evident, bitemporal log
Every event carries: monotonic `seq`, unique `event_id`, `valid_time` (trade date) and `recorded_time` (when booked), and a hash chain (`hash = hash(prev_hash || payload)`). An auditor can verify the chain by recomputing hashes. Corrections are new events linked to the prior one.

## 6. Fool-proofing rules (the defenses)
1. **Decimal money, never float.** All prices/quantities are `Decimal`.
2. **Idempotency everywhere.** Re-appending the same event_id is a no-op. Re-ingesting a price is a no-op. Consumers may run twice safely.
3. **No silent zeros.** Missing/stale price → explicit `STALE` flag, never a fabricated 0. The risk engine refuses to publish a "current" value built on stale prices.
4. **Quarantine, don't crash.** Bad input (unknown ticker, bad date, duplicate lot) goes to a quarantine table with the reason — the valid events still land.
5. **Single writer.** Only the ledger appends. Projections only read. This dissolves all sync problems.
6. **Snapshots + replay.** Periodic snapshots accelerate rebuild; replay is always possible from the log alone.
7. **Versioned schema.** Every event carries `schema_version`. Migrations are additive; old events stay readable.

## 7. Risk engine (Aladdin's killer feature, tiered)
A pure function over projections + price history — no side effects, deterministic, testable.
- **Tier 1 (POC):** equity beta (OLS vs benchmark), sector weights, currency weights, specific (idiosyncratic) residual.
- Portfolio variance decomposition:
  `σp² = βp²·σM² + Σ xs²·σs² + Σ wi²·σe,i²`
  where βp = Σ wi·βi, xs = total weight in sector s.
- **Tier 2 (next):** value/momentum, rates (duration proxy for bonds), credit, country.
- Stress: apply a shock (e.g. beta -10%, USD -5%) and recompute — the engine re-runs on the same log, so stress never mutates history.

## 8. Evolution path (no premature microservices)
Modular monolith first → services when a domain needs independent scaling. The log, canonical model, and domain boundaries stay identical throughout. This mirrors BlackRock's layered → services migration.

## 9. Stack (POC)
Python 3.13 · SQLite (single-file, portable — Postgres later, same schema) · FastAPI · Docker. MIT license.

## 10. Phase 2 — Risk analytics service
**Deployment shape.** Next.js dashboard (Vercel) → FastAPI risk service (`services/risk_api`, Vercel Python function at `https://mini-aladdin-risk.vercel.app`) → Supabase Postgres via PostgREST with the caller's JWT, so RLS applies to every read. The risk service never holds a service-role key in production.

**Engine** (`services/risk_api/api/engine.py`): pure, deterministic, side-effect free, numpy + stdlib only (`statistics.NormalDist` for z-scores) so it fits a lightweight serverless function.
- Inputs: positions `[{ticker, quantity, price}]`, `price_history` (adjusted closes; benchmark `NIFTY50` = `^NSEI`, rate index `IN10Y` = FRED `INDIRLTLT01STM` monthly India 10Y yield), securities metadata (`sector`, `asset_type`, `mod_duration`, `rate_beta`), config (`app_settings.key='risk'`), scenarios (`risk_scenarios`).
- Returns: simple daily returns on the NIFTY 50 trading calendar; forward-fill gaps ≤ `max_ffill` (3) days only; tickers with < `min_obs` (60) returns are excluded from statistical metrics and flagged in `coverage`/`warnings` (never fabricated zeros).
- Metrics: annualized return/volatility (√252), cumulative return, Sharpe and Sortino (risk-free rate from settings, default 6.5%), OLS beta vs Nifty + R².
- VaR: historical = empirical quantile of daily returns (direct overlapping h-day windows for 10-day when ≥ max(20, min_obs/2) exist, else √h scaling); parametric = `z(c) × σ_d × √h` from the covariance matrix (complete cases when enough, else pairwise covariance projected to PSD). Positive loss convention in ₹ and %.
- Correlation: pairwise Pearson over overlapping returns with `min_pair_obs` (30) threshold; `null` when insufficient.
- Stress tests are data (`risk_scenarios`), not code:
  - `market_shock`: per-holding impact = beta × index shock (Nifty −20%), assumed beta fallback (1.0 equity / 0.0 debt) flagged.
  - `historical_replay`: replays Feb–Mar 2020 daily moves on current weights using actual returns where available, beta × benchmark return for missing history; outputs equity curve, benchmark curve, max drawdown, per-holding returns + data source.
  - `rate_shock`: +100 bps parallel — bonds via `-mod_duration × Δy`, else manual `rate_beta`, else monthly regression of asset returns on changes in the 10Y yield (≥18 months); unavailable → 0 with warning.

**Caching & audit.** `risk_snapshots` stores the full result keyed by `(portfolio_id, holdings_hash, price_date, engine_version)`; `holdings_hash` covers positions, prices, lookback, config, scenario definitions and engine version. `force: true` recomputes and upserts. Snapshots are user-private via RLS.

**Ingestion.** `backfill_history.py` pulls daily adjusted history (yfinance for NSE/BSE, mfapi.in for `AMFI:<code>` funds, FRED for `IN10Y`) and upserts in batches through the `security definer` RPC `upsert_price_history` (publishable key only). `sync_prices.py` appends the latest bar to `price_history` daily.

**Migrations.** `supabase/schema_phase2.sql` is idempotent and additive; it also includes the `upsert_prices` RPC and switches the `holdings` view to `security_invoker = true` so it honours the underlying RLS.

## Data flow
```
Ingest (CSV / manual) ──▶ Validate ──▶ Ledger (append-only, hash-chained)
                                        │
                          Projections (holdings, cash, P&L)
                                        │                    Price history (yfinance/AMFI/FRED)
                                        ▼                              │
                          Risk Engine (pure, deterministic) ◀──────────┘
                                │  (holdings + history + settings + scenarios)
                                ▼
                 Risk API (FastAPI, JWT + RLS) ──▶ risk_snapshots cache
                                │
                                ▼
                          UI (Risk tab)
Prices (external facts) ──▶ Ledger (PriceRecorded, never mutate positions)
```
