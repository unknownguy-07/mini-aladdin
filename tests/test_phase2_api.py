"""Phase 2 Risk API surface tests (no live Supabase needed).

Env vars are set before importing the service module so configuration is
resolved deterministically.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "services" / "risk_api" / "api"
sys.path.insert(0, str(SERVICE))

os.environ["SUPABASE_URL"] = "https://example.supabase.co"
os.environ["SUPABASE_ANON_KEY"] = "test-anon-key"
os.environ["ALLOWED_ORIGINS"] = "https://mini-aladdin-amber.vercel.app,http://localhost:3000"

from fastapi.testclient import TestClient  # noqa: E402

import index  # noqa: E402

client = TestClient(index.app)


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["supabase_configured"] is True
    assert "https://mini-aladdin-amber.vercel.app" in body["allowed_origins"]


def test_root_matches_health():
    assert client.get("/").json()["service"] == "mini-aladdin-risk"


def test_risk_requires_auth():
    r = client.post("/risk", json={"portfolio_id": "abc"})
    assert r.status_code == 401
    assert "token" in r.json()["detail"].lower()


def test_risk_rejects_bad_bearer_scheme():
    r = client.post("/risk", json={"portfolio_id": "abc"}, headers={"Authorization": "Basic xyz"})
    assert r.status_code == 401


def test_risk_requires_portfolio_id():
    r = client.post("/risk", json={})
    assert r.status_code == 400


def test_cors_allows_frontend_origin():
    r = client.options(
        "/risk",
        headers={
            "Origin": "https://mini-aladdin-amber.vercel.app",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert r.status_code in (200, 204)
    assert r.headers.get("access-control-allow-origin") == "https://mini-aladdin-amber.vercel.app"


def test_cors_blocks_unknown_origin():
    r = client.options(
        "/risk",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert r.headers.get("access-control-allow-origin") is None


def test_schema_error_message_helper():
    err = index._schema_error("price_history")
    assert err.status_code == 409
    assert "price_history" in err.detail
    assert "schema_phase2.sql" in err.detail
