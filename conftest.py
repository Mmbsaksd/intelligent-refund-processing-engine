import os
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent / "src" / "api"
sys.path.insert(0, str(BACKEND_DIR))
_test_data_dir = tempfile.TemporaryDirectory(prefix="refund-engine-tests-")
os.environ["DB_PATH"] = str(Path(_test_data_dir.name) / "tests.db")


@pytest.fixture(autouse=True)
def initialized_test_database():
    from db.connection import get_db_connection
    from scripts.load_data import seed_demo_data

    db_path = Path(os.environ["DB_PATH"])
    if db_path.exists():
        db_path.unlink()
    conn = get_db_connection()
    try:
        schema = BACKEND_DIR / "db" / "schema.sql"
        conn.executescript(schema.read_text(encoding="utf-8"))
        seed_demo_data(conn)
        conn.executemany(
            """
            INSERT INTO customers
                (customer_id, full_name, segment, kyc_status, account_status, sanctions_flag, fraud_risk_score)
            VALUES (?, ?, 'RET', 'VERIFIED', 'ACTIVE', 0, 0)
            """,
            [
                ("CUST-001", "Test Customer",),
                ("CUST-A", "Customer A",),
                ("CUST-B", "Customer B",),
            ],
        )
        conn.executemany(
            """
            INSERT INTO payments
                (payment_id, customer_id, channel, type_code, purpose_code, amount_cents,
                 currency, fx_reference_rate, origin_country, destination_country,
                 beneficiary_id, beneficiary_name, execution_time, settlement_status,
                 payment_status)
            VALUES (?, ?, 'WEB', 'P04', 'GOODS', 50000, 'USD', '1',
                    'United States', 'United States', 'BEN-1001', 'Test Merchant',
                    '2026-12-01T12:00:00+00:00', 'PENDING', 'PAID')
            """,
            [
                ("PAY-EXEC", "CUST-001"),
                ("PAY-CUST-A", "CUST-A"),
                ("PAY-CUST-B", "CUST-B"),
            ],
        )
        conn.commit()
    finally:
        conn.close()
    yield
