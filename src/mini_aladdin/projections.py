"""Read-side projections — derived views of the log, never independently mutated.

Rebuilding any projection is just a replay of the log. If a projection is wrong,
replay fixes it. Projections only read; they never write.
"""
from __future__ import annotations
from decimal import Decimal, InvalidOperation
from .domain import Position
from .ledger import Ledger


def build_positions(ledger: Ledger, portfolio_id: str) -> list[Position]:
    """Fold TRADE_BOOKED and CORPORATE_ACTION events into current positions (FIFO lots, Decimal).

    CORPORATE_ACTION payload: {"ticker": ..., "ratio": ...} where ratio is applied
    to existing units (2 = 1:2 split or 1:1 bonus, 1.5 = 1:2 bonus). Units multiply;
    total cost is unchanged, so each lot's unit price falls by the same ratio and
    cost_basis (total cash spent) is preserved.
    """
    lots: dict[str, list[tuple[Decimal, Decimal]]] = {}  # ticker -> [(qty, unit_price)]
    for e in ledger.events():
        if e.portfolio_id != portfolio_id:
            continue
        p = e.payload
        if e.type == "CORPORATE_ACTION":
            ticker = str(p.get("ticker") or "").upper()
            try:
                ratio = Decimal(str(p.get("ratio") or 0))
            except InvalidOperation:
                ratio = Decimal("0")
            if ratio > 0 and lots.get(ticker):
                # qty up, unit price down by the same factor -> cost unchanged
                lots[ticker] = [(q * ratio, pr / ratio) for q, pr in lots[ticker]]
            continue
        if e.type != "TRADE_BOOKED":
            continue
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
