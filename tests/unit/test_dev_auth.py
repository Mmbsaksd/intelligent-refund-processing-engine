from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from jose import jwt

_API_DIR = str(Path(__file__).resolve().parents[2] / "src" / "api")
if _API_DIR not in sys.path:
    sys.path.insert(0, _API_DIR)

from backend_config import settings  # noqa: E402
from main import app  # noqa: E402


def test_dev_token_issues_valid_jwt_in_development() -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        res = client.post("/api/v1/auth/dev-token")
        assert res.status_code == 200
        body = res.json()
        assert body["token_type"] == "bearer"
        token = body["access_token"]

        me = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert me.status_code == 200
        assert me.json()["username"] == "ops_manager"
        assert me.json()["role"] == "OPS_MANAGER"


def test_dev_token_disabled_in_production_and_when_flags_off() -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        with patch.object(settings, "APP_ENV", "production"):
            res = client.post("/api/v1/auth/dev-token")
            assert res.status_code == 403

        with patch.object(settings, "SEED_DEMO_DATA", False):
            res = client.post("/api/v1/auth/dev-token")
            assert res.status_code == 403

        with patch.object(settings, "ALLOW_DEV_AUTO_AUTH", False):
            res = client.post("/api/v1/auth/dev-token")
            assert res.status_code == 403


def test_expired_and_invalid_tokens_rejected_with_401() -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        expired_payload = {
            "sub": "ops_manager",
            "user_id": "USR-MGR-01",
            "role": "OPS_MANAGER",
            "exp": datetime.now(timezone.utc) - timedelta(minutes=5),
        }
        expired_token = jwt.encode(
            expired_payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM
        )
        res_exp = client.post(
            "/api/v1/agent/policy/query",
            headers={"Authorization": f"Bearer {expired_token}"},
            json={"query": "test", "top_k": 5},
        )
        assert res_exp.status_code == 401
        assert res_exp.json()["detail"] == "Could not validate credentials"

        res_bad = client.post(
            "/api/v1/agent/policy/query",
            headers={"Authorization": "Bearer not-a-valid-jwt"},
            json={"query": "test", "top_k": 5},
        )
        assert res_bad.status_code == 401


def test_unauthorized_customer_role_still_rejected_with_403() -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        tok = client.post(
            "/api/v1/auth/token",
            data={"username": "customer_demo", "password": "demo-password"},
        )
        assert tok.status_code == 200
        hdr = {"Authorization": f"Bearer {tok.json()['access_token']}"}
        res = client.post(
            "/api/v1/agent/policy/query",
            headers=hdr,
            json={"query": "test", "top_k": 5},
        )
        assert res.status_code == 403
