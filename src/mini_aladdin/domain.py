"""Domain entities — each bounded context owns its own entities (BlackRock DDD)."""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum


class AssetType(Enum):
    EQUITY = "equity"
    ETF = "etf"
    BOND = "bond"
    CASH = "cash"


@dataclass(frozen=True)
class Security:
    """Golden-copy reference data. Steward-owned; never mutated by trades."""
    ticker: str
    name: str
    sector: str
    currency: str
    asset_type: AssetType


@dataclass(frozen=True)
class Event:
    """One immutable, append-only fact in the ledger."""
    seq: int
    event_id: str
    schema_version: int
    valid_time: str        # trade date (when the fact is valid)
    recorded_time: str     # when the fact was booked
    type: str             # TRADE_BOOKED | PRICE_RECORDED | CORPORATE_ACTION | ...
    portfolio_id: str
    payload: dict         # ticker, side, qty, price, ...
    prev_hash: str = ""
    hash: str = ""


@dataclass(frozen=True)
class Position:
    portfolio_id: str
    ticker: str
    qty: Decimal
    cost_basis: Decimal  # total cash spent (Decimal, never float)
