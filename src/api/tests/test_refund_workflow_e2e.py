"""End-to-end refund workflow verification using isolated synthetic SQLite data.

No external payment rail, Neo4j, or LLM service is required.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend_config import settings
from db.connection import get_db_connection
from main import app
from services.evidence_service import EvidenceService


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


def _minimal_pdf(text: str) -> bytes:
    safe_text = text.replace("(", "\\(").replace(")", "\\)")
    content = f"BT /F1 12 Tf 72 720 Td ({safe_text}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(content)} >> stream\n".encode("latin-1")
        + content
        + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("latin-1"))
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "latin-1"
        )
    )
    return bytes(out)


def _seed_synthetic_payments() -> None:
    recent = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    conn = get_db_connection()
    try:
        conn.executemany(
            """
            INSERT INTO payments
                (payment_id, customer_id, channel, type_code, purpose_code, amount_cents,
                 currency, fx_reference_rate, origin_country, destination_country,
                 beneficiary_id, beneficiary_name, execution_time, settlement_status,
                 payment_status)
            VALUES (?, 'CUST-001', ?, ?, ?, ?, 'USD', '1',
                    'United States', 'United States', 'BEN-E2E', 'Synthetic Merchant',
                    ?, ?, 'PAID')
            """,
            [
                # High-value P02 transfer requiring MAKER_CHECKER ($75,000 > $50,000)
                ("PAY-E2E-MC", "WEB", "P02", "GOODS", 7500000, recent, "PENDING"),
                # Standard P04 payment for discretionary rejection
                ("PAY-E2E-REJ", "WEB", "P04", "GOODS", 50000, recent, "PENDING"),
                # Settled P04 payment requiring counterparty confirmation
                ("PAY-E2E-SET", "WEB", "P04", "GOODS", 80000, recent, "SETTLED"),
            ],
        )
        conn.commit()
    finally:
        conn.close()


def test_refund_workflow_e2e_maker_checker_simulator_and_audit(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "EVIDENCE_DIR", str(tmp_path))
    monkeypatch.setattr(
        "services.policy_knowledge_service.PolicyKnowledgeService.query",
        staticmethod(
            lambda q, top_k, authorization_context=None: {
                "status": "answered",
                "answer": "P02 transfers over USD 50,000 require maker-checker approval [S1].",
                "sources": [{"chunk_id": "chk-e2e-1", "source_name": "synthetic-policy.pdf"}],
                "retrieval_mode": "hybrid",
                "partial_retrieval": False,
                "diagnostics": {},
            }
        ),
    )
    _seed_synthetic_payments()

    # Upload & verify receipt PDF for PAY-E2E-MC
    evidence = EvidenceService.store_and_verify(
        "PAY-E2E-MC",
        "invoice.pdf",
        _minimal_pdf("INV-E2E-01 PAY-E2E-MC USD 75,000.00 PAID"),
    )
    assert evidence["verified"] is True
    ev_ref = evidence["evidence_file_name"]

    with TestClient(app) as client:
        maker_hdr = {"Authorization": f"Bearer {_login(client, 'ops_maker')}"}
        checker_hdr = {"Authorization": f"Bearer {_login(client, 'ops_checker')}"}
        agent_hdr = {"Authorization": f"Bearer {_login(client, 'ai_agent_service')}"}

        # 1. Orchestrate refund request (creates case, checks evidence, queries policy, runs guardrails)
        orch = client.post(
            "/api/v1/agent/refunds/orchestrate",
            headers=maker_hdr,
            json={
                "payment_id": "PAY-E2E-MC",
                "channel": "WEB",
                "requested_amount_cents": 7500000,
                "reason_code": "MERCHANT_CANCEL",
                "evidence_refs": [ev_ref],
                "include_policy_search": True,
                "idempotency_key": "e2e-mc-create",
            },
        )
        assert orch.status_code == 200, orch.text
        orch_body = orch.json()
        assert orch_body["outcome"] == "APPROVE"
        assert orch_body["required_approval_tier"] == "MAKER_CHECKER"
        assert orch_body["approval_required"] is True
        assert orch_body["executed_payout"] is False
        assert orch_body["policy_advisory"]["status"] == "answered"
        case_id = orch_body["case"]["case_id"]

        # 2. Cannot execute before checker approval
        blocked_exec = client.post(
            f"/api/v1/refunds/{case_id}/execute",
            headers={**maker_hdr, "Idempotency-Key": "e2e-mc-early-exec"},
        )
        assert blocked_exec.status_code == 409

        # 3. Fetch approval request from checker queue
        queue = client.get("/api/v1/approvals/pending", headers=checker_hdr)
        assert queue.status_code == 200
        approval = next(
            a for a in queue.json()["pending_approvals"] if a["case_id"] == case_id
        )
        approval_id = approval["approval_id"]

        # 4. Segregation of duties: maker & AI agent cannot approve
        assert (
            client.post(
                f"/api/v1/approvals/{approval_id}/decide",
                headers=maker_hdr,
                json={"decision": "APPROVE"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/approvals/{approval_id}/decide",
                headers=agent_hdr,
                json={"decision": "APPROVE"},
            ).status_code
            == 403
        )

        # 5. Checker approves
        approved = client.post(
            f"/api/v1/approvals/{approval_id}/decide",
            headers=checker_hdr,
            json={"decision": "APPROVE", "comments": "Verified invoice & limit"},
        )
        assert approved.status_code == 200

        # 6. AI agent still forbidden from execution
        assert (
            client.post(
                f"/api/v1/refunds/{case_id}/execute",
                headers={**agent_hdr, "Idempotency-Key": "e2e-agent-exec"},
            ).status_code
            == 403
        )

        # 7. Authorized staff executes simulated refund (idempotent replay)
        exec_first = client.post(
            f"/api/v1/refunds/{case_id}/execute",
            headers={**maker_hdr, "Idempotency-Key": "e2e-mc-exec-1"},
        )
        exec_replay = client.post(
            f"/api/v1/refunds/{case_id}/execute",
            headers={**maker_hdr, "Idempotency-Key": "e2e-mc-exec-1"},
        )
        assert exec_first.status_code == 200, exec_first.text
        assert exec_replay.status_code == 200
        assert exec_first.json() == exec_replay.json()
        assert exec_first.json()["new_cumulative_refunded_cents"] == 7500000

        # 8. Verify case CLOSED + full hash-chained audit trail
        detail = client.get(f"/api/v1/refunds/cases/{case_id}", headers=maker_hdr)
        assert detail.status_code == 200
        assert detail.json()["case"]["status"] == "CLOSED"
        assert detail.json()["hash_chain_valid"] is True
        event_types = [ev["event_type"] for ev in detail.json()["audit_events"]]
        assert "CASE_CREATED" in event_types
        assert "APPROVAL_REQUESTED" in event_types
        assert "APPROVAL_DECIDED" in event_types
        assert "REFUND_POSTED" in event_types


def test_refund_workflow_e2e_rejected_and_counterparty_confirmed(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "EVIDENCE_DIR", str(tmp_path))
    _seed_synthetic_payments()

    set_ev = EvidenceService.store_and_verify(
        "PAY-E2E-SET",
        "settled-receipt.pdf",
        _minimal_pdf("INV-SET-01 PAY-E2E-SET USD 800.00 PAID"),
    )
    assert set_ev["verified"] is True

    with TestClient(app) as client:
        maker_hdr = {"Authorization": f"Bearer {_login(client, 'ops_maker')}"}

        # Scenario B: Rejected discretionary GOODS refund cannot be executed
        rej = client.post(
            "/api/v1/agent/refunds/orchestrate",
            headers=maker_hdr,
            json={
                "payment_id": "PAY-E2E-REJ",
                "channel": "WEB",
                "requested_amount_cents": 50000,
                "reason_code": "DISCRETIONARY",
                "include_policy_search": False,
            },
        )
        assert rej.status_code == 200
        assert rej.json()["outcome"] == "REJECT"
        rej_case_id = rej.json()["case"]["case_id"]
        assert (
            client.post(
                f"/api/v1/refunds/{rej_case_id}/execute",
                headers={**maker_hdr, "Idempotency-Key": "e2e-rej-exec"},
            ).status_code
            == 409
        )

        # Scenario C: Settled payment -> PENDING_COUNTERPARTY -> confirm-return -> APPROVE -> execute
        hold = client.post(
            "/api/v1/agent/refunds/orchestrate",
            headers=maker_hdr,
            json={
                "payment_id": "PAY-E2E-SET",
                "channel": "WEB",
                "requested_amount_cents": 80000,
                "reason_code": "MERCHANT_CANCEL",
                "evidence_refs": [set_ev["evidence_file_name"]],
                "include_policy_search": False,
            },
        )
        assert hold.status_code == 200
        assert hold.json()["outcome"] == "PENDING_COUNTERPARTY"
        set_case_id = hold.json()["case"]["case_id"]

        confirm = client.post(
            f"/api/v1/refunds/{set_case_id}/confirm-return",
            headers=maker_hdr,
            json={
                "external_recall_reference": "REC-E2E-9001",
                "confirmation_note": "Counterparty return settled",
            },
        )
        assert confirm.status_code == 200

        recheck = client.post(
            "/api/v1/agent/refunds/orchestrate",
            headers=maker_hdr,
            json={
                "payment_id": "PAY-E2E-SET",
                "case_id": set_case_id,
                "channel": "WEB",
                "requested_amount_cents": 80000,
                "reason_code": "MERCHANT_CANCEL",
                "evidence_refs": [set_ev["evidence_file_name"]],
                "include_policy_search": False,
            },
        )
        assert recheck.status_code == 200
        assert recheck.json()["outcome"] == "APPROVE"

        executed = client.post(
            f"/api/v1/refunds/{set_case_id}/execute",
            headers={**maker_hdr, "Idempotency-Key": "e2e-set-exec"},
        )
        assert executed.status_code == 200
        audit = client.get(f"/api/v1/refunds/{set_case_id}/audit", headers=maker_hdr)
        assert audit.status_code == 200
        assert audit.json()["hash_chain_valid"] is True
        assert any(e["event_type"] == "COUNTERPARTY_CONFIRMED" for e in audit.json()["events"])
        assert any(e["event_type"] == "REFUND_POSTED" for e in audit.json()["events"])
