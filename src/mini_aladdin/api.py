"""FastAPI layer for Mini Aladdin Phase 1 (local SQLite store, Supabase-ready schema).

Endpoints:
  GET  /health
  GET  /securities
  POST /portfolios/{pid}/import-csv     (text/csv body)
  GET  /portfolios/{pid}/summary        (?as_of=YYYY-MM-DD)
  GET  /portfolios/{pid}/holdings
  POST /portfolios/{pid}/transactions   (manual entry)
  PUT  /prices/{ticker}                 ({price, date})
"""
from __future__ import annotations
import os, sqlite3
from datetime import date, datetime
from decimal import Decimal

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

from .analytics import summarize
from .csv_import import import_csv

DB_PATH = os.environ.get("MINI_ALADDIN_DB", "mini_aladdin.db")
app = FastAPI(title="Mini Aladdin API", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

SCHEMA = """
CREATE TABLE IF NOT EXISTS securities (ticker TEXT PRIMARY KEY, name TEXT, sector TEXT, currency TEXT DEFAULT 'INR', asset_type TEXT DEFAULT 'stock');
CREATE TABLE IF NOT EXISTS transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, portfolio_id TEXT, trade_date TEXT, ticker TEXT, txn_type TEXT, quantity TEXT, price TEXT, fees TEXT, amount TEXT, currency TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS prices (ticker TEXT, price_date TEXT, close TEXT, source TEXT, fetched_at TEXT, PRIMARY KEY (ticker, price_date));
CREATE TABLE IF NOT EXISTS quarantine (id INTEGER PRIMARY KEY AUTOINCREMENT, portfolio_id TEXT, reason TEXT, raw_row TEXT, created_at TEXT);
"""


def conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    c.commit()
    return c


def seed_demo(c):
    """Seed a tiny demo portfolio + securities once, so the dashboard has data."""
    if c.execute("SELECT COUNT(*) FROM securities").fetchone()[0]:
        return
    c.executemany("INSERT INTO securities VALUES(?,?,?,?,?)", [
        ("RELIANCE", "Reliance Industries", "Energy", "INR", "stock"),
        ("TCS", "Tata Consultancy Services", "IT", "INR", "stock"),
        ("HDFCBANK", "HDFC Bank", "Financials", "INR", "stock"),
        ("NIFTYBEES", "Nippon India ETF Nifty 50", "ETF", "INR", "etf"),
    ])
    txns = [
        ("demo", "2026-01-05", "RELIANCE", "BUY", "10", "2500", "10", None, "INR", "demo"),
        ("demo", "2026-01-06", "TCS", "BUY", "5", "3500", "10", None, "INR", "demo"),
        ("demo", "2026-01-10", "HDFCBANK", "BUY", "20", "1600", "10", None, "INR", "demo"),
        ("demo", "2026-02-01", "NIFTYBEES", "BUY", "100", "250", "5", None, "INR", "demo"),
        ("demo", "2026-03-15", "RELIANCE", "SELL", "2", "2700", "10", None, "INR", "demo"),
        ("demo", "2026-04-01", "TCS", "DIVIDEND", "0", "0", "0", "300", "INR", "demo"),
    ]
    c.executemany("INSERT INTO transactions(portfolio_id,trade_date,ticker,txn_type,quantity,price,fees,amount,currency,source) VALUES(?,?,?,?,?,?,?,?,?,?)", txns)
    px = [
        ("RELIANCE", "2026-06-01", "2710"), ("TCS", "2026-06-01", "3890"),
        ("HDFCBANK", "2026-06-01", "1710"), ("NIFTYBEES", "2026-06-01", "268"),
    ]
    c.executemany("INSERT INTO prices(ticker,price_date,close,source,fetched_at) VALUES(?,?,?,?,?)",
                  [(t, d, p, "demo", "2026-06-01T18:00:00") for t, d, p in px])
    c.commit()


@app.on_event("startup")
def _startup():
    c = conn()
    seed_demo(c)
    c.close()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/securities")
def securities():
    c = conn()
    rows = [dict(r) for r in c.execute("SELECT * FROM securities")]
    c.close()
    return rows


def _load_portfolio(c, pid: str):
    txns = [dict(r) for r in c.execute("SELECT * FROM transactions WHERE portfolio_id=?", (pid,))]
    secs = {r["ticker"]: dict(r) for r in c.execute("SELECT * FROM securities")}
    prices = {}
    for r in c.execute("SELECT ticker, price_date, close FROM prices ORDER BY price_date"):
        prices[r["ticker"]] = Decimal(r["close"])  # latest wins
    return txns, secs, prices


@app.get("/portfolios/{pid}/summary")
def portfolio_summary(pid: str, as_of: str | None = None):
    c = conn()
    txns, secs, prices = _load_portfolio(c, pid)
    c.close()
    if not txns:
        raise HTTPException(404, "portfolio not found or empty")
    for t in txns:
        t["trade_date"] = date.fromisoformat(t["trade_date"])
        for k in ("quantity", "price", "fees", "amount"):
            t[k] = Decimal(t[k]) if t[k] is not None else None
    return summarize(txns, prices, secs, date.fromisoformat(as_of) if as_of else date.today())


@app.post("/portfolios/{pid}/import-csv")
async def import_csv_endpoint(pid: str, request: Request):
    text = (await request.body()).decode("utf-8-sig")
    c = conn()
    known = {r["ticker"] for r in c.execute("SELECT ticker FROM securities")}
    result = import_csv(text, known_tickers=known)
    for t in result["valid"]:
        c.execute(
            "INSERT INTO transactions(portfolio_id,trade_date,ticker,txn_type,quantity,price,fees,amount,currency,source) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (pid, t["trade_date"].isoformat(), t["ticker"], t["txn_type"], str(t["quantity"]), str(t["price"]),
             str(t["fees"]), str(t["amount"]) if t["amount"] is not None else None, t["currency"], "csv"),
        )
    for q in result["quarantined"]:
        c.execute("INSERT INTO quarantine(portfolio_id,reason,raw_row,created_at) VALUES(?,?,?,?)",
                  (pid, q["reason"], str(q["data"]), datetime.utcnow().isoformat()))
    c.commit()
    c.close()
    return {"imported": len(result["valid"]), "quarantined": result["quarantined"]}


@app.post("/portfolios/{pid}/transactions")
async def add_transaction(pid: str, request: Request):
    body = await request.json()
    required = ("trade_date", "ticker", "txn_type")
    for r in required:
        if r not in body:
            raise HTTPException(400, f"missing {r}")
    c = conn()
    c.execute(
        "INSERT INTO transactions(portfolio_id,trade_date,ticker,txn_type,quantity,price,fees,amount,currency,source) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (pid, body["trade_date"], body["ticker"].upper(), body["txn_type"].upper(), str(body.get("quantity", 0)),
         str(body.get("price", 0)), str(body.get("fees", 0)), str(body.get("amount")) if body.get("amount") is not None else None,
         body.get("currency", "INR"), "manual"),
    )
    c.commit()
    c.close()
    return {"ok": True}


@app.put("/prices/{ticker}")
async def put_price(ticker: str, request: Request):
    body = await request.json()
    d = body.get("date", date.today().isoformat())
    c = conn()
    c.execute(
        "INSERT INTO prices(ticker,price_date,close,source,fetched_at) VALUES(?,?,?,?,?) "
        "ON CONFLICT(ticker,price_date) DO UPDATE SET close=excluded.close, source=excluded.source, fetched_at=excluded.fetched_at",
        (ticker.upper(), d, str(body["price"]), body.get("source", "manual"), datetime.utcnow().isoformat()),
    )
    c.commit()
    c.close()
    return {"ok": True}
