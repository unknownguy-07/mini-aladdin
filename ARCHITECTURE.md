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

## Data flow
```
Ingest (CSV / manual) ──▶ Validate ──▶ Ledger (append-only, hash-chained)
                                        │
                          Projections (holdings, cash, P&L)
                                        │
                          Risk Engine (pure, deterministic)
                                        │
                          API ──▶ UI
Prices (external facts) ──▶ Ledger (PriceRecorded, never mutate positions)
```
