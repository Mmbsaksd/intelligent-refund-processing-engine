"""Integration tests for dashboard, payment search, case details, audit, users, health, and async ingestion."""
from __future__ import annotations

import os

from fastapi.testclient import TestClient

from endpoints import policy_knowledge
from main import app
from services.policy_knowledge_service import PolicyKnowledgeService


def _login(client: TestClient, username: str) -> str:
    resp = client.post(
        "/api/v1/auth/token",
        data={
            "username": username,
            "password": os.getenv("DEMO_PASSWORD", "demo-password"),
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def test_health_live_and_ready_do_not_leak_secrets():
    with TestClient(app) as client:
        live = client.get("/health/live")
        assert live.status_code == 200
        assert live.json()["status"] == "alive"

        ready = client.get("/health/ready")
        assert ready.status_code == 200
        body = ready.json()
        assert body["components"]["sqlite"]["status"] == "ready"
        raw = ready.text.lower()
        assert "password" not in raw
        assert "api_key" not in raw
        assert "sk-" not in raw


def test_dashboard_payments_cases_audit_and_users_endpoints():
    with TestClient(app) as client:
        maker_headers = {"Authorization": f"Bearer {_login(client, 'ops_maker')}"}
        manager_headers = {"Authorization": f"Bearer {_login(client, 'ops_manager')}"}
        customer_headers = {"Authorization": f"Bearer {_login(client, 'customer_demo')}"}

        # Staff can search payments without customer_id
        all_payments = client.get("/api/v1/payments?search=PAY-", headers=maker_headers)
        assert all_payments.status_code == 200
        assert len(all_payments.json()) >= 1

        # Customers endpoint works for staff
        customers = client.get("/api/v1/customers", headers=maker_headers)
        assert customers.status_code == 200
        assert any(c["customer_id"] == "CUST-DEMO-01" for c in customers.json())

        # Create a case and verify dashboard + case detail + audit listing
        created = client.post(
            "/api/v1/refunds/cases",
            headers=maker_headers,
            json={
                "payment_id": "PAY-DEMO-01",
                "requester_id": "ignored",
                "channel": "WEB",
                "requested_amount_cents": 5000,
                "reason_code": "MERCHANT_CANCEL",
                "evidence_refs": ["receipt.pdf"],
            },
        )
        assert created.status_code == 200
        case_id = created.json()["case_id"]

        cases = client.get("/api/v1/refunds/cases?status=OPEN", headers=maker_headers)
        assert cases.status_code == 200
        assert any(c["case_id"] == case_id for c in cases.json())

        detail = client.get(f"/api/v1/refunds/cases/{case_id}", headers=maker_headers)
        assert detail.status_code == 200
        assert detail.json()["hash_chain_valid"] is True
        assert detail.json()["payment"]["payment_id"] == "PAY-DEMO-01"

        dash = client.get("/api/v1/dashboard/metrics", headers=maker_headers)
        assert dash.status_code == 200
        assert dash.json()["total_cases"] >= 1

        cust_dash = client.get("/api/v1/dashboard/metrics", headers=customer_headers)
        assert cust_dash.status_code == 200
        assert cust_dash.json()["role"] == "CUSTOMER"

        audit = client.get(f"/api/v1/audit/events?case_id={case_id}", headers=maker_headers)
        assert audit.status_code == 200
        assert audit.json()["all_chains_valid"] is True
        assert len(audit.json()["events"]) >= 1

        users = client.get("/api/v1/users", headers=manager_headers)
        assert users.status_code == 200
        assert all("password_hash" not in u for u in users.json())

        # Manager cannot deactivate self
        self_disable = client.patch(
            "/api/v1/users/USR-MGR-01/status",
            headers=manager_headers,
            json={"is_active": False},
        )
        assert self_disable.status_code == 400


def test_async_policy_ingestion_jobs_and_graph_status(monkeypatch, tmp_path):
    monkeypatch.setattr(policy_knowledge, "POLICY_DOCUMENT_DIR", tmp_path)
    monkeypatch.setattr(policy_knowledge, "_validate_knowledge_configuration", lambda: None)
    monkeypatch.setattr(
        PolicyKnowledgeService,
        "ingest_file",
        staticmethod(lambda path: {"file": str(path), "records": 1, "chunks_indexed": 3}),
    )
    monkeypatch.setattr(
        PolicyKnowledgeService,
        "inspect_graph_schema",
        staticmethod(
            lambda: {
                "database": "neo4j",
                "indexes": [],
                "constraints": [],
                "label_counts": {"Chunk": 3},
                "relationship_counts": {},
                "has_chunk_vector_index": True,
                "has_chunk_fulltext_index": True,
                "chunk_vector_dimensions": 384,
                "configured_embedding_dimensions": 384,
                "vector_dimension_compatible": True,
            }
        ),
    )
    with TestClient(app) as client:
        manager_headers = {"Authorization": f"Bearer {_login(client, 'ops_manager')}"}
        queued = client.post(
            "/api/v1/policies/ingest/async",
            headers=manager_headers,
            files={"file": ("async-policy.pdf", b"%PDF-1.7 test", "application/pdf")},
        )
        assert queued.status_code == 202, queued.text
        job_id = queued.json()["job_id"]

        jobs = client.get("/api/v1/policies/jobs", headers=manager_headers)
        assert jobs.status_code == 200
        assert any(j["job_id"] == job_id for j in jobs.json())

        single = client.get(f"/api/v1/policies/jobs/{job_id}", headers=manager_headers)
        assert single.status_code == 200
        assert single.json()["status"] == "COMPLETED"
        assert single.json()["chunks_indexed"] == 3

        graph = client.get("/api/v1/policies/graph/status", headers=manager_headers)
        assert graph.status_code == 200
        assert graph.json()["has_chunk_vector_index"] is True


def test_production_runtime_security_rejects_default_secret_and_demo_seed():
    import pytest
    from backend_config import Settings

    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        Settings(
            APP_ENV="production",
            JWT_SECRET="dev-only-secret-change-in-production",
            SEED_DEMO_DATA=False,
        ).validate_runtime_security()

    with pytest.raises(RuntimeError, match="SEED_DEMO_DATA"):
        Settings(
            APP_ENV="production",
            JWT_SECRET="a" * 40,
            SEED_DEMO_DATA=True,
        ).validate_runtime_security()

    Settings(
        APP_ENV="production",
        JWT_SECRET="a" * 40,
        SEED_DEMO_DATA=False,
    ).validate_runtime_security()
