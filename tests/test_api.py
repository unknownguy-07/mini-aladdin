import os, tempfile


def _client():
    os.environ["MINI_ALADDIN_DB"] = os.path.join(tempfile.mkdtemp(), "api.db")
    import importlib
    from mini_aladdin import api as api_mod
    importlib.reload(api_mod)
    from fastapi.testclient import TestClient
    return TestClient(api_mod.app)


def test_health_and_demo_summary():
    with _client() as c:
        assert c.get("/health").json() == {"status": "ok"}
        r = c.get("/portfolios/demo/summary")
        assert r.status_code == 200
        body = r.json()
        assert body["total_value"] > 0
        assert body["stale_prices"] == []


def test_csv_import_endpoint_quarantines_bad_rows():
    csv_text = (
        "date,ticker,type,quantity,price,fees\n"
        "2026-01-05,RELIANCE,BUY,10,2500,5\n"
        "bad-date,TCS,BUY,5,3500,0\n"
        "2026-01-06,NOPE,BUY,1,10,0\n"
    )
    with _client() as c:
        r = c.post("/portfolios/newp/import-csv", content=csv_text)
        assert r.status_code == 200
        body = r.json()
        assert body["imported"] == 1
        assert len(body["quarantined"]) == 2


def test_manual_transaction_and_price_put():
    with _client() as c:
        r = c.post("/portfolios/demo/transactions", json={
            "trade_date": "2026-05-01", "ticker": "INFY", "txn_type": "BUY",
            "quantity": 5, "price": 1500, "fees": 10,
        })
        assert r.status_code == 200
        assert c.put("/prices/INFY", json={"price": 1600, "date": "2026-06-01"}).status_code == 200
        body = c.get("/portfolios/demo/summary").json()
        assert any(p["ticker"] == "INFY" for p in body["positions"])
