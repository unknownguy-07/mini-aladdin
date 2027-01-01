-- Global markets data: daily OHLCV for world indices + macro series.
-- Idempotent; safe to re-run.

create table if not exists public.global_prices (
  ticker          text        not null,
  market          text        not null,
  date            date        not null,
  open            numeric,
  high            numeric,
  low             numeric,
  close           numeric,
  adj_close       numeric,
  volume          bigint,
  close_time_ist  timestamptz,
  source          text        not null default 'yfinance',
  fetched_at      timestamptz not null default now(),
  primary key (ticker, date)
);

create table if not exists public.global_quality_reports (
  id              bigint generated always as identity primary key,
  run_at          timestamptz not null default now(),
  job             text        not null,
  ok              boolean     not null,
  rows_upserted   integer     not null default 0,
  failed_tickers  jsonb       not null default '[]'::jsonb,
  flags           jsonb       not null default '[]'::jsonb,
  report          text
);

alter table public.global_prices enable row level security;
alter table public.global_quality_reports enable row level security;

drop policy if exists global_prices_read on public.global_prices;
create policy global_prices_read on public.global_prices
  for select using (true);

drop policy if exists global_quality_read on public.global_quality_reports;
create policy global_quality_read on public.global_quality_reports
  for select using (true);

-- Upsert helper (security definer so the publishable key can write).
create or replace function public.upsert_global_prices(p_rows jsonb)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare
  n integer := 0;
  r jsonb;
begin
  for r in select * from jsonb_array_elements(p_rows) loop
    insert into public.global_prices
      (ticker, market, date, open, high, low, close, adj_close, volume,
       close_time_ist, source, fetched_at)
    values
      (r->>'ticker', r->>'market', (r->>'date')::date,
       nullif(r->>'open', '')::numeric, nullif(r->>'high', '')::numeric,
       nullif(r->>'low', '')::numeric, nullif(r->>'close', '')::numeric,
       nullif(r->>'adj_close', '')::numeric,
       nullif(r->>'volume', '')::bigint,
       nullif(r->>'close_time_ist', '')::timestamptz,
       coalesce(nullif(r->>'source', ''), 'yfinance'),
       coalesce(nullif(r->>'fetched_at', '')::timestamptz, now()))
    on conflict (ticker, date) do update set
      market          = excluded.market,
      open            = excluded.open,
      high            = excluded.high,
      low             = excluded.low,
      close           = excluded.close,
      adj_close       = excluded.adj_close,
      volume          = excluded.volume,
      close_time_ist  = excluded.close_time_ist,
      source          = excluded.source,
      fetched_at      = excluded.fetched_at;
    n := n + 1;
  end loop;
  return n;
end;
$$;

create or replace function public.upsert_quality_report(p jsonb)
returns bigint
language plpgsql
security definer
set search_path = public
as $$
declare
  v_id bigint;
begin
  insert into public.global_quality_reports
    (job, ok, rows_upserted, failed_tickers, flags, report)
  values
    (p->>'job', coalesce((p->>'ok')::boolean, false),
     coalesce((p->>'rows_upserted')::integer, 0),
     coalesce(p->'failed_tickers', '[]'::jsonb),
     coalesce(p->'flags', '[]'::jsonb),
     p->>'report')
  returning id into v_id;
  return v_id;
end;
$$;

grant execute on function public.upsert_global_prices(jsonb) to anon, authenticated;
grant execute on function public.upsert_quality_report(jsonb) to anon, authenticated;

-- Daily log returns per ticker (no forward-fill: holidays stay NULL).
create or replace view public.market_returns as
select ticker, market, date,
       ln(close / lag(close) over (partition by ticker order by date)) as log_return
from public.global_prices
where close is not null and close > 0;

-- Per-ticker lagged returns (US(t-1) style features).
create or replace view public.market_returns_lagged as
select ticker, market, date, log_return,
       lag(log_return) over (partition by ticker order by date) as log_return_lag1
from public.market_returns;

-- Cross-market alignment: each India trading day carries the previous-day
-- returns of the US / VIX / macro series that closed before India opened.
-- Lateral joins pick the latest row STRICTLY before the India date, so a
-- market holiday never forward-fills - the join simply finds the prior session.
create or replace view public.market_cross_aligned as
select i.ticker, i.market, i.date, i.log_return,
       u.log_return as us_prev_return,
       x.log_return as vix_prev_return,
       m.log_return as usdinr_prev_return
from public.market_returns i
left join lateral (
  select log_return from public.market_returns u
  where u.ticker = '^GSPC' and u.date < i.date
  order by u.date desc limit 1
) u on true
left join lateral (
  select log_return from public.market_returns x
  where x.ticker = '^VIX' and x.date < i.date
  order by x.date desc limit 1
) x on true
left join lateral (
  select log_return from public.market_returns m
  where m.ticker = 'USDINR=X' and m.date < i.date
  order by m.date desc limit 1
) m on true;