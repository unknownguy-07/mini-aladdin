from mini_aladdin.risk import ols_beta, portfolio_beta, stress_portfolio_beta
from decimal import Decimal
from mini_aladdin.domain import Position


def test_ols_beta():
    # returns move 1.5x benchmark
    assert abs(ols_beta([1.5, 3.0, -1.5], [1.0, 2.0, -1.0]) - 1.5) < 1e-9


def test_portfolio_beta():
    pos = [Position("p1", "A", Decimal("10"), Decimal("100")), Position("p1", "B", Decimal("10"), Decimal("200"))]
    assert abs(portfolio_beta(pos, {"A": Decimal("10"), "B": Decimal("20")}, {"A": 1.0, "B": 0.5}) - 0.6666666666666666) < 1e-9


def test_stress():
    pos = [Position("p1", "A", Decimal("10"), Decimal("100"))]
    assert abs(stress_portfolio_beta(pos, {"A": Decimal("10")}, {"A": 1.0}, -0.2) - 0.8) < 1e-9
