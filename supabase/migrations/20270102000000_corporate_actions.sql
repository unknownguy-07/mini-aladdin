-- Mini Aladdin — corporate actions migration (SPLIT / BONUS)
-- Idempotent: safe to run more than once.
--
-- Semantics (must match src/mini_aladdin/analytics.py and frontend/lib/analytics.ts):
--   * txn_type SPLIT / BONUS — `quantity` is the ratio applied to EXISTING units
--     (2 = 1:2 split or 1:1 bonus, 1.5 = 1:2 bonus). price/fees are ignored (0).
--   * Units multiply; total cost is unchanged, so average cost per unit falls.
--   * Same-day corporate actions apply BEFORE trades (ex-date basis).
--   * No cash flow: SPLIT/BONUS never enter XIRR cash flows.

begin;

-- 1. Widen the txn_type check constraint.
alter table transactions drop constraint if exists transactions_txn_type_check;
alter table transactions
  add constraint transactions_txn_type_check
  check (txn_type in ('BUY','SELL','DIVIDEND','DEPOSIT','WITHDRAWAL','FEE','SPLIT','BONUS'));

-- 2. Rebuild the holdings view so SPLIT/BONUS ratios fold into quantity.
--    Each BUY/SELL row is scaled by the product of corporate-action ratios that
--    occurred AFTER it (window functions), which reproduces the sequential fold
--    used by the analytics engine.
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

commit;