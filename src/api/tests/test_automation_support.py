import sqlite3
from datetime import datetime

from openpyxl import Workbook

from db.connection import get_db_connection
from scripts.load_data import load_data
from services.audit_service import AuditService
from schemas.payment import PaymentDetails
from schemas.refund import DecisionState, ReasonCode
from services.guardrail_service import DeterministicGuardrailService


def test_audit_events_are_append_only():
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO refund_cases
                (case_id, payment_id, requester_id, channel, request_time,
                 requested_amount_cents, reason_code, decision_state)
            VALUES ('CASE-AUDIT', 'PAY-EXEC', 'USR-MAKER-01', 'WEB',
                    '2026-12-20T12:00:00+00:00', 1000, 'MERCHANT_CANCEL', 'APPROVE')
            """
        )
        AuditService.append_event(
            conn, "CASE-AUDIT", "USR-MAKER-01", "CASE_CREATED", {"payment_id": "PAY-EXEC"}
        )
        conn.commit()
        try:
            conn.execute("UPDATE audit_events SET actor = 'tampered'")
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("Audit event update was not blocked")
    finally:
        conn.close()


def test_excel_seed_is_repeatable_and_localizes_naive_payment_times(tmp_path):
    workbook_path = tmp_path / "payments.xlsx"
    workbook = Workbook()
    customers = workbook.active
    customers.title = "customers"
    customers.append([
        "customer_id", "full_name", "segment", "kyc_status",
        "account_status", "sanctions_flag", "fraud_risk_score",
    ])
    customers.append(["CUST-XLSX", "Workbook Customer", "RET", "VERIFIED", "ACTIVE", 0, 0])
    payments = workbook.create_sheet("payments")
    payment_columns = [
        "payment_id", "customer_id", "channel", "type_code", "purpose_code",
        "amount_cents", "currency", "fx_reference_rate", "origin_country",
        "destination_country", "beneficiary_id", "beneficiary_name",
        "execution_time", "settlement_status", "payment_status",
        "original_fees_cents", "cumulative_refunded_cents", "policy_version",
    ]
    payments.append(payment_columns)
    payments.append([
        "PAY-XLSX", "CUST-XLSX", "WEB", "P04", "GOODS", 12000, "USD", "1",
        "United States", "United States", "BEN-X", "Test Merchant",
        datetime(2026, 1, 15, 12, 0), "PENDING", "PAID", 0, 0, "v0.4",
    ])
    workbook.save(workbook_path)

    db_path = tmp_path / "import.db"
    load_data(db_path, workbook_path)
    load_data(db_path, workbook_path)

    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT execution_time FROM payments WHERE payment_id = 'PAY-XLSX'"
        ).fetchone()
        count = conn.execute(
            "SELECT COUNT(*) FROM payments WHERE payment_id = 'PAY-XLSX'"
        ).fetchone()[0]
        assert row[0].endswith("-05:00")
        assert count == 1
    finally:
        conn.close()


def test_synthetic_sample_import_normalizes_all_records_and_preserves_scenarios(tmp_path):
    sample_dir = tmp_path / "sample"
    sample_dir.mkdir()
    payment_headers = [
        "Payment_ID", "Customer_ID", "Payment_Type", "Segment", "Channel",
        "Currency", "Original_Amount", "Amount_USD_Equivalent", "Purpose",
        "Destination_Country", "Beneficiary_ID", "Beneficiary_Name",
        "Execution_Timestamp", "Settlement_Status", "Payment_Status",
        "Original_FX_Rate_to_USD", "Cumulative_Refund_Amount",
        "Sanctions_Match_Indicator", "Legal_Freeze_Indicator", "Fraud_Indicator",
        "Data_Quality_Flag",
    ]
    payment_workbook = Workbook()
    payments = payment_workbook.active
    payments.title = "Payment Records"
    payments.append(payment_headers)
    sample_payments = [
        ["PAY-SAMPLE-1", "CUST-SAMPLE", "P01", "SME", "WEB", "GBP", 10, 12.7,
         "MISSING", "US", None, None, "2026-12-01 12:00:00", "NOT_SETTLED",
         "PENDING", 1.27, 0, "N", "N", "N", "FX_REFERENCE_MISSING"],
        ["PAY-SAMPLE-2", "CUST-SAMPLE", "P04", "RET", "WEB", "USD", 20, 20,
         "GOODS", "US", "BEN-SAMPLE", "Sample Merchant",
         "2026-12-01 12:00:00", "SETTLED", "SETTLED", 1, 0, "N", "N", "N"],
        ["PAY-SAMPLE-3", "CUST-SAMPLE", "P04", "RET", "WEB", "USD", 30, 30,
         "GOODS", "US", "BEN-SAMPLE", "Sample Merchant",
         "2026-12-01 12:00:00", "SETTLED", "SETTLED", 1, 0, "N", "N", "N"],
    ]
    for row in sample_payments:
        payments.append(row)
    payment_workbook.save(sample_dir / "Bank_Synthetic_Payment_Records.xlsx")

    case_workbook = Workbook()
    cases = case_workbook.active
    cases.title = "10K Refund Test Cases"
    case_headers = [
        "Payment_ID", "Expected_Decision", "Generated_Request_Timestamp",
        "Generated_Refund_Reason", "Generated_Requested_Amount",
        "Generated_Requested_Currency", "Expected_Action",
        "Policy_Rule_References", "Decision_Rationale",
    ]
    cases.append(case_headers)
    for payment in sample_payments:
        cases.append([
            payment[0], "PENDING_EVIDENCE", "2026-12-02 12:00:00",
            "Synthetic request", 5, "USD", "Request evidence",
            "Section 10", "Purpose is missing",
        ])
    case_workbook.save(sample_dir / "Bank_Test_Cases.xlsx")

    db_path = tmp_path / "sample.db"
    summary = load_data(db_path, sample_dir=sample_dir)
    assert summary == {
        "customers": 1,
        "payments": 3,
        "synthetic_test_cases": 3,
    }
    load_data(db_path, sample_dir=sample_dir)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        customer = conn.execute(
            "SELECT segment, kyc_status FROM customers WHERE customer_id = 'CUST-SAMPLE'"
        ).fetchone()
        assert tuple(customer) == ("RET", "PENDING")
        payment_row = conn.execute(
            "SELECT * FROM payments WHERE payment_id = 'PAY-SAMPLE-1'"
        ).fetchone()
        payment = PaymentDetails.model_validate(dict(payment_row))
        assert payment.purpose_code.value == "MISSING"
        assert payment.settlement_status.value == "NOT_SETTLED"
        assert payment.beneficiary_id is None
        assert payment.origin_country == "US"
        assert payment.fx_reference_rate == "1.27"
        assert conn.execute(
            "SELECT COUNT(*) FROM payments WHERE payment_id LIKE 'PAY-SAMPLE-%'"
        ).fetchone()[0] == 3
        scenario = conn.execute(
            "SELECT expected_decision, source_row_json FROM synthetic_test_cases "
            "WHERE scenario_id = 'SYN-PAY-SAMPLE-1'"
        ).fetchone()
        assert scenario["expected_decision"] == "PENDING_EVIDENCE"
        assert "Generated_Refund_Reason" in scenario["source_row_json"]
    finally:
        conn.close()

    purpose_result = DeterministicGuardrailService._check_purpose_overrides(
        "MISSING", ReasonCode.DISCRETIONARY
    )
    assert purpose_result["target_state"] == DecisionState.PENDING_EVIDENCE
