"""Risk engine — pure functions over projections + price history.

Deterministic, no side effects, testable. Tier 1 (POC): equity beta (OLS vs
benchmark), sector weights, currency weights, specific (idiosyncratic) residual.

Variance decomposition (RiskHub / Barra-style):
    σp² = βp²·σM² + Σ xs²·σs² + Σ wi²·σe,i²
    where βp = Σ wi·βi, xs = total weight in sector s.
"""
from __future__ import annotations
import math
from decimal import Decimal
from .domain import Security


def ols_beta(returns: list[float], benchmark: list[float]) -> float:
    """OLS beta of a security vs benchmark (regression slope)."""
    n = len(returns)
    if n < 2:
        return 0.0
    mb = sum(benchmark) / n
    mr = sum(returns) / n
    num = sum((b - mb) * (r - mr) for b, r in zip(benchmark, returns))
    den = sum((b - mb) ** 2 for b in benchmark)
    return num / den if den else 0.0


def sector_weights(positions, prices: dict[str, Decimal],
                   securities: dict[str, Security]) -> dict[str, float]:
    """Total weight (value share) per sector."""
    values = {p.ticker: float(p.qty * prices.get(p.ticker, Decimal("0"))) for p in positions}
    total = sum(values.values()) or 1.0
    out: dict[str, float] = {}
    for ticker, v in values.items():
        sec = securities.get(ticker)
        if sec:
            out[sec.sector] = out.get(sec.sector, 0.0) + v / total
    return out


def currency_weights(positions, prices: dict[str, Decimal],
                    securities: dict[str, Security]) -> dict[str, float]:
    values = {p.ticker: float(p.qty * prices.get(p.ticker, Decimal("0"))) for p in positions}
    total = sum(values.values()) or 1.0
    out: dict[str, float] = {}
    for ticker, v in values.items():
        sec = securities.get(ticker)
        if sec:
            out[sec.currency] = out.get(sec.currency, 0.0) + v / total
    return out


def portfolio_beta(positions, prices: dict[str, Decimal], betas: dict[str, float]) -> float:
    """βp = Σ wi·βi — value-weighted average of security betas."""
    values = {p.ticker: float(p.qty * prices.get(p.ticker, Decimal("0"))) for p in positions}
    total = sum(values.values()) or 1.0
    return sum((v / total) * betas.get(t, 0.0) for t, v in values.items())


def variance_decomposition(positions, prices: dict[str, Decimal],
                          betas: dict[str, float], sector_vol: dict[str, float],
                          market_vol: float, securities: dict[str, Security],
                          specific_vol: dict[str, float]) -> dict:
    """Decompose portfolio variance into market, sector, and specific components."""
    values = {p.ticker: float(p.qty * prices.get(p.ticker, Decimal("0"))) for p in positions}
    total = sum(values.values()) or 1.0
    bp = portfolio_beta(positions, prices, betas)
    sector_terms = {}
    for ticker, v in values.items():
        sec = securities.get(ticker)
        if sec:
            sector_terms[sec.sector] = sector_terms.get(sec.sector, 0.0) + (v / total) ** 2 * sector_vol.get(sec.sector, 0.0)
    specific_terms = sum((v / total) ** 2 * specific_vol.get(t, 0.0) ** 2 for t, v in values.items())
    market_term = bp ** 2 * market_vol ** 2
    return {
        "beta_p": bp,
        "market_term": market_term,
        "sector_terms": sector_terms,
        "specific_term": specific_terms,
        "total_variance": market_term + sum(sector_terms.values()) + specific_terms,
        "portfolio_vol": math.sqrt(market_term + sum(sector_terms.values()) + specific_terms),
    }


def stress_portfolio_beta(positions, prices: dict[str, Decimal], betas: dict[str, float],
                         beta_shock: float) -> float:
    """What-if: shift every beta by beta_shock and recompute βp. Pure — never mutates history."""
    return portfolio_beta(positions, prices, {t: b + beta_shock for t, b in betas.items()})
