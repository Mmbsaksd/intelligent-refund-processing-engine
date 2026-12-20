"""Comprehensive tests for Policy v0.4 gap fixes, orchestration, evaluator, and ontology."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend_config import settings
from db.connection import get_db_connection
from main import app
from schemas.auth import AuthContext, UserRole
from schemas.orchestration import OrchestrateRefundRequest
from schemas.payment import (
    Channel,
    PaymentDetails,
    PaymentType,
    PurposeCode,
    SettlementStatus,
)
from schemas.refund import DecisionState, ReasonCode
from services.evidence_service import EvidenceService
from services.guardrail_service import DeterministicGuardrailService
from src.engine.decision_orchestrator import RefundDecisionOrchestrator
from src.engine.evaluator import EvaluationFixture, RefundEngineEvaluator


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


def _payment(
    *,
    payment_id: str = "PAY-GAP",
    customer_id: str = "CUST-001",
    type_code: PaymentType = PaymentType.P04,
    channel: Channel = Channel.WEB,
    purpose_code: PurposeCode = PurposeCode.GOODS,
    amount_cents: int = 1200000,
    cumulative_refunded_cents: int = 0,
    currency: str = "USD",
    fx_reference_rate: str = "1.0",
    settlement_status: SettlementStatus = SettlementStatus.PENDING,
    days_ago: int = 2,
) -> PaymentDetails:
    return PaymentDetails(
        payment_id=payment_id,
        customer_id=customer_id,
        channel=channel,
        type_code=type_code,
        purpose_code=purpose_code,
        amount_cents=amount_cents,
        currency=currency,
        fx_reference_rate=fx_reference_rate,
        origin_country="United States",
        destination_country="United States",
        beneficiary_id="BEN-GAP-01",
        beneficiary_name="Demo Merchant",
        execution_time=datetime.now(timezone.utc) - timedelta(days=days_ago),
        settlement_status=settlement_status,
        payment_status="PAID",
        cumulative_refunded_cents=cumulative_refunded_cents,
    )


def _minimal_pdf_bytes(text: str) -> bytes:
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
    out.extend(f"xref\n0 {len(offsets)}\n".encode("latin-1"))
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "latin-1"
        )
    )
    return bytes(out)


def test_gap01_unsupported_type_channel_fails_closed():
    payment = _payment(type_code=PaymentType.P02, channel=Channel.MOBILE)
    result = DeterministicGuardrailService.run_guardrails(
        case_id="CASE-GAP01",
        payment_details=payment,
        proposed_decision_state=DecisionState.APPROVE,
        proposed_amount_cents=10000,
        reason_code=ReasonCode.MERCHANT_CANCEL,
    )
    assert result.passed is False
    assert result.final_decision_state == DecisionState.REJECT
    assert any(v.rule_id == "REF-MAT-01" for v in result.violations)


def test_gap02_cumulative_product_ceiling_is_enforced():
    # P04 ceiling is $10,000. Prior refunded $9,000 + new $2,000 = $11,000 > $10,000
    payment = _payment(
        type_code=PaymentType.P04,
        channel=Channel.WEB,
        amount_cents=1500000,
        cumulative_refunded_cents=900000,
    )
    result = DeterministicGuardrailService.run_guardrails(
        case_id="CASE-GAP02",
        payment_details=payment,
        proposed_decision_state=DecisionState.APPROVE,
        proposed_amount_cents=200000,
        reason_code=ReasonCode.MERCHANT_CANCEL,
    )
    assert result.passed is False
    assert result.final_decision_state == DecisionState.REJECT
    assert any(v.rule_id == "REF-FIN-03" for v in result.violations)


def test_gap03_evidence_is_required_before_approve():
    payment = _payment(amount_cents=50000)
    missing = DeterministicGuardrailService.run_guardrails(
        case_id="CASE-GAP03-MISSING",
        payment_details=payment,
        proposed_decision_state=DecisionState.APPROVE,
        proposed_amount_cents=50000,
        reason_code=ReasonCode.MERCHANT_CANCEL,
        evidence_refs=[],
        require_evidence=True,
    )
    assert missing.passed is False
    assert missing.final_decision_state == DecisionState.PENDING_EVIDENCE
    assert any(v.rule_id == "REF-EVID-01" for v in missing.violations)

    present = DeterministicGuardrailService.run_guardrails(
        case_id="CASE-GAP03-OK",
        payment_details=payment,
        proposed_decision_state=DecisionState.APPROVE,
        proposed_amount_cents=50000,
        reason_code=ReasonCode.MERCHANT_CANCEL,
        evidence_refs=["receipt.pdf"],
        require_evidence=True,
    )
    assert present.passed is True
    assert present.final_decision_state == DecisionState.APPROVE


def test_gap04_goods_and_services_reject_discretionary():
    for purpose in (PurposeCode.GOODS, PurposeCode.SERVICES):
        payment = _payment(purpose_code=purpose, amount_cents=50000)
        result = DeterministicGuardrailService.run_guardrails(
            case_id=f"CASE-GAP04-{purpose.value}",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=50000,
            reason_code=ReasonCode.DISCRETIONARY,
        )
        assert result.final_decision_state == DecisionState.REJECT
        assert any(v.rule_id == "REF-PUR-01" for v in result.violations)


def test_gap05_processing_error_and_statutory_remedy_override_deadline():
    for reason in (ReasonCode.PROCESSING_ERROR, ReasonCode.STATUTORY_REMEDY):
        payment = _payment(amount_cents=50000, days_ago=25)
        result = DeterministicGuardrailService.run_guardrails(
            case_id=f"CASE-GAP05-{reason.value}",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=50000,
            reason_code=reason,
            evidence_refs=["error-log.pdf"],
            require_evidence=True,
        )
        assert result.final_decision_state == DecisionState.APPROVE
        assert not any(v.rule_id == "REF-TIME-01" for v in result.violations)


def test_gap07_high_fraud_risk_and_frozen_account_route_to_compliance():
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO customers
                (customer_id, full_name, segment, kyc_status, account_status, sanctions_flag, fraud_risk_score)
            VALUES
                ('CUST-FRAUD', 'High Risk', 'RET', 'VERIFIED', 'ACTIVE', 0, 0.85),
                ('CUST-FROZEN', 'Frozen Acc', 'RET', 'VERIFIED', 'FROZEN', 0, 0.1)
            """
        )
        conn.commit()
    finally:
        conn.close()

    high_risk = DeterministicGuardrailService.run_guardrails(
        case_id="CASE-RISK",
        payment_details=_payment(customer_id="CUST-FRAUD", amount_cents=50000),
        proposed_decision_state=DecisionState.APPROVE,
        proposed_amount_cents=50000,
        reason_code=ReasonCode.MERCHANT_CANCEL,
    )
    assert high_risk.final_decision_state == DecisionState.REFER_COMPLIANCE
    assert any(v.rule_id == "REF-RISK-01" for v in high_risk.violations)

    frozen = DeterministicGuardrailService.run_guardrails(
        case_id="CASE-FROZEN",
        payment_details=_payment(customer_id="CUST-FROZEN", amount_cents=50000),
        proposed_decision_state=DecisionState.APPROVE,
        proposed_amount_cents=50000,
        reason_code=ReasonCode.MERCHANT_CANCEL,
    )
    assert frozen.final_decision_state == DecisionState.REFER_COMPLIANCE
    assert any(v.rule_id == "REF-ACC-01" for v in frozen.violations)


def test_gap06_confirm_counterparty_return_advances_settled_case():
    recent_exec = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO payments
                (payment_id, customer_id, channel, type_code, purpose_code, amount_cents,
                 currency, fx_reference_rate, origin_country, destination_country,
                 beneficiary_id, beneficiary_name, execution_time, settlement_status,
                 payment_status)
            VALUES ('PAY-SETTLED-GAP', 'CUST-001', 'WEB', 'P04', 'GOODS', 50000,
                    'USD', '1', 'United States', 'United States', 'BEN-1',
                    'Merchant', ?, 'SETTLED', 'SETTLED')
            """,
            (recent_exec,),
        )
        conn.commit()
    finally:
        conn.close()

    with TestClient(app) as client:
        agent_headers = {"Authorization": f"Bearer {_login(client, 'ai_agent_service')}"}
        maker_headers = {"Authorization": f"Bearer {_login(client, 'ops_maker')}"}

        created = client.post(
            "/api/v1/refunds/cases",
            headers=agent_headers,
            json={
                "payment_id": "PAY-SETTLED-GAP",
                "requester_id": "ignored",
                "channel": "WEB",
                "requested_amount_cents": 50000,
                "reason_code": "MERCHANT_CANCEL",
                "evidence_refs": ["verified.pdf"],
            },
        )
        assert created.status_code == 200
        case_id = created.json()["case_id"]

        # Agent cannot confirm counterparty return
        denied = client.post(
            f"/api/v1/refunds/{case_id}/confirm-return",
            headers=agent_headers,
            json={"external_recall_reference": "REC-123"},
        )
        assert denied.status_code == 403

        # Before confirmation -> PENDING_COUNTERPARTY
        first_val = client.post(
            f"/api/v1/refunds/{case_id}/validate",
            headers=agent_headers,
            json={
                "proposed_decision_state": "APPROVE",
                "proposed_amount_cents": 50000,
                "reason_code": "MERCHANT_CANCEL",
            },
        )
        assert first_val.status_code == 200
        assert first_val.json()["final_decision_state"] == "PENDING_COUNTERPARTY"

        # Staff confirms return funds
        confirmed = client.post(
            f"/api/v1/refunds/{case_id}/confirm-return",
            headers=maker_headers,
            json={
                "external_recall_reference": "REC-12345",
                "confirmation_note": "Funds received in nostro account",
            },
        )
        assert confirmed.status_code == 200
        assert confirmed.json()["return_funds_confirmed"] is True
        assert confirmed.json()["external_recall_reference"] == "REC-12345"

        # After confirmation -> APPROVE
        second_val = client.post(
            f"/api/v1/refunds/{case_id}/validate",
            headers=agent_headers,
            json={
                "proposed_decision_state": "APPROVE",
                "proposed_amount_cents": 50000,
                "reason_code": "MERCHANT_CANCEL",
            },
        )
        assert second_val.status_code == 200
        assert second_val.json()["final_decision_state"] == "APPROVE"

        audit = client.get(f"/api/v1/refunds/{case_id}/audit", headers=maker_headers)
        assert audit.status_code == 200
        assert audit.json()["hash_chain_valid"] is True
        assert any(
            ev["event_type"] == "COUNTERPARTY_CONFIRMED" for ev in audit.json()["events"]
        )


def test_gap08_and_orchestrator_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "EVIDENCE_DIR", str(tmp_path))
    recent_exec = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO payments
                (payment_id, customer_id, channel, type_code, purpose_code, amount_cents,
                 currency, fx_reference_rate, origin_country, destination_country,
                 beneficiary_id, beneficiary_name, execution_time, settlement_status,
                 payment_status)
            VALUES ('PAY-ORCH-1', 'CUST-001', 'WEB', 'P04', 'GOODS', 50000,
                    'USD', '1', 'United States', 'United States', 'BEN-9',
                    'Acme Merchant', ?, 'PENDING', 'PAID')
            """,
            (recent_exec,),
        )
        conn.commit()
    finally:
        conn.close()

    # Upload real PDF receipt (GAP-08 verifies tx id, amount, status, currency, invoice ref)
    pdf_bytes = _minimal_pdf_bytes("INV-2026-001 PAY-ORCH-1 USD 500.00 PAID")
    pdf_result = EvidenceService.store_and_verify("PAY-ORCH-1", "receipt.pdf", pdf_bytes)
    assert pdf_result["verified"] is True
    assert pdf_result["matches"]["currency"] is True
    assert pdf_result["matches"]["invoice_reference"] is True
    pdf_name = pdf_result["evidence_file_name"]

    # Upload PNG (remains unverified -> must fail closed in orchestrator)
    png_result = EvidenceService.store_and_verify(
        "PAY-ORCH-1", "shot.png", b"\x89PNG\r\n\x1a\nfake"
    )
    assert png_result["verified"] is False
    png_name = png_result["evidence_file_name"]

    orchestrator = RefundDecisionOrchestrator(
        policy_query_fn=lambda q, top_k, authorization_context=None: {
            "status": "answered",
            "answer": "P04 merchant cancellations within 15 days are eligible [S1].",
            "sources": [{"chunk_id": "c-1", "source_name": "policy-v04.pdf"}],
        }
    )
    agent_ctx = AuthContext(
        user_id="USR-AGENT-01",
        username="ai_agent_service",
        role=UserRole.AI_AGENT_SERVICE,
    )

    # Unverified PNG fails closed to PENDING_EVIDENCE
    png_outcome = orchestrator.orchestrate(
        OrchestrateRefundRequest(
            payment_id="PAY-ORCH-1",
            channel="WEB",
            requested_amount_cents=50000,
            reason_code=ReasonCode.MERCHANT_CANCEL,
            evidence_refs=[png_name],
        ),
        agent_ctx,
    )
    assert png_outcome.ok is True
    assert png_outcome.outcome == "PENDING_EVIDENCE"
    assert png_outcome.executed_payout is False
    assert png_outcome.policy_advisory is not None
    assert png_outcome.policy_advisory.status == "answered"

    # Re-evaluating the same open case with verified PDF upgrades proposal to APPROVE
    pdf_outcome = orchestrator.orchestrate(
        OrchestrateRefundRequest(
            payment_id="PAY-ORCH-1",
            case_id=png_outcome.case.case_id,
            channel="WEB",
            requested_amount_cents=50000,
            reason_code=ReasonCode.MERCHANT_CANCEL,
            evidence_refs=[pdf_name],
        ),
        agent_ctx,
    )
    assert pdf_outcome.ok is True
    assert pdf_outcome.outcome == "APPROVE"
    assert pdf_outcome.executed_payout is False
    assert "verify_evidence" in pdf_outcome.steps_executed
    assert "search_refund_policy" in pdf_outcome.steps_executed


def test_orchestrate_rest_endpoint_gracefully_handles_offline_neo4j(monkeypatch):
    def _offline(*args, **kwargs):
        raise RuntimeError("Neo4j offline in unit test")

    monkeypatch.setattr(
        "services.policy_knowledge_service.PolicyKnowledgeService.query",
        staticmethod(_offline),
    )
    with TestClient(app) as client:
        agent_headers = {"Authorization": f"Bearer {_login(client, 'ai_agent_service')}"}
        response = client.post(
            "/api/v1/agent/refunds/orchestrate",
            headers=agent_headers,
            json={
                "payment_id": "PAY-EXEC",
                "channel": "WEB",
                "requested_amount_cents": 10000,
                "reason_code": "MERCHANT_CANCEL",
                "include_policy_search": True,
            },
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["executed_payout"] is False
    assert body["outcome"] == "REJECT"  # PAY-EXEC is older than 15-day P04 window
    assert body["policy_advisory"]["status"] == "unavailable"


def test_evaluator_computes_metrics_offline():
    recent_exec = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO payments
                (payment_id, customer_id, channel, type_code, purpose_code, amount_cents,
                 currency, fx_reference_rate, origin_country, destination_country,
                 beneficiary_id, beneficiary_name, execution_time, settlement_status,
                 payment_status)
            VALUES ('PAY-EVAL-1', 'CUST-001', 'WEB', 'P04', 'GOODS', 50000,
                    'USD', '1', 'United States', 'United States', 'BEN-E',
                    'Merchant', ?, 'PENDING', 'PAID')
            """,
            (recent_exec,),
        )
        conn.commit()
    finally:
        conn.close()

    report = RefundEngineEvaluator.evaluate(
        [
            EvaluationFixture(
                scenario_id="S-1",
                payment_id="PAY-EVAL-1",
                expected_decision="APPROVE",
                reason_code=ReasonCode.MERCHANT_CANCEL,
                evidence_refs=["r.pdf"],
                require_evidence=True,
            ),
            EvaluationFixture(
                scenario_id="S-2",
                payment_id="PAY-EVAL-1",
                expected_decision="REJECT",
                reason_code=ReasonCode.DISCRETIONARY,
            ),
        ]
    )
    assert report.total_scenarios == 2
    assert report.matched_scenarios == 2
    assert report.accuracy == 1.0
    assert report.false_auto_approve_count == 0
    assert report.missed_compliance_count == 0


def test_ontology_graph_module_imports_cleanly():
    import src.ontology.graph as ontology_graph

    assert "Bank" in ontology_graph.ALLOWED_NODES
    assert "REFUNDS_TRANSACTION" in ontology_graph.ALLOWED_RELATIONSHIPS
