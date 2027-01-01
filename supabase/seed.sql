-- Mini Aladdin seed data (run once in Supabase SQL Editor after schema.sql)
insert into securities (ticker, name, sector, country, currency, asset_type) values
  ('RELIANCE',  'Reliance Industries', 'Energy', 'IN', 'INR', 'stock'),
  ('TCS',       'Tata Consultancy Services', 'IT', 'IN', 'INR', 'stock'),
  ('HDFCBANK',  'HDFC Bank', 'Financials', 'IN', 'INR', 'stock'),
  ('INFY',      'Infosys', 'IT', 'IN', 'INR', 'stock'),
  ('ICICIBANK', 'ICICI Bank', 'Financials', 'IN', 'INR', 'stock'),
  ('NIFTYBEES', 'Nippon India ETF Nifty 50', 'ETF', 'IN', 'INR', 'etf')
on conflict (ticker) do nothing;

insert into prices (ticker, price_date, close, source) values
  ('RELIANCE',  '2026-12-31', 2710, 'seed'),
  ('TCS',       '2026-12-31', 3890, 'seed'),
  ('HDFCBANK',  '2026-12-31', 1710, 'seed'),
  ('INFY',      '2026-12-31', 1520, 'seed'),
  ('ICICIBANK', '2026-12-31', 1290, 'seed'),
  ('NIFTYBEES', '2026-12-31', 268,  'seed')
on conflict (ticker, price_date) do update set close = excluded.close;
