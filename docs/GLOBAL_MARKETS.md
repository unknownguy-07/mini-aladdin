# Global Markets Module — how world markets move India

`src/mini_aladdin/global_markets.py` fetches daily OHLCV for world indices and
macro series via **yfinance only** (no NSE/BSE/SGX scraping) and stores them in
Supabase. All analytics (returns, lag alignment, correlations, beta, gap
analysis) are pure functions, so the test suite needs no network.

## Why each ticker matters for India

| Symbol | Market | Label | Why it matters for India |
|---|---|---|---|
| `^NSEI` | IN | NIFTY 50 | The benchmark. Everything else is studied relative to it. |
| `^BSESN` | IN | SENSEX | Second Indian benchmark; cross-check for data errors. |
| `^NSEBANK` | IN | NIFTY Bank | Banking cluster leads/coincides with the broad market; sector stress signal. |
| `^INDIAVIX` | IN | India VIX | Implied volatility of NIFTY options — fear gauge; spikes precede/follow crashes. |
| `^GSPC` | US | S&P 500 | The overnight driver: US closes ~01:30 IST, before India opens next day. Its return is the main lagged feature for NIFTY. |
| `^IXIC` | US | Nasdaq Composite | Tech/risk appetite; drives FII flows into Indian tech (INFY, TCS). |
| `^DJI` | US | Dow Jones | Broad US sentiment proxy; used alongside S&P to separate tech vs. value moves. |
| `^VIX` | US | CBOE VIX | Global risk-off gauge. VIX spikes correlate with FII outflows and gap-down opens in India. |
| `^STI` | SG | Straits Times Index | Singapore is the closest Asian market to India's session (overlaps Indian afternoon); tests whether Asia contagion reaches India intra-day. |
| `^N225` | ASIA | Nikkei 225 | Japan opens before India; its morning print is an early read on Asian risk appetite for the Indian open. |
| `^HSI` | ASIA | Hang Seng | China/HK sentiment — a major driver of EM flows including India. |
| `USDINR=X` | MACRO | USD/INR | Rupee direction affects FII returns (currency hedge), import costs, and RBI intervention behaviour. |
| `BZ=F` | MACRO | Brent crude | India imports ~85% of its oil; crude moves feed inflation, cadols, and the rupee. |
| `^TNX` | MACRO | US 10Y yield (x10) | Global discount rate; rising yields pressure EM valuations and FII flows. |
| `DX-Y.NYB` | MACRO | US dollar index | Dollar strength is the single best macro driver of EM outflows including India. |
| `GIFT-NIFTY` | IN | GIFT Nifty | **Placeholder only** — not reliably available on yfinance (IFSC GIFT Nifty symbols come and go). The module logs a warning on every run and never invents rows. |

Add more tickers by editing `config/global_markets.json` — no code changes.

## Storage

Migration: `supabase/migrations/20270102100000_global_markets.sql`

- `global_prices` — PK `(ticker, date)`; upsert RPC `upsert_global_prices`
  (security definer, granted to `anon`) so re-runs never duplicate.
- `close_time_ist` — each market's local close converted to an IST instant, so
  cross-market alignment never needs to guess timezones (US DST handled by
  `zoneinfo`).
- `global_quality_reports` — one row per job run (ok/failed tickers/flags).
- Views:
  - `market_returns` — daily **log** returns per ticker. No forward-fill:
    holidays stay NULL.
  - `market_returns_lagged` — each ticker's return plus its own lag-1.
  - `market_cross_aligned` — for every India trading day, the most recent
    completed US / VIX / USDINR sessions strictly before it (lateral joins, so
    a US holiday simply falls back to the prior session — never a fabricated
    row).

## Jobs

```powershell
# one-time 10-year load
python -m mini_aladdin.global_markets --job backfill

# daily: last 5 days (catches late Yahoo corrections)
python -m mini_aladdin.global_markets --job daily

# write a quality report without fetching
python -m mini_aladdin.global_markets --job report
```

Env: `SUPABASE_URL`, `SUPABASE_ANON_KEY` (optional `SUPABASE_SERVICE_ROLE_KEY`).

Scheduling — **GitHub Actions only, not Vercel** (the risk API deliberately
carries no yfinance):

- `.github/workflows/global-markets.yml` runs `--job daily` at 01:30 UTC =
  **07:00 IST** on weekdays — after the US close, so the overnight session is
  final, and it catches late corrections.
- VPS alternative (equivalent):
  ```cron
  30 1 * * 1-5  cd /path/to/aladdin && PYTHONPATH=src python -m mini_aladdin.global_markets --job daily
  ```

Resilience: per-ticker retry with exponential backoff (3 attempts); one failed
ticker is logged in the report and never aborts the run.

## Analytics

- **Lag logic:** the US market closes ~01:30 IST, i.e. before India opens the
  next morning. So India(t) is compared with the latest US session strictly
  before t (`align_lag`, `beta_vs_lagged`, `market_cross_aligned`). No
  forward-fill across holidays.
- `rolling_corr` — 60/252-day rolling Pearson correlation of NIFTY 50 against
  each market, same-day and lagged.
- `beta_vs_lagged` — OLS beta of NIFTY 50 returns on previous-day S&P 500
  returns.
- `gap_analysis` — NIFTY open vs previous close, paired with the S&P 500
  return of the night before (the "overnight gap vs overnight move" study).

## Quality checks

- Daily moves beyond a **per-ticker** threshold are flagged for manual review
  (thresholds in the config: 6–8% for equity indices, 30% for VIX-type series,
  3% for USDINR — a flat 15% would flag India VIX every week and hide real
  errors).
- More than 5 calendar days missing between sessions is flagged
  (`long_gap`) — expect false positives around long Asian holidays (Japan
  Golden Week, China National Week); these are review flags, not errors.
- A short report is written to `global_quality_reports` and printed after
  every run.

## Known data caveats (verified live)

- **`BZ=F` / `CL=F` intermittently return empty** from Yahoo (observed
  2027-01-02). The module treats them as failed tickers, retries, logs, and
  continues — it never fabricates Brent prices. If Brent stays empty for days,
  swap the symbol in the config or add another source.
- Indices/FX/yields (`^INDIAVIX`, `USDINR=X`, `^TNX`, `DX-Y.NYB`) carry
  **volume = 0** on Yahoo; stored as NULL, not 0.
- **GIFT Nifty** is absent on yfinance (`GIFTNIFTY.NS` → empty): placeholder
  source + warning by design.

## Tests

`tests/test_global_markets.py` — offline only:

- upsert idempotency (stub RPC client; PK dedupes, no duplicates on re-run)
- lag alignment: India(t) ↔ US(t−1), including US holidays (no forward-fill)
- holiday handling in `log_returns`
- correlation and beta against hand-calculated values
- gap analysis alignment, row conversion (NaN drop, zero-volume → NULL),
  per-ticker isolation on fetch failure, config invariants.