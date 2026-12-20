import os
from datetime import datetime

from fastapi.testclient import TestClient

from backend_config import settings
from main import app
from schemas.auth import AuthContext, UserRole
from schemas.approval import ApprovalDecision
from schemas.refund import DecisionState, ReasonCode
from services.approval_service import ApprovalService
from services.auth_service import AuthService
from services.guardrail_service import DeterministicGuardrailService
from services.payment_service import PaymentService
from db.connection import get_db_connection


def _token(username: str) -> str:
    conn = get_db_connection()
    try:
        user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return AuthService.create_access_token(dict(user)).access_token
    finally:
        conn.close()


def _login(client: TestClient, username: str) -> str:
    response = client.post(
        "/api/v1/auth/token",
        data={
            "username": username,
            "password": os.getenv("DEMO_PASSWORD", "demo-password"),
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _insert_case(case_id: str, payment_id: str, state: str = "APPROVE") -> None:
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO refund_cases
                (case_id, payment_id, requester_id, channel, request_time,
                 requested_amount_cents, reason_code, decision_state,
                 permitted_amount_cents, human_approval_required, status, version)
            VALUES (?, ?, 'USR-MAKER-01', 'WEB', '2026-12-20T12:00:00+00:00',
                    10000, 'MERCHANT_CANCEL', ?, 10000, 0, 'OPEN', 1)
            """,
            (case_id, payment_id, state),
        )
        conn.commit()
    finally:
        conn.close()


def test_health_and_seeded_main_roles_authenticate_through_api():
    expected_roles = {
        "customer_demo": "CUSTOMER",
        "ops_maker": "OPS_MAKER",
        "ops_checker": "OPS_CHECKER",
        "ops_manager": "OPS_MANAGER",
        "compliance_officer": "COMPLIANCE_OFFICER",
        "ai_agent_service": "AI_AGENT_SERVICE",
    }
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "healthy"

        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT username, role FROM users WHERE is_active = 1"
            ).fetchall()
            seeded_roles = {row["username"]: row["role"] for row in rows}
        finally:
            conn.close()
        assert all(seeded_roles.get(user) == role for user, role in expected_roles.items())

        for username, role in expected_roles.items():
            token = _login(client, username)
            me = client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert me.status_code == 200
            assert me.json()["role"] == role

        assert client.post(
            "/api/v1/auth/token",
            data={"username": "ops_maker", "password": "incorrect"},
        ).status_code == 401
        assert client.get("/api/v1/payments/PAY-DEMO-01").status_code == 401


def test_api_customer_entitlement_and_agent_pii_masking():
    with TestClient(app) as client:
        customer_token = _login(client, "customer_demo")
        customer_headers = {"Authorization": f"Bearer {customer_token}"}
        own_payment = client.get(
            "/api/v1/payments/PAY-DEMO-01",
            headers=customer_headers,
        )
        assert own_payment.status_code == 200
        assert own_payment.json()["customer"]["customer_id"] == "CUST-DEMO-01"
        assert client.get(
            "/api/v1/payments/PAY-CUST-B",
            headers=customer_headers,
        ).status_code == 403
        assert client.get(
            "/api/v1/customers/CUST-B",
            headers=customer_headers,
        ).status_code == 403

        agent_token = _login(client, "ai_agent_service")
        agent_payment = client.get(
            "/api/v1/payments/PAY-DEMO-01",
            headers={"Authorization": f"Bearer {agent_token}"},
        )
        assert agent_payment.status_code == 200
        assert agent_payment.json()["customer"] is None
        assert agent_payment.json()["payment"]["beneficiary_id"] == "XXXX-1001"


def test_api_payment_customer_refund_listing_and_evidence_upload(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "EVIDENCE_DIR", str(tmp_path))
    with TestClient(app) as client:
        customer_headers = {
            "Authorization": f"Bearer {_login(client, 'customer_demo')}",
        }
        customer = client.get(
            "/api/v1/customers/CUST-DEMO-01",
            headers=customer_headers,
        )
        assert customer.status_code == 200
        payments = client.get("/api/v1/payments", headers=customer_headers)
        assert payments.status_code == 200
        assert all(
            payment["customer_id"] == "CUST-DEMO-01"
            for payment in payments.json()
        )
        remaining = client.get(
            "/api/v1/payments/PAY-DEMO-01/remaining",
            headers=customer_headers,
        )
        assert remaining.status_code == 200
        assert remaining.json()["remaining_cents"] == 50000
        existing_cases = client.get(
            "/api/v1/refunds/by-payment/PAY-DEMO-01",
            headers=customer_headers,
        )
        assert existing_cases.status_code == 200

        missing_document = client.post(
            "/api/v1/evidence/verify",
            headers=customer_headers,
            data={"payment_id": "PAY-DEMO-01"},
        )
        assert missing_document.status_code == 422
        upload = client.post(
            "/api/v1/evidence/verify",
            headers=customer_headers,
            data={"payment_id": "PAY-DEMO-01"},
            files={
                "evidence_file": (
                    "receipt.png",
                    b"\x89PNG\r\n\x1a\nsynthetic image",
                    "image/png",
                ),
            },
        )
        assert upload.status_code == 200
        assert upload.json()["verified"] is False
        assert "requires OCR" in upload.json()["reason"]


def test_api_approval_endpoint_enforces_sod_and_records_decisions():
    _insert_case("CASE-API-SOD", "PAY-EXEC")
    _insert_case("CASE-API-APPROVE", "PAY-CUST-A")
    conn = get_db_connection()
    try:
        conn.executemany(
            """
            INSERT INTO approval_requests
                (approval_id, case_id, required_tier, maker_id, status, created_at, updated_at)
            VALUES (?, ?, 'MAKER_CHECKER', ?, 'PENDING',
                    '2026-12-20T12:00:00+00:00', '2026-12-20T12:00:00+00:00')
            """,
            [
                ("APPR-API-SOD", "CASE-API-SOD", "USR-CHECK-01"),
                ("APPR-API-OK", "CASE-API-APPROVE", "USR-MAKER-01"),
            ],
        )
        conn.commit()
    finally:
        conn.close()

    with TestClient(app) as client:
        checker_headers = {
            "Authorization": f"Bearer {_login(client, 'ops_checker')}",
        }
        pending = client.get(
            "/api/v1/approvals/pending",
            headers=checker_headers,
        )
        assert pending.status_code == 200
        assert pending.json()["total_count"] == 2
        self_approval = client.post(
            "/api/v1/approvals/APPR-API-SOD/decide",
            headers=checker_headers,
            json={"decision": "APPROVE", "comments": "Should fail SoD"},
        )
        assert self_approval.status_code == 403
        approved = client.post(
            "/api/v1/approvals/APPR-API-OK/decide",
            headers=checker_headers,
            json={"decision": "APPROVE", "comments": "Reviewed"},
        )
        assert approved.status_code == 200
        assert approved.json()["decided_by"] == "USR-CHECK-01"
        assert approved.json()["next_action"] == "Proceed to execution"


def test_api_refund_lifecycle_enforces_roles_and_execution_idempotency():
    with TestClient(app) as client:
        agent_headers = {
            "Authorization": f"Bearer {_login(client, 'ai_agent_service')}",
        }
        created = client.post(
            "/api/v1/refunds/cases",
            headers={**agent_headers, "Idempotency-Key": "api-create-test-case"},
            json={
                "payment_id": "PAY-DEMO-01",
                "requester_id": "forged-requester",
                "channel": "WEB",
                "requested_amount_cents": 1000,
                "reason_code": "MERCHANT_CANCEL",
                "evidence_refs": ["receipt-demo.pdf"],
            },
        )
        assert created.status_code == 200
        case_id = created.json()["case_id"]
        replay = client.post(
            "/api/v1/refunds/cases",
            headers={**agent_headers, "Idempotency-Key": "api-create-test-case"},
            json={
                "payment_id": "PAY-DEMO-01",
                "requester_id": "forged-requester",
                "channel": "WEB",
                "requested_amount_cents": 1000,
                "reason_code": "MERCHANT_CANCEL",
                "evidence_refs": ["receipt-demo.pdf"],
            },
        )
        assert replay.status_code == 200
        assert replay.json()["case_id"] == case_id
        assert created.json()["requester_id"] == "USR-AGENT-01"

        validation = client.post(
            f"/api/v1/refunds/{case_id}/validate",
            headers=agent_headers,
            json={
                "proposed_decision_state": "APPROVE",
                "proposed_amount_cents": 1000,
                "reason_code": "MERCHANT_CANCEL",
            },
        )
        assert validation.status_code == 200
        assert validation.json()["final_decision_state"] == "APPROVE"

        proposal = client.post(
            f"/api/v1/refunds/{case_id}/propose-decision",
            headers=agent_headers,
            json={
                "decision_payload": {
                    "eligibility": "true",
                    "decision_state": "APPROVE",
                    "reason_codes": ["MERCHANT_CANCEL"],
                    "rule_ids": [],
                    "policy_version": "v0.4",
                    "evidence_required": False,
                    "refund_ceiling": "500.00",
                    "amount_remaining": "500.00",
                    "next_action": "Await controlled staff execution",
                    "human_approval_required": False,
                    "explanation": "Policy validation passed.",
                },
            },
        )
        assert proposal.status_code == 200
        assert proposal.json()["guardrail_result"]["final_decision_state"] == "APPROVE"
        assert client.post(
            f"/api/v1/refunds/{case_id}/execute",
            headers={**agent_headers, "Idempotency-Key": "agent-must-not-execute"},
        ).status_code == 403
        assert client.get(
            f"/api/v1/approvals/case/{case_id}/status",
            headers=agent_headers,
        ).status_code == 403
        assert client.get(
            "/api/v1/approvals/pending",
            headers=agent_headers,
        ).status_code == 403

        maker_headers = {
            "Authorization": f"Bearer {_login(client, 'ops_maker')}",
        }
        execution = client.post(
            f"/api/v1/refunds/{case_id}/execute",
            headers={**maker_headers, "Idempotency-Key": "staff-execute-test-case"},
        )
        assert execution.status_code == 200, execution.text
        replay_execution = client.post(
            f"/api/v1/refunds/{case_id}/execute",
            headers={**maker_headers, "Idempotency-Key": "staff-execute-test-case"},
        )
        assert replay_execution.status_code == 200
        assert replay_execution.json() == execution.json()
        audit = client.get(
            f"/api/v1/refunds/{case_id}/audit",
            headers=maker_headers,
        )
        assert audit.status_code == 200
        assert audit.json()["hash_chain_valid"] is True

        conn = get_db_connection()
        try:
            refunded = conn.execute(
                "SELECT cumulative_refunded_cents FROM payments WHERE payment_id = 'PAY-DEMO-01'"
            ).fetchone()[0]
            assert refunded == 1000
        finally:
            conn.close()


def test_ai_agent_is_forbidden_from_human_endpoints():
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {_token('ai_agent_service')}"}
        assert client.post(
            "/api/v1/refunds/CASE-MISSING/execute",
            headers={**headers, "Idempotency-Key": "agent-exec"},
        ).status_code == 403
        assert client.post(
            "/api/v1/approvals/APPR-MISSING/decide",
            headers=headers,
            json={"decision": "APPROVE"},
        ).status_code == 403


def test_customer_cannot_read_another_customers_payment():
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {_token('customer_demo')}"}
        response = client.get("/api/v1/payments/PAY-CUST-B", headers=headers)
        assert response.status_code == 403
        response = client.post(
            "/api/v1/refunds/cases",
            headers=headers,
            json={
                "payment_id": "PAY-CUST-B",
                "requester_id": "spoofed",
                "channel": "WEB",
                "requested_amount_cents": 1000,
                "reason_code": "MERCHANT_CANCEL",
            },
        )
        assert response.status_code == 403


def test_partial_refund_under_standard_limit_requires_maker_checker():
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO payments
                (payment_id, customer_id, channel, type_code, purpose_code, amount_cents,
                 currency, fx_reference_rate, origin_country, destination_country,
                 beneficiary_id, beneficiary_name, execution_time, settlement_status,
                 payment_status)
            VALUES ('PAY-PARTIAL', 'CUST-001', 'WEB', 'P01', 'GOODS', 50000,
                    'USD', '1', 'United States', 'United States', 'BEN-1001',
                    'Test Merchant', '2026-12-01T12:00:00+00:00', 'PENDING', 'PAID')
            """
        )
        conn.commit()
    finally:
        conn.close()

    payment = PaymentService.get_payment_details("PAY-PARTIAL")
    assert payment is not None
    result = DeterministicGuardrailService.run_guardrails(
        case_id="CASE-PARTIAL",
        payment_details=payment,
        proposed_decision_state=DecisionState.APPROVE,
        proposed_amount_cents=10000,
        reason_code=ReasonCode.MERCHANT_CANCEL,
        request_time=datetime.fromisoformat("2026-12-01T12:01:00+00:00"),
    )

    assert result.final_decision_state == DecisionState.APPROVE
    assert result.human_approval_required is True
    assert result.required_approval_tier == "MAKER_CHECKER"


def test_contact_center_requires_step_up_verification():
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {_token('customer_demo')}"}
        response = client.post(
            "/api/v1/refunds/cases",
            headers=headers,
            json={
                "payment_id": "PAY-DEMO-01",
                "requester_id": "spoofed",
                "channel": "CONTACT_CENTER",
                "requested_amount_cents": 1000,
                "reason_code": "MERCHANT_CANCEL",
            },
        )
        assert response.status_code == 403


def test_case_creation_is_idempotent_and_rejects_reused_key_with_new_body():
    with TestClient(app) as client:
        headers = {
            "Authorization": f"Bearer {_token('ai_agent_service')}",
            "Idempotency-Key": "create-case-once",
        }
        payload = {
            "payment_id": "PAY-DEMO-01",
            "requester_id": "spoofed",
            "channel": "WEB",
            "requested_amount_cents": 1000,
            "reason_code": "MERCHANT_CANCEL",
        }
        first = client.post("/api/v1/refunds/cases", headers=headers, json=payload)
        replay = client.post("/api/v1/refunds/cases", headers=headers, json=payload)
        assert first.status_code == 200
        assert replay.status_code == 200
        assert first.json() == replay.json()
        assert first.json()["requester_id"] == "USR-AGENT-01"
        changed = client.post(
            "/api/v1/refunds/cases",
            headers=headers,
            json={**payload, "requested_amount_cents": 2000},
        )
        assert changed.status_code == 409


def test_agent_can_propose_but_policy_decides_and_no_payout_is_exposed():
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {_token('ai_agent_service')}"}
        created = client.post(
            "/api/v1/refunds/cases",
            headers=headers,
            json={
                "payment_id": "PAY-EXEC",
                "requester_id": "spoofed",
                "channel": "WEB",
                "requested_amount_cents": 10000,
                "reason_code": "MERCHANT_CANCEL",
            },
        )
        assert created.status_code == 200
        case_id = created.json()["case_id"]
        response = client.post(
            f"/api/v1/refunds/{case_id}/propose-decision",
            headers=headers,
            json={
                "decision_payload": {
                    "eligibility": "true",
                    "decision_state": "APPROVE",
                    "reason_codes": ["MERCHANT_CANCEL"],
                    "rule_ids": [],
                    "policy_version": "v0.4",
                    "evidence_required": False,
                    "refund_ceiling": "100.00",
                    "amount_remaining": "500.00",
                    "next_action": "Continue with the request",
                    "human_approval_required": False,
                    "explanation": "The agent proposes approval.",
                },
            },
        )
        assert response.status_code == 200
        assert response.json()["guardrail_result"]["final_decision_state"] == "REJECT"
        conn = get_db_connection()
        try:
            row = conn.execute(
                "SELECT decision_state, status FROM refund_cases WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            assert tuple(row) == ("REJECT", "OPEN")
        finally:
            conn.close()


def test_agent_tool_exports_are_proposal_only():
    from tools.backend_tools import backend_tools

    names = {agent_tool.name for agent_tool in backend_tools}
    assert names == {
        "get_customer_profile",
        "get_payment_details",
        "check_existing_refund_cases",
        "verify_evidence_document",
        "search_refund_policy",
        "open_or_link_refund_case",
        "run_deterministic_guardrails",
        "save_proposed_decision",
    }


def test_maker_cannot_approve_own_case_through_service():
    _insert_case("CASE-SOD", "PAY-EXEC")
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO approval_requests
                (approval_id, case_id, required_tier, maker_id, status, created_at, updated_at)
            VALUES ('APPR-SOD', 'CASE-SOD', 'MAKER_CHECKER', 'USR-CHECK-01',
                    'PENDING', '2026-12-20T12:00:00+00:00', '2026-12-20T12:00:00+00:00')
            """
        )
        conn.commit()
    finally:
        conn.close()

    success, message = ApprovalService.decide_approval(
        "APPR-SOD",
        ApprovalDecision.APPROVE,
        None,
        AuthContext(
            user_id="USR-CHECK-01",
            username="ops_checker",
            role=UserRole.OPS_CHECKER,
        ),
    )
    assert success is False
    assert "Segregation of duties" in message


def test_manager_tier_requires_distinct_checker_then_manager():
    _insert_case("CASE-MGR", "PAY-EXEC")
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO approval_requests
                (approval_id, case_id, required_tier, maker_id, status, created_at, updated_at)
            VALUES ('APPR-MGR', 'CASE-MGR', 'OPS_MANAGER', 'USR-AGENT-01',
                    'PENDING', '2026-12-20T12:00:00+00:00', '2026-12-20T12:00:00+00:00')
            """
        )
        conn.commit()
    finally:
        conn.close()

    with TestClient(app) as client:
        checker_headers = {"Authorization": f"Bearer {_token('ops_checker')}"}
        manager_headers = {"Authorization": f"Bearer {_token('ops_manager')}"}
        first = client.post(
            "/api/v1/approvals/APPR-MGR/decide",
            headers=checker_headers,
            json={"decision": "APPROVE"},
        )
        assert first.status_code == 200
        manager_list = client.get("/api/v1/approvals/pending", headers=manager_headers)
        assert manager_list.status_code == 200
        assert manager_list.json()["total_count"] == 1
        second = client.post(
            "/api/v1/approvals/APPR-MGR/decide",
            headers=manager_headers,
            json={"decision": "APPROVE"},
        )
        assert second.status_code == 200
        conn = get_db_connection()
        try:
            row = conn.execute(
                "SELECT checker_id, manager_id, status FROM approval_requests WHERE approval_id = 'APPR-MGR'"
            ).fetchone()
            assert row["checker_id"] != row["manager_id"]
            assert row["status"] == "APPROVED"
        finally:
            conn.close()


def test_execute_is_atomic_and_idempotent_and_audit_chain_valid():
    _insert_case("CASE-EXEC", "PAY-EXEC")
    with TestClient(app) as client:
        headers = {
            "Authorization": f"Bearer {_token('ops_maker')}",
            "Idempotency-Key": "execute-once",
        }
        first = client.post("/api/v1/refunds/CASE-EXEC/execute", headers=headers)
        second = client.post("/api/v1/refunds/CASE-EXEC/execute", headers=headers)
        assert first.status_code == 200
        assert second.status_code == 200
        assert first.json() == second.json()

        conn = get_db_connection()
        try:
            total = conn.execute(
                "SELECT cumulative_refunded_cents FROM payments WHERE payment_id = 'PAY-EXEC'"
            ).fetchone()[0]
            assert total == 10000
        finally:
            conn.close()

        audit = client.get(
            "/api/v1/refunds/CASE-EXEC/audit",
            headers={"Authorization": f"Bearer {_token('ops_maker')}"},
        )
        assert audit.status_code == 200
        assert audit.json()["hash_chain_valid"] is True
        assert [event["event_type"] for event in audit.json()["events"]] == ["REFUND_POSTED"]
