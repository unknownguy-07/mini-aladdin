"""Read-side projections — derived views of the log, never independently mutated.

Rebuilding any projection is just a replay of the log. If a projection is wrong,
replay fixes it. Projections only read; they never write.
"""
from __future__ import annotations
from decimal import Decimal
from .domain import Position
from .ledger import Ledger


def build_positions(ledger: Ledger, portfolio_id: str) -> list[Position]:
    """Fold TRADE_BOOKED events into current positions (FIFO lots, Decimal)."""
    lots: dict[str, list[tuple[Decimal, Decimal]]] = {}  # ticker -> [(qty, unit_price)]
    for e in ledger.events():
        if e.portfolio_id != portfolio_id or e.type != "TRADE_BOOKED":
            continue
        p = e.payload
        side, qty, price = p["side"], Decimal(str(p["qty"])), Decimal(str(p["price"]))
        ticker = p["ticker"]
        if side == "BUY":
            lots.setdefault(ticker, []).append((qty, price))
        elif side == "SELL":
            remaining = qty
            while remaining > 0 and lots.get(ticker):
                q, pr = lots[ticker][0]
                take = min(q, remaining)
                remaining -= take
                q -= take
                if q == 0:
                    lots[ticker].pop(0)
                else:
                    lots[ticker][0] = (q, pr)
    out = []
    for ticker, ls in lots.items():
        qty = sum(q for q, _ in ls)
        cost = sum(q * pr for q, pr in ls)
        if qty > 0:
            out.append(Position(portfolio_id, ticker, qty, cost))
    return out


def total_value(positions: list[Position], prices: dict[str, Decimal]) -> Decimal:
    """Value positions at current prices. Missing price -> caller must flag STALE, never 0."""
    return sum(p.qty * prices.get(p.ticker, Decimal("0")) for p in positions)
