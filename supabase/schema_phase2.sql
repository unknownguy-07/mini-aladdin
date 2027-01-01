-- Mini Aladdin — Phase 2: Risk analytics schema
-- Run ONCE in Supabase SQL Editor (after schema.sql + seed.sql).
-- Safe to re-run: every statement is idempotent.

create extension if not exists pgcrypto;

-- ---------------------------------------------------------------------------
-- 1. Reference data additions
-- ---------------------------------------------------------------------------
alter table securities add column if not exists mod_duration numeric(10,4) not null default 0;
alter table securities add column if not exists rate_beta numeric(10,6); -- null => estimated by engine

-- ---------------------------------------------------------------------------
-- 2. Historical prices (adjusted close) + benchmark + rate index series
--    NIFTY50 = benchmark index; IN10Y = India 10Y G-sec yield (monthly, %)
-- ---------------------------------------------------------------------------
create table if not exists price_history (
  ticker      text not null,
  price_date  date not null,
  close       numeric(20,8) not null,
  adj_close   numeric(20,8),
  source      text not null default 'yfinance',
  fetched_at  timestamptz not null default now(),
  primary key (ticker, price_date)
);
create index if not exists idx_price_history_date on price_history (price_date);
create index if not exists idx_price_history_ticker on price_history (ticker, price_date desc);

-- ---------------------------------------------------------------------------
-- 3. Risk result cache / audit trail (one row per holdings+price+engine hash)
-- ---------------------------------------------------------------------------
create table if not exists risk_snapshots (
  id            uuid primary key default gen_random_uuid(),
  portfolio_id  uuid not null references portfolios(id) on delete cascade,
  user_id       uuid not null references auth.users(id) on delete cascade,
  as_of         date,
  holdings_hash text not null,
  price_date    date,
  engine_version text not null,
  result        jsonb not null,
  created_at    timestamptz not null default now()
);
create unique index if not exists idx_risk_snapshots_key
  on risk_snapshots (portfolio_id, holdings_hash, price_date, engine_version);

-- ---------------------------------------------------------------------------
-- 4. Stress scenarios (data, not code)
-- ---------------------------------------------------------------------------
create table if not exists risk_scenarios (
  id            text primary key,
  name          text not null,
  description   text,
  type          text not null check (type in ('market_shock','historical_replay','rate_shock')),
  params        jsonb not null default '{}'::jsonb,
  display_order int not null default 0,
  enabled       boolean not null default true
);

insert into risk_scenarios (id, name, description, type, params, display_order) values
  ('nifty_down_20', 'Nifty falls 20%',
   'Instant market shock: every holding moves by its beta times a 20% Nifty decline.',
   'market_shock', '{"shock_pct": -0.20, "benchmark": "NIFTY50"}'::jsonb, 1),
  ('march_2020', 'Replay March 2020',
   'What the current portfolio would have done through the Covid crash (Feb–Mar 2020): actual daily prices where available, beta-based estimates otherwise.',
   'historical_replay', '{"start": "2020-02-01", "end": "2020-03-31", "benchmark": "NIFTY50"}'::jsonb, 2),
  ('rates_up_1', 'Interest rates rise 1%',
   'Parallel +100 bps shock: bonds marked down by modified duration, equities by their estimated sensitivity to the 10Y yield.',
   'rate_shock', '{"shock_bps": 100}'::jsonb, 3)
on conflict (id) do update
  set name = excluded.name, description = excluded.description, type = excluded.type,
      params = excluded.params, display_order = excluded.display_order, enabled = excluded.enabled;

-- ---------------------------------------------------------------------------
-- 5. Risk settings
-- ---------------------------------------------------------------------------
create table if not exists app_settings (
  key        text primary key,
  value      jsonb not null,
  updated_at timestamptz not null default now()
);

insert into app_settings (key, value) values
  ('risk', '{
     "lookback_days": 252,
     "risk_free_rate": 0.065,
     "trading_days": 252,
     "min_obs": 60,
     "min_pair_obs": 30,
     "max_ffill": 3,
     "confidence_levels": [0.95, 0.99],
     "horizons": [1, 10],
     "benchmark": "NIFTY50",
     "rate_index": "IN10Y",
     "default_beta": 1.0
   }'::jsonb)
on conflict (key) do nothing;

-- ---------------------------------------------------------------------------
-- 6. RLS + grants
-- ---------------------------------------------------------------------------
alter table price_history   enable row level security;
alter table risk_scenarios  enable row level security;
alter table app_settings    enable row level security;
alter table risk_snapshots  enable row level security;

-- market data and settings are shared read-only for all signed-in/anon users
drop policy if exists "read price_history" on price_history;
create policy "read price_history" on price_history for select using (true);

drop policy if exists "read risk_scenarios" on risk_scenarios;
create policy "read risk_scenarios" on risk_scenarios for select using (true);

drop policy if exists "read app_settings" on app_settings;
create policy "read app_settings" on app_settings for select using (true);

-- risk snapshots are private to their owner
drop policy if exists "own risk_snapshots" on risk_snapshots;
create policy "own risk_snapshots" on risk_snapshots
  for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

grant select on public.price_history, public.risk_scenarios, public.app_settings to anon, authenticated;
grant select, insert, update on public.risk_snapshots to authenticated;

-- Fix Phase 1 view: make it honor RLS of the underlying transactions table
alter view public.holdings set (security_invoker = true);

-- ---------------------------------------------------------------------------
-- 7. RPCs for the price/backfill jobs (narrow write access with publishable key)
-- ---------------------------------------------------------------------------
create or replace function public.upsert_prices(rows jsonb)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare
  n integer := 0;
  r jsonb;
begin
  if rows is null or jsonb_typeof(rows) <> 'array' then
    raise exception 'rows must be a JSON array';
  end if;
  for r in select * from jsonb_array_elements(rows)
  loop
    if coalesce(r->>'ticker', '') = '' or coalesce(r->>'close', '') = '' then
      continue;
    end if;
    begin
      insert into public.prices (ticker, price_date, close, source, fetched_at)
      values (
        upper(r->>'ticker'),
        coalesce(nullif(r->>'price_date','')::date, current_date),
        (r->>'close')::numeric,
        coalesce(r->>'source', 'yfinance'),
        now()
      )
      on conflict (ticker, price_date) do update
        set close = excluded.close, source = excluded.source, fetched_at = now();
      n := n + 1;
    exception when others then
      continue; -- one bad row never aborts the batch
    end;
  end loop;
  return n;
end;
$$;
grant execute on function public.upsert_prices(jsonb) to anon, authenticated;

create or replace function public.upsert_price_history(rows jsonb)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare
  n integer := 0;
  r jsonb;
  v_date date;
  v_close numeric;
  v_adj numeric;
begin
  if rows is null or jsonb_typeof(rows) <> 'array' then
    raise exception 'rows must be a JSON array';
  end if;
  for r in select * from jsonb_array_elements(rows)
  loop
    if coalesce(r->>'ticker', '') = '' or coalesce(r->>'price_date', '') = '' or coalesce(r->>'close', '') = '' then
      continue;
    end if;
    begin
      v_date := (r->>'price_date')::date;
      v_close := (r->>'close')::numeric;
      v_adj := nullif(r->>'adj_close', '')::numeric;
      insert into public.price_history (ticker, price_date, close, adj_close, source, fetched_at)
      values (upper(r->>'ticker'), v_date, v_close, coalesce(v_adj, v_close),
              coalesce(r->>'source', 'yfinance'), now())
      on conflict (ticker, price_date) do update
        set close = excluded.close, adj_close = excluded.adj_close,
            source = excluded.source, fetched_at = now();
      n := n + 1;
    exception when others then
      continue; -- bad row quarantined implicitly (skipped), valid rows land
    end;
  end loop;
  return n;
end;
$$;
grant execute on function public.upsert_price_history(jsonb) to anon, authenticated;
