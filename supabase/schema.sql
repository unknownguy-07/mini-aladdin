-- Mini Aladdin — Supabase schema (Phase 1)
-- Run in Supabase SQL editor. RLS keeps every user to their own rows.

create extension if not exists "pgcrypto";

-- Reference data (golden copy) — shared, read-only for users
create table if not exists securities (
  ticker      text primary key,
  name        text not null,
  sector      text,
  country     text,
  currency    text default 'INR',
  asset_type  text check (asset_type in ('stock','mutual_fund','etf','bond','cash')),
  isin        text,
  updated_at  timestamptz default now()
);

-- User portfolios
create table if not exists portfolios (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references auth.users(id) on delete cascade,
  name        text not null default 'My Portfolio',
  base_currency text default 'INR',
  created_at  timestamptz default now()
);

-- Transactions (the ledger; append-only in spirit — corrections are new rows)
create table if not exists transactions (
  id          uuid primary key default gen_random_uuid(),
  portfolio_id uuid not null references portfolios(id) on delete cascade,
  user_id     uuid not null references auth.users(id) on delete cascade,
  trade_date  date not null,
  ticker      text not null,
  txn_type    text not null check (txn_type in ('BUY','SELL','DIVIDEND','DEPOSIT','WITHDRAWAL','FEE','SPLIT','BONUS')),
  quantity    numeric(20,8) default 0,
  price       numeric(20,8) default 0,
  fees        numeric(20,8) default 0,
  amount      numeric(20,8),            -- for cash events (dividend/deposit/withdrawal/fee)
  currency    text default 'INR',
  source      text default 'manual',    -- manual | csv | broker
  created_at  timestamptz default now()
);
create index if not exists idx_txn_portfolio on transactions(portfolio_id, trade_date);

-- Daily prices (external facts, never mutate transactions)
create table if not exists prices (
  ticker      text not null,
  price_date  date not null,
  close       numeric(20,8) not null,
  currency    text default 'INR',
  source      text not null default 'yfinance',   -- yfinance | amfi | manual
  fetched_at  timestamptz default now(),
  primary key (ticker, price_date)
);
create index if not exists idx_prices_ticker on prices(ticker, price_date desc);

-- Quarantine: bad ingest rows never crash the import
create table if not exists quarantine (
  id          bigint generated always as identity primary key,
  user_id     uuid references auth.users(id) on delete cascade,
  raw_row     jsonb not null,
  reason      text not null,
  created_at  timestamptz default now()
);

-- Materialized view: current holdings per portfolio (derived, rebuildable).
-- SPLIT / BONUS semantics: `quantity` holds the ratio applied to existing units
-- (2 = 1:2 split or 1:1 bonus). Units multiply; total cost is unchanged, so the
-- average cost per unit falls. Corporate actions apply before same-day trades.
-- Each BUY/SELL row's contribution to final quantity is scaled by the product of
-- all corporate-action ratios that occurred AFTER it (window functions below).
create or replace view holdings as
with ordered as (
  select
    portfolio_id, user_id, ticker, txn_type,
    coalesce(quantity, 0) as quantity,
    coalesce(price, 0) as price,
    coalesce(fees, 0) as fees,
    case when txn_type in ('SPLIT','BONUS')
         then greatest(coalesce(quantity, 0), 0)
         else 1::numeric end as ratio,
    row_number() over (
      partition by portfolio_id, ticker
      order by trade_date,
               case when txn_type in ('SPLIT','BONUS') then 0 else 1 end
    ) as rn
  from transactions
),
cumulative as (
  select o.*,
    sum(ln(greatest(ratio, 1e-12))) over (
      partition by portfolio_id, ticker order by rn
      rows between unbounded preceding and current row
    ) as ln_ratio_upto,
    sum(ln(greatest(ratio, 1e-12))) over (
      partition by portfolio_id, ticker
    ) as ln_ratio_total
  from ordered o
)
select
  portfolio_id,
  user_id,
  ticker,
  sum(case when txn_type = 'BUY' then quantity * exp(ln_ratio_total - ln_ratio_upto)
           when txn_type = 'SELL' then -quantity * exp(ln_ratio_total - ln_ratio_upto)
           else 0 end) as quantity,
  sum(case when txn_type = 'BUY' then quantity * price + coalesce(fees,0)
           else 0 end) as total_buy_cost,
  sum(case when txn_type = 'SELL' then quantity * price - coalesce(fees,0)
           else 0 end) as total_sell_proceeds
from cumulative
group by portfolio_id, user_id, ticker
having sum(case when txn_type = 'BUY' then quantity * exp(ln_ratio_total - ln_ratio_upto)
                when txn_type = 'SELL' then -quantity * exp(ln_ratio_total - ln_ratio_upto)
                else 0 end) <> 0;

-- RLS
alter table portfolios   enable row level security;
alter table transactions enable row level security;
alter table quarantine   enable row level security;
alter table prices       enable row level security;
alter table securities   enable row level security;

create policy "own portfolios" on portfolios
  for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

create policy "own transactions" on transactions
  for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

create policy "own quarantine" on quarantine
  for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

create policy "read prices"  on prices     for select using (true);
create policy "read securities" on securities for select using (true);
