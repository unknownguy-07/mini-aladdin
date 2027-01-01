"""Portfolio analytics — Phase 1 summary: value, P&L, allocation, XIRR.

Pure functions over transactions + prices + securities. Decimal for money.
Missing price -> flagged in `stale` list, never silently zero.
"""
from __future__ import annotations
from datetime import date
from decimal import Decimal
from .xirr import xirr, flows_from_transactions

CORPORATE_ACTION_TYPES = {"SPLIT", "BONUS"}


def _ledger_order(tx: dict) -> tuple[str, int]:
    """Chronological order; same-day corporate actions apply before trades.

    A split/bonus on the ex-date changes the quantity basis for trades on that
    date, so it must be folded in first.
    """
    d = str(tx.get("trade_date") or "")[:10]
    t = str(tx.get("txn_type") or "").upper()
    return (d, 0 if t in CORPORATE_ACTION_TYPES else 1)


def build_holdings(transactions: list[dict]) -> dict[str, dict]:
    """Fold transactions into per-ticker quantity and cost (weighted average cost).

    Realized P&L on sells uses average cost at time of sale.
    SPLIT / BONUS: `quantity` is the ratio applied to existing units (e.g. 2 for
    a 1:2 split or a 1:1 bonus, 1.5 for 1:2 bonus). Units multiply, total cost
    stays the same, so average cost per unit falls proportionally.
    """
    out: dict[str, dict] = {}
    for tx in sorted(transactions, key=_ledger_order):
        ticker = tx["ticker"].upper()
        t = tx["txn_type"].upper()
        qty = Decimal(str(tx.get("quantity") or 0))
        price = Decimal(str(tx.get("price") or 0))
        fees = Decimal(str(tx.get("fees") or 0))
        h = out.setdefault(ticker, {"qty": Decimal("0"), "cost": Decimal("0"), "realized": Decimal("0")})
        if t == "BUY":
            h["qty"] += qty
            h["cost"] += qty * price + fees
        elif t in CORPORATE_ACTION_TYPES:
            if qty > 0 and h["qty"] > 0:
                h["qty"] *= qty
        elif t == "SELL":
            if h["qty"] > 0:
                avg = h["cost"] / h["qty"]
                sell_qty = min(qty, h["qty"])
                proceeds = sell_qty * price - fees
                h["realized"] += proceeds - avg * sell_qty
                h["cost"] -= avg * sell_qty
                h["qty"] -= sell_qty
    return out


def summarize(transactions: list[dict], prices: dict[str, Decimal],
              securities: dict[str, dict] | None = None, as_of: date | None = None) -> dict:
    as_of = as_of or date.today()
    securities = securities or {}
    holdings = build_holdings(transactions)
    stale: list[str] = []
    total_value = Decimal("0")
    total_cost = Decimal("0")
    realized = Decimal("0")
    positions = []

    for ticker, h in holdings.items():
        if h["qty"] <= 0:
            realized += h["realized"]
            continue
        px = prices.get(ticker)
        if px is None:
            stale.append(ticker)
            value = None
        else:
            value = h["qty"] * px
            total_value += value
        total_cost += h["cost"]
        realized += h["realized"]
        sec = securities.get(ticker, {})
        positions.append({
            "ticker": ticker,
            "qty": float(h["qty"]),
            "avg_cost": float(h["cost"] / h["qty"]),
            "cost": float(h["cost"]),
            "price": float(px) if px is not None else None,
            "value": float(value) if value is not None else None,
            "unrealized_pnl": float(value - h["cost"]) if value is not None else None,
            "sector": sec.get("sector", "Unknown"),
            "asset_type": sec.get("asset_type", "stock"),
            "currency": sec.get("currency", "INR"),
        })

    # Allocation by sector and asset class (weights of total value)
    by_sector: dict[str, float] = {}
    by_asset_class: dict[str, float] = {}
    if total_value > 0:
        for p in positions:
            if p["value"] is None:
                continue
            by_sector[p["sector"]] = by_sector.get(p["sector"], 0.0) + p["value"] / float(total_value)
            by_asset_class[p["asset_type"]] = by_asset_class.get(p["asset_type"], 0.0) + p["value"] / float(total_value)

    flows = flows_from_transactions(transactions, float(total_value), as_of)
    rate = xirr(flows)

    return {
        "as_of": as_of.isoformat(),
        "total_value": float(total_value),
        "total_cost": float(total_cost),
        "unrealized_pnl": float(total_value - total_cost),
        "realized_pnl": float(realized),
        "total_pnl": float(total_value - total_cost + realized),
        "xirr": rate,
        "stale_prices": stale,
        "positions": positions,
        "allocation": {"by_sector": by_sector, "by_asset_class": by_asset_class},
    }
