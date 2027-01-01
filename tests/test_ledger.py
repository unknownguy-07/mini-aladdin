import os, tempfile
from mini_aladdin.ledger import Ledger


def _fresh():
    return Ledger(os.path.join(tempfile.mkdtemp(), "t.db"))


def test_append_is_idempotent():
    led = _fresh()
    led.append("e1", "TRADE_BOOKED", "p1", {"ticker": "AAPL", "side": "BUY", "qty": "10", "price": "150"}, "2027-01-01", "2027-01-01")
    assert led.append("e1", "TRADE_BOOKED", "p1", {"ticker": "AAPL", "side": "BUY", "qty": "10", "price": "150"}, "2027-01-01", "2027-01-01") is None
    assert len(led.events()) == 1


def test_hash_chain_verifies():
    led = _fresh()
    led.append("e1", "TRADE_BOOKED", "p1", {"ticker": "AAPL", "side": "BUY", "qty": "10", "price": "150"}, "2027-01-01", "2027-01-01")
    led.append("e2", "TRADE_BOOKED", "p1", {"ticker": "AAPL", "side": "SELL", "qty": "5", "price": "160"}, "2027-01-02", "2027-01-02")
    assert led.verify_chain() is True
