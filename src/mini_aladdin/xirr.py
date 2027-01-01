"""XIRR — money-weighted annualized return over irregular cash flows.

Convention: cash out (buy/deposit) is negative, cash in (sell/dividend/withdrawal)
is positive. The final (or present) portfolio value is a positive cash flow on the
valuation date. Uses Newton-Raphson with a bisection fallback; deterministic.
"""
from __future__ import annotations
from datetime import date
from decimal import Decimal


def _days(d0: date, d: date) -> int:
    return (d - d0).days


def xnpv(rate: float, flows: list[tuple[date, float]]) -> float:
    if not flows:
        return 0.0
    d0 = min(d for d, _ in flows)
    return sum(cf / ((1.0 + rate) ** (_days(d0, d) / 365.0)) for d, cf in flows)


def xirr(flows: list[tuple[date, float]], guess: float = 0.1, tol: float = 1e-9, max_iter: int = 100) -> float | None:
    """Return annualized XIRR as a float, or None if it cannot be found.

    Requires at least one negative and one positive flow, and >= 2 distinct dates.
    """
    if len(flows) < 2:
        return None
    if not any(cf < 0 for _, cf in flows) or not any(cf > 0 for _, cf in flows):
        return None
    if len({d for d, _ in flows}) < 2:
        return None

    rate = guess
    for _ in range(max_iter):
        try:
            f = xnpv(rate, flows)
            h = 1e-6
            df = (xnpv(rate + h, flows) - xnpv(rate - h, flows)) / (2 * h)
            if abs(f) < tol:
                return rate
            if df == 0:
                break
            new_rate = rate - f / df
            if new_rate <= -0.999999:
                break
            rate = new_rate
        except (OverflowError, ZeroDivisionError):
            break

    # Bisection fallback over a wide bracket
    lo, hi = -0.99, 10.0
    try:
        flo, fhi = xnpv(lo, flows), xnpv(hi, flows)
        if flo * fhi > 0:
            return None
        for _ in range(200):
            mid = (lo + hi) / 2
            fmid = xnpv(mid, flows)
            if abs(fmid) < tol:
                return mid
            if flo * fmid <= 0:
                hi, fhi = mid, fmid
            else:
                lo, flo = mid, fmid
        return (lo + hi) / 2
    except (OverflowError, ZeroDivisionError):
        return None


def flows_from_transactions(transactions: list[dict], final_value: float, as_of: date) -> list[tuple[date, float]]:
    """Build XIRR cash flows from transactions + terminal value.

    BUY / FEE: negative. SELL / DIVIDEND / WITHDRAWAL: positive. DEPOSIT: negative.
    SPLIT / BONUS: zero cash flow — a corporate action moves no money, it only
    changes the unit count (and the unit count never enters the cash-flow math).
    """
    flows: list[tuple[date, float]] = []
    for tx in transactions:
        d = tx["trade_date"]
        if isinstance(d, str):
            d = date.fromisoformat(d)
        t = tx["txn_type"].upper()
        qty = Decimal(str(tx.get("quantity") or 0))
        price = Decimal(str(tx.get("price") or 0))
        fees = Decimal(str(tx.get("fees") or 0))
        amount = tx.get("amount")
        if t == "BUY":
            cf = -(qty * price + fees)
        elif t == "SELL":
            cf = qty * price - fees
        elif t in ("DIVIDEND", "WITHDRAWAL"):
            cf = Decimal(str(amount or 0))
        elif t in ("DEPOSIT", "FEE"):
            cf = -Decimal(str(amount or 0))
        elif t in ("SPLIT", "BONUS"):
            cf = Decimal("0")  # corporate action: no cash moves
        else:
            continue
        flows.append((d, float(cf)))
    flows.append((as_of, float(final_value)))
    return flows
