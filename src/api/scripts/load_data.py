import argparse
import json
import os
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

from services.auth_service import AuthService
from backend_config import settings

DEFAULT_DB = Path(settings.DB_PATH)
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "demo-password")
ROLES = (
    ("USR-CUST-01", "customer_demo", "CUSTOMER", "CUST-DEMO-01"),
    ("USR-MAKER-01", "ops_maker", "OPS_MAKER", None),
    ("USR-CHECK-01", "ops_checker", "OPS_CHECKER", None),
    ("USR-MGR-01", "ops_manager", "OPS_MANAGER", None),
    ("USR-COMP-01", "compliance_officer", "COMPLIANCE_OFFICER", None),
    ("USR-AGENT-01", "ai_agent_service", "AI_AGENT_SERVICE", None),
)


def seed_demo_data(conn: sqlite3.Connection) -> None:
    conn.executemany(
        """
        INSERT INTO users (user_id, username, password_hash, role, linked_customer_id)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO NOTHING
        """,
        [
            (uid, name, AuthService.get_password_hash(DEMO_PASSWORD), role, customer_id)
            for uid, name, role, customer_id in ROLES
        ],
    )
    conn.execute(
        """
        INSERT INTO customers
            (customer_id, full_name, segment, kyc_status, account_status, sanctions_flag, fraud_risk_score)
        VALUES ('CUST-DEMO-01', 'Demo Customer', 'RET', 'VERIFIED', 'ACTIVE', 0, 0)
        ON CONFLICT(customer_id) DO NOTHING
        """
    )
    conn.execute(
        """
        INSERT INTO payments
            (payment_id, customer_id, channel, type_code, purpose_code, amount_cents,
             currency, fx_reference_rate, origin_country, destination_country,
             beneficiary_id, beneficiary_name, execution_time, settlement_status,
             payment_status, original_fees_cents, cumulative_refunded_cents, policy_version)
        VALUES
            ('PAY-DEMO-01', 'CUST-DEMO-01', 'WEB', 'P04', 'GOODS', 50000,
             'USD', '1', 'United States', 'United States', 'BEN-1001',
             'Demo Merchant', ?, 'PENDING', 'PAID', 0, 0, 'v0.4')
        ON CONFLICT(payment_id) DO NOTHING
        """,
        (datetime.now().astimezone().isoformat(),),
    )


def _insert_workbook_rows(conn: sqlite3.Connection, workbook_path: Path) -> None:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("Install openpyxl to import Excel workbooks") from exc

    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    specs = {
        "customers": (
            ("customer_id", "full_name", "segment", "kyc_status", "account_status",
             "sanctions_flag", "fraud_risk_score"),
            "customers",
        ),
        "payments": (
            ("payment_id", "customer_id", "channel", "type_code", "purpose_code",
             "amount_cents", "currency", "fx_reference_rate", "origin_country",
             "destination_country", "beneficiary_id", "beneficiary_name",
             "execution_time", "settlement_status", "payment_status",
             "original_fees_cents", "cumulative_refunded_cents", "policy_version"),
            "payments",
        ),
    }
    try:
        for sheet_name, (columns, table) in specs.items():
            if sheet_name not in workbook.sheetnames:
                raise ValueError(f"Workbook is missing the '{sheet_name}' sheet")
            rows = workbook[sheet_name].iter_rows(values_only=True)
            headers = next(rows, None)
            if headers is None or tuple(headers) != columns:
                raise ValueError(
                    f"{sheet_name} sheet headers must exactly match: {', '.join(columns)}"
                )
            placeholders = ", ".join("?" for _ in columns)
            names = ", ".join(columns)
            values = []
            for row in rows:
                if not any(value is not None for value in row):
                    continue
                record = dict(zip(columns, row))
                if "execution_time" in record and isinstance(record["execution_time"], datetime):
                    timestamp = record["execution_time"]
                    if timestamp.tzinfo is None:
                        timestamp = timestamp.replace(tzinfo=ZoneInfo(settings.BANK_TIMEZONE))
                    record["execution_time"] = timestamp.isoformat()
                if table == "payments":
                    record.setdefault("original_fees_cents", 0)
                    record.setdefault("cumulative_refunded_cents", 0)
                    record.setdefault("policy_version", "v0.4")
                if table == "customers":
                    record.setdefault("sanctions_flag", 0)
                    record.setdefault("fraud_risk_score", 0.0)
                values.append(tuple(record.get(column) for column in columns))
            updates = ", ".join(
                f"{column} = excluded.{column}" for column in columns[1:]
            )
            conn.executemany(
                f"INSERT INTO {table} ({names}) VALUES ({placeholders}) "
                f"ON CONFLICT({columns[0]}) DO UPDATE SET {updates}",
                values,
            )
    finally:
        workbook.close()


def _read_sheet_records(workbook_path: Path, sheet_name: str) -> list[dict]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("Install openpyxl to import Excel workbooks") from exc

    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    try:
        if sheet_name not in workbook.sheetnames:
            raise ValueError(f"{workbook_path.name} is missing the '{sheet_name}' sheet")
        rows = workbook[sheet_name].iter_rows(values_only=True)
        headers = next(rows, None)
        if not headers or len(headers) != len(set(headers)):
            raise ValueError(f"{sheet_name} must have a unique header row")
        records = []
        for row in rows:
            if not any(value is not None for value in row):
                continue
            records.append({
                header: value
                for header, value in zip(headers, row)
                if header is not None
            })
        return records
    finally:
        workbook.close()


def _required_columns(records: list[dict], required: set[str], sheet_name: str) -> None:
    if not records:
        raise ValueError(f"{sheet_name} does not contain any data rows")
    missing = required - records[0].keys()
    if missing:
        raise ValueError(
            f"{sheet_name} is missing required columns: {', '.join(sorted(missing))}"
        )


def _money_to_cents(value: object, field_name: str, *, optional: bool = False) -> int | None:
    if value is None and optional:
        return None
    try:
        amount = Decimal(str(value)) * 100
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field_name} must be a decimal amount, got {value!r}") from exc
    if not amount.is_finite() or amount != amount.to_integral_value():
        raise ValueError(f"{field_name} must have at most two decimal places, got {value!r}")
    return int(amount)


def _timestamp_to_iso(value: object, field_name: str) -> str:
    if isinstance(value, datetime):
        timestamp = value
    elif isinstance(value, str):
        try:
            timestamp = datetime.fromisoformat(value.strip())
        except ValueError as exc:
            raise ValueError(f"{field_name} must be an ISO-compatible timestamp") from exc
    else:
        raise ValueError(f"{field_name} must be a datetime or timestamp string")
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=ZoneInfo(settings.BANK_TIMEZONE))
    return timestamp.isoformat()


def _flag_is_true(value: object) -> bool:
    return str(value or "").strip().upper() in {"Y", "YES", "1", "TRUE"}


def _insert_synthetic_sample(
    conn: sqlite3.Connection,
    sample_dir: Path,
) -> dict[str, int]:
    payment_files = sorted(sample_dir.glob("*Synthetic_Payment_Records*.xlsx"))
    case_files = sorted(sample_dir.glob("*Test_Cases*.xlsx"))
    if len(payment_files) != 1 or len(case_files) != 1:
        raise ValueError(
            "Sample directory must contain exactly one '*Synthetic_Payment_Records*.xlsx' "
            "and one '*Test_Cases*.xlsx' workbook"
        )

    payment_records = _read_sheet_records(payment_files[0], "Payment Records")
    test_case_records = _read_sheet_records(case_files[0], "10K Refund Test Cases")
    payment_columns = {
        "Payment_ID", "Customer_ID", "Payment_Type", "Segment", "Channel",
        "Currency", "Original_Amount", "Amount_USD_Equivalent", "Purpose",
        "Destination_Country", "Beneficiary_ID", "Beneficiary_Name",
        "Execution_Timestamp", "Settlement_Status", "Payment_Status",
        "Original_FX_Rate_to_USD", "Cumulative_Refund_Amount",
        "Sanctions_Match_Indicator", "Legal_Freeze_Indicator", "Fraud_Indicator",
    }
    test_case_columns = {
        "Payment_ID", "Expected_Decision", "Generated_Request_Timestamp",
        "Generated_Refund_Reason", "Generated_Requested_Amount",
        "Generated_Requested_Currency", "Expected_Action",
        "Policy_Rule_References", "Decision_Rationale",
    }
    _required_columns(payment_records, payment_columns, "Payment Records")
    _required_columns(test_case_records, test_case_columns, "10K Refund Test Cases")

    payment_by_id = {record["Payment_ID"]: record for record in payment_records}
    if len(payment_by_id) != len(payment_records):
        raise ValueError("Payment Records contains duplicate Payment_ID values")
    test_case_by_id = {record["Payment_ID"]: record for record in test_case_records}
    if len(test_case_by_id) != len(test_case_records):
        raise ValueError("10K Refund Test Cases contains duplicate Payment_ID values")
    if payment_by_id.keys() != test_case_by_id.keys():
        raise ValueError("The payment and test-case workbooks must contain matching Payment_IDs")

    segment_counts: dict[str, Counter] = defaultdict(Counter)
    customer_sanctions: dict[str, bool] = defaultdict(bool)
    customer_fraud: dict[str, float] = defaultdict(float)
    customer_frozen: dict[str, bool] = defaultdict(bool)
    payments = []
    for record in payment_records:
        payment_id = str(record["Payment_ID"]).strip()
        customer_id = str(record["Customer_ID"]).strip()
        segment = str(record["Segment"] or "").strip().upper()
        if not payment_id or not customer_id:
            raise ValueError("Payment_ID and Customer_ID cannot be empty")
        if segment not in {"RET", "PRM", "SME", "CORP", "INST"}:
            raise ValueError(f"Unsupported customer segment {segment!r} in {payment_id}")
        segment_counts[customer_id][segment] += 1
        customer_sanctions[customer_id] |= _flag_is_true(record["Sanctions_Match_Indicator"])
        customer_frozen[customer_id] |= _flag_is_true(record["Legal_Freeze_Indicator"])
        customer_fraud[customer_id] = max(
            customer_fraud[customer_id],
            1.0 if _flag_is_true(record["Fraud_Indicator"]) else 0.0,
        )

        currency = str(record["Currency"]).strip().upper()
        amount_cents = _money_to_cents(record["Original_Amount"], "Original_Amount")
        refunded_cents = _money_to_cents(
            record.get("Cumulative_Refund_Amount") or 0,
            "Cumulative_Refund_Amount",
        )
        if amount_cents is None or amount_cents <= 0 or refunded_cents is None:
            raise ValueError(f"Invalid payment amount in {payment_id}")
        raw_fx = record.get("Original_FX_Rate_to_USD")
        if record.get("Data_Quality_Flag") == "FX_REFERENCE_MISSING":
            raw_fx = None
        if raw_fx is None:
            if currency == "USD":
                raw_fx = "1"
            else:
                usd_amount = record.get("Amount_USD_Equivalent")
                if usd_amount is None:
                    raise ValueError(f"Missing FX rate and USD equivalent in {payment_id}")
                raw_fx = (
                    Decimal(str(usd_amount)) /
                    (Decimal(amount_cents) / Decimal(100))
                )
        try:
            fx_rate = Decimal(str(raw_fx))
        except InvalidOperation as exc:
            raise ValueError(f"Invalid FX rate in {payment_id}") from exc
        if not fx_rate.is_finite() or fx_rate <= 0:
            raise ValueError(f"FX rate must be positive in {payment_id}")

        purpose = str(record.get("Purpose") or "MISSING").strip().upper()
        if purpose not in {
            "GOODS", "SERVICES", "FAMILY", "SUPPLIER", "EDUCATION",
            "MEDICAL", "TAX", "OTHER", "MISSING",
        }:
            purpose = "MISSING"
        settlement = str(record["Settlement_Status"] or "PENDING").strip().upper()
        if settlement not in {
            "PENDING", "SETTLED", "FAILED", "NOT_SETTLED", "IN_PROGRESS", "CANCELLED",
        }:
            settlement = "PENDING"
        payments.append((
            payment_id,
            customer_id,
            str(record["Channel"]).strip().upper(),
            str(record["Payment_Type"]).strip().upper(),
            purpose,
            amount_cents,
            currency,
            format(fx_rate, "f"),
            "US",
            str(record["Destination_Country"]).strip().upper(),
            str(record["Beneficiary_ID"]).strip() if record.get("Beneficiary_ID") else None,
            str(record["Beneficiary_Name"]).strip() if record.get("Beneficiary_Name") else None,
            _timestamp_to_iso(record["Execution_Timestamp"], "Execution_Timestamp"),
            settlement,
            str(record["Payment_Status"] or settlement).strip().upper(),
            0,
            refunded_cents,
            "v0.4",
        ))

    customers = []
    for customer_id, counts in sorted(segment_counts.items()):
        # A conflicting segment has no authoritative source value; use a stable
        # majority and break ties deterministically so repeat imports are identical.
        segment = max(counts.items(), key=lambda item: (item[1], item[0]))[0]
        customers.append((
            customer_id,
            f"Synthetic Customer {customer_id}",
            segment,
            "PENDING",
            "FROZEN" if customer_frozen[customer_id] else "ACTIVE",
            int(customer_sanctions[customer_id]),
            customer_fraud[customer_id],
        ))
    conn.executemany(
        """
        INSERT INTO customers
            (customer_id, full_name, segment, kyc_status, account_status,
             sanctions_flag, fraud_risk_score)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(customer_id) DO UPDATE SET
            full_name=excluded.full_name, segment=excluded.segment,
            kyc_status=excluded.kyc_status, account_status=excluded.account_status,
            sanctions_flag=excluded.sanctions_flag,
            fraud_risk_score=excluded.fraud_risk_score
        """,
        customers,
    )
    conn.executemany(
        """
        INSERT INTO payments
            (payment_id, customer_id, channel, type_code, purpose_code, amount_cents,
             currency, fx_reference_rate, origin_country, destination_country,
             beneficiary_id, beneficiary_name, execution_time, settlement_status,
             payment_status, original_fees_cents, cumulative_refunded_cents, policy_version)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(payment_id) DO UPDATE SET
            customer_id=excluded.customer_id, channel=excluded.channel,
            type_code=excluded.type_code, purpose_code=excluded.purpose_code,
            amount_cents=excluded.amount_cents, currency=excluded.currency,
            fx_reference_rate=excluded.fx_reference_rate,
            origin_country=excluded.origin_country,
            destination_country=excluded.destination_country,
            beneficiary_id=excluded.beneficiary_id,
            beneficiary_name=excluded.beneficiary_name,
            execution_time=excluded.execution_time,
            settlement_status=excluded.settlement_status,
            payment_status=excluded.payment_status,
            original_fees_cents=excluded.original_fees_cents,
            cumulative_refunded_cents=excluded.cumulative_refunded_cents,
            policy_version=excluded.policy_version
        """,
        payments,
    )

    scenarios = []
    for record in test_case_records:
        payment_id = str(record["Payment_ID"]).strip()
        amount_cents = _money_to_cents(
            record.get("Generated_Requested_Amount"),
            "Generated_Requested_Amount",
            optional=True,
        )
        source_json = json.dumps(
            record,
            sort_keys=True,
            default=lambda value: value.isoformat() if isinstance(value, datetime) else str(value),
        )
        scenarios.append((
            f"SYN-{payment_id}",
            payment_id,
            str(record["Expected_Decision"]).strip().upper(),
            _timestamp_to_iso(record["Generated_Request_Timestamp"], "Generated_Request_Timestamp")
            if record.get("Generated_Request_Timestamp") else None,
            record.get("Generated_Refund_Reason"),
            amount_cents,
            record.get("Generated_Requested_Currency"),
            record.get("Expected_Action"),
            record.get("Policy_Rule_References"),
            record.get("Decision_Rationale"),
            case_files[0].name,
            source_json,
        ))
    conn.executemany(
        """
        INSERT INTO synthetic_test_cases
            (scenario_id, payment_id, expected_decision, generated_request_timestamp,
             generated_refund_reason, generated_requested_amount_cents,
             generated_requested_currency, expected_action, policy_rule_references,
             decision_rationale, source_file, source_row_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(scenario_id) DO UPDATE SET
            payment_id=excluded.payment_id,
            expected_decision=excluded.expected_decision,
            generated_request_timestamp=excluded.generated_request_timestamp,
            generated_refund_reason=excluded.generated_refund_reason,
            generated_requested_amount_cents=excluded.generated_requested_amount_cents,
            generated_requested_currency=excluded.generated_requested_currency,
            expected_action=excluded.expected_action,
            policy_rule_references=excluded.policy_rule_references,
            decision_rationale=excluded.decision_rationale,
            source_file=excluded.source_file,
            source_row_json=excluded.source_row_json
        """,
        scenarios,
    )
    return {
        "customers": len(customers),
        "payments": len(payments),
        "synthetic_test_cases": len(scenarios),
    }


def load_data(
    db_path: Path,
    workbook_path: Path | None = None,
    sample_dir: Path | None = None,
) -> dict[str, int]:
    schema_path = Path(__file__).resolve().parents[1] / "db" / "schema.sql"
    conn = sqlite3.connect(db_path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.executescript(schema_path.read_text(encoding="utf-8"))
        seed_demo_data(conn)
        if workbook_path:
            _insert_workbook_rows(conn, workbook_path)
        result = _insert_synthetic_sample(conn, sample_dir) if sample_dir else {}
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize and seed refund processing data")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument("--workbook", type=Path)
    sources.add_argument("--sample-dir", type=Path)
    args = parser.parse_args()
    if args.workbook and not args.workbook.is_file():
        parser.error(f"Workbook not found: {args.workbook}")
    if args.sample_dir and not args.sample_dir.is_dir():
        parser.error(f"Sample directory not found: {args.sample_dir}")
    summary = load_data(args.db, args.workbook, args.sample_dir)
    if summary:
        print(
            "Imported synthetic sample: "
            + ", ".join(f"{count} {table}" for table, count in summary.items())
        )


if __name__ == "__main__":
    main()
