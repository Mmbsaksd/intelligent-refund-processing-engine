from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from uuid import uuid4
from fastapi.testclient import TestClient
from jose import jwt

_API_DIR = str(Path(__file__).resolve().parents[2] / "src" / "api")
if _API_DIR not in sys.path:
    sys.path.insert(0, _API_DIR)

from backend_config import settings  # noqa: E402
from db.connection import get_db_connection  # noqa: E402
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


def test_customer_allowed_in_demo_mode_but_rejected_in_production() -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        tok = client.post(
            "/api/v1/auth/token",
            data={"username": "customer_demo", "password": "demo-password"},
        )
        assert tok.status_code == 200
        hdr = {"Authorization": f"Bearer {tok.json()['access_token']}"}

        # Demo Mode enabled in dev -> CUSTOMER can access policy jobs & retrieval
        jobs_demo = client.get("/api/v1/policies/jobs", headers=hdr)
        assert jobs_demo.status_code == 200

        # Production mode -> Demo Mode disabled -> CUSTOMER rejected with 403
        with patch.object(settings, "APP_ENV", "production"):
            res_prod = client.post(
                "/api/v1/agent/policy/query",
                headers=hdr,
                json={"query": "test", "top_k": 5},
            )
            assert res_prod.status_code == 403
            jobs_prod = client.get("/api/v1/policies/jobs", headers=hdr)
            assert jobs_prod.status_code == 403

        # Explicitly disabling DEMO_MODE in dev also enforces RBAC (403)
        with patch.object(settings, "DEMO_MODE", False):
            res_off = client.post(
                "/api/v1/agent/policy/query",
                headers=hdr,
                json={"query": "test", "top_k": 5},
            )
            assert res_off.status_code == 403

        # validate_runtime_security rejects DEMO_MODE=True in production
        import pytest
        from backend_config import Settings

        with pytest.raises(RuntimeError, match="DEMO_MODE must be disabled"):
            Settings(
                APP_ENV="production",
                JWT_SECRET="x" * 32,
                SEED_DEMO_DATA=False,
                DEMO_MODE=True,
                BACKEND_CORS_ORIGINS="https://example.com",
            ).validate_runtime_security()


def test_public_registration_assigns_customer_role_and_prevents_duplicates() -> None:
    email = f"reg_{uuid4().hex[:8]}@example.com"
    with TestClient(app, raise_server_exceptions=False) as client:
        try:
            # Reject invalid email and weak password
            assert (
                client.post(
                    "/api/v1/auth/register",
                    json={"email": "not-an-email", "password": "Password1"},
                ).status_code
                == 422
            )
            assert (
                client.post(
                    "/api/v1/auth/register",
                    json={"email": email, "password": "short"},
                ).status_code
                == 422
            )
            # Reject attempts to pass a privileged role
            assert (
                client.post(
                    "/api/v1/auth/register",
                    json={"email": email, "password": "Password1", "role": "OPS_MANAGER"},
                ).status_code
                == 422
            )

            # Valid registration -> 201 CUSTOMER
            reg = client.post(
                "/api/v1/auth/register",
                json={"email": email, "password": "Password1"},
            )
            assert reg.status_code == 201
            body = reg.json()
            assert body["email"] == email
            assert body["role"] == "CUSTOMER"

            # Duplicate email -> 409
            dup = client.post(
                "/api/v1/auth/register",
                json={"email": email.upper(), "password": "Password1"},
            )
            assert dup.status_code == 409

            # Newly registered user can sign in and receives CUSTOMER role
            login = client.post(
                "/api/v1/auth/login",
                json={"username": email, "password": "Password1"},
            )
            assert login.status_code == 200
            assert login.json()["role"] == "CUSTOMER"
        finally:
            conn = get_db_connection()
            try:
                conn.execute("DELETE FROM users WHERE username = ?", (email,))
                conn.commit()
            finally:
                conn.close()
