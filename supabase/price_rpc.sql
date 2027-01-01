-- Daily price job write access for the Phase 1 POC.
-- Run once in Supabase SQL Editor (after schema.sql).
-- Grants a narrow RPC that only inserts/updates daily closes into prices,
-- callable with the publishable/anon key. (For production, switch to a
-- service_role key held in a backend secret and drop this RPC.)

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
    insert into public.prices (ticker, price_date, close, source, fetched_at)
    values (
      upper(r->>'ticker'),
      coalesce((r->>'price_date')::date, current_date),
      (r->>'close')::numeric,
      coalesce(r->>'source', 'yfinance'),
      now()
    )
    on conflict (ticker, price_date) do update
      set close = excluded.close,
          source = excluded.source,
          fetched_at = now();
    n := n + 1;
  end loop;
  return n;
end;
$$;

grant execute on function public.upsert_prices(jsonb) to anon, authenticated;
