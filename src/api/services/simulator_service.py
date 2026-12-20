import hashlib
import json
import secrets
from datetime import datetime, timezone
from db.connection import get_db_connection
from schemas.approval import ExecutionResult
from services.audit_service import AuditService


class RefundExecutionError(Exception):
    pass


class SimulatorService:
    @staticmethod
    def execute(case_id: str, idempotency_key: str, actor: str) -> ExecutionResult:
        conn = get_db_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.cursor()
            request_hash = hashlib.sha256(case_id.encode()).hexdigest()
            cached = cursor.execute(
                """
                SELECT endpoint, request_hash, response_body,
                       julianday(expires_at) <= julianday('now') AS expired
                FROM idempotency_keys WHERE idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()
            if cached:
                if cached["expired"]:
                    cursor.execute(
                        "DELETE FROM idempotency_keys WHERE idempotency_key = ?",
                        (idempotency_key,),
                    )
                elif (
                    cached["endpoint"] != f"/api/v1/refunds/{case_id}/execute"
                    or cached["request_hash"] != request_hash
                ):
                    raise RefundExecutionError(
                        "Idempotency-Key was already used for a different request"
                    )
                else:
                    return ExecutionResult.model_validate_json(cached["response_body"])

            row = cursor.execute(
                """
                SELECT rc.*, p.currency, p.cumulative_refunded_cents, p.amount_cents
                FROM refund_cases rc
                JOIN payments p ON p.payment_id = rc.payment_id
                WHERE rc.case_id = ?
                """,
                (case_id,),
            ).fetchone()
            if not row:
                raise RefundExecutionError("Refund case not found")
            if row["status"] != "OPEN" or row["decision_state"] != "APPROVE":
                raise RefundExecutionError("Case must be OPEN and approved to execute")

            approvals = cursor.execute(
                "SELECT required_tier, status FROM approval_requests WHERE case_id = ?",
                (case_id,),
            ).fetchall()
            if any(item["status"] != "APPROVED" for item in approvals):
                raise RefundExecutionError("Required human approvals are not complete")
            if row["human_approval_required"] and not approvals:
                raise RefundExecutionError("Human approval is required before execution")

            amount_cents = row["permitted_amount_cents"] or row["requested_amount_cents"]
            remaining_cents = row["amount_cents"] - row["cumulative_refunded_cents"]
            if amount_cents <= 0 or amount_cents > remaining_cents:
                raise RefundExecutionError("Refund amount exceeds remaining payment principal")

            now = datetime.now(timezone.utc)
            posting_id = f"RFD-{secrets.token_hex(8).upper()}"
            cursor.execute(
                """
                UPDATE payments
                SET cumulative_refunded_cents = cumulative_refunded_cents + ?
                WHERE payment_id = ? AND cumulative_refunded_cents + ? <= amount_cents
                """,
                (amount_cents, row["payment_id"], amount_cents),
            )
            if cursor.rowcount != 1:
                raise RefundExecutionError("Payment principal changed; retry validation")

            cursor.execute(
                """
                UPDATE refund_cases
                SET status = 'CLOSED', refund_posting_id = ?, updated_at = ?,
                    version = version + 1
                WHERE case_id = ? AND status = 'OPEN' AND version = ?
                """,
                (posting_id, now.isoformat(), case_id, row["version"]),
            )
            if cursor.rowcount != 1:
                raise RefundExecutionError("Case changed during execution; retry")

            new_total = row["cumulative_refunded_cents"] + amount_cents
            result = ExecutionResult(
                case_id=case_id,
                refund_posting_id=posting_id,
                executed_amount_cents=amount_cents,
                currency=row["currency"],
                execution_time=now,
                new_cumulative_refunded_cents=new_total,
                status="EXECUTED",
            )
            AuditService.append_event(
                conn, case_id, actor, "REFUND_POSTED",
                {
                    "refund_posting_id": posting_id,
                    "executed_amount_cents": amount_cents,
                    "currency": row["currency"],
                    "new_cumulative_refunded_cents": new_total,
                },
            )
            cursor.execute(
                """
                INSERT INTO idempotency_keys
                    (idempotency_key, endpoint, request_hash, response_status, response_body)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    idempotency_key,
                    f"/api/v1/refunds/{case_id}/execute",
                    request_hash,
                    200,
                    result.model_dump_json(),
                ),
            )
            conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
