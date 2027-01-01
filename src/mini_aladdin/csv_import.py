"""CSV import with validation — bad rows go to quarantine, good rows land.

Accepted columns (flexible header names):
  date, ticker, type (BUY/SELL/DIVIDEND/DEPOSIT/WITHDRAWAL/FEE/SPLIT/BONUS),
  quantity, price, fees, amount, currency

Fool-proof rules:
- Decimal money, never float.
- Dates must be ISO (YYYY-MM-DD) or DD-MM-YYYY; otherwise quarantined.
- Unknown tickers, bad types, negative/zero quantities on BUY/SELL -> quarantined.
- One bad row never aborts the import.
"""
from __future__ import annotations
import csv, io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

VALID_TYPES = {"BUY", "SELL", "DIVIDEND", "DEPOSIT", "WITHDRAWAL", "FEE", "SPLIT", "BONUS"}
HEADER_ALIASES = {
    "date": {"date", "trade_date", "txn_date", "transaction date"},
    "ticker": {"ticker", "symbol", "scrip", "instrument", "isin"},
    "type": {"type", "txn_type", "transaction_type", "side", "action"},
    "quantity": {"quantity", "qty", "units", "shares"},
    "price": {"price", "rate", "nav", "unit_price"},
    "fees": {"fees", "fee", "charges", "brokerage"},
    "amount": {"amount", "value", "net_amount"},
    "currency": {"currency", "ccy"},
}


def _parse_date(raw: str) -> date:
    raw = raw.strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unparseable date: {raw!r}")


def _canonical_headers(fieldnames: list[str]) -> dict[str, str]:
    """Map canonical field -> actual CSV header (case-insensitive)."""
    out = {}
    for canon, aliases in HEADER_ALIASES.items():
        for actual in fieldnames or []:
            if actual and actual.strip().lower() in aliases:
                out[canon] = actual
                break
    return out


def import_csv(text: str, known_tickers: set[str] | None = None) -> dict:
    """Parse and validate CSV text.

    Returns {"valid": [txn...], "quarantined": [{"row": n, "reason": ..., "data": {...}}]}.
    """
    valid: list[dict] = []
    quarantined: list[dict] = []
    reader = csv.DictReader(io.StringIO(text))
    mapping = _canonical_headers(reader.fieldnames or [])
    if "date" not in mapping or "ticker" not in mapping or "type" not in mapping:
        return {"valid": [], "quarantined": [{"row": 0, "reason": "missing required columns (date, ticker, type)", "data": {}}]}

    for i, row in enumerate(reader, start=2):
        raw = {k: (v or "").strip() for k, v in row.items()}
        def get(canon: str) -> str:
            return raw.get(mapping.get(canon, ""), "").strip()

        try:
            d = _parse_date(get("date"))
            ticker = get("ticker").upper()
            if not ticker:
                raise ValueError("empty ticker")
            if known_tickers is not None and ticker not in known_tickers:
                raise ValueError(f"unknown ticker: {ticker}")
            t = get("type").upper()
            if t not in VALID_TYPES:
                raise ValueError(f"invalid type: {t}")
            qty = Decimal(get("quantity") or "0")
            price = Decimal(get("price") or "0")
            fees = Decimal(get("fees") or "0")
            amount = Decimal(get("amount")) if get("amount") else None
            if t in ("BUY", "SELL") and qty <= 0:
                raise ValueError("quantity must be > 0 for BUY/SELL")
            if t in ("SPLIT", "BONUS") and qty <= 0:
                raise ValueError("ratio (quantity) must be > 0 for SPLIT/BONUS")
            if t in ("BUY", "SELL") and price < 0:
                raise ValueError("price must be >= 0")
            if t in ("SPLIT", "BONUS"):
                price = Decimal("0")
            valid.append({
                "trade_date": d,
                "ticker": ticker,
                "txn_type": t,
                "quantity": qty,
                "price": price,
                "fees": fees,
                "amount": amount,
                "currency": get("currency") or "INR",
            })
        except (ValueError, InvalidOperation) as e:
            quarantined.append({"row": i, "reason": str(e), "data": raw})
    return {"valid": valid, "quarantined": quarantined}
