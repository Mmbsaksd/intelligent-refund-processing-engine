"""Operational dashboard metrics computed strictly from SQLite records."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends

from db.connection import get_db_connection
from endpoints.deps import get_current_user
from schemas.auth import AuthContext, UserRole

router = APIRouter()


@router.get("/dashboard/metrics", tags=["dashboard"])
def get_dashboard_metrics(
    current_user: AuthContext = Depends(get_current_user),
) -> dict[str, Any]:
    """Return real operational metrics scoped to the caller's role."""
    conn = get_db_connection()
    try:
        is_customer = current_user.role == UserRole.CUSTOMER
        customer_id = current_user.linked_customer_id

        if is_customer:
            case_rows = conn.execute(
                """
                SELECT rc.* FROM refund_cases rc
                JOIN payments p ON p.payment_id = rc.payment_id
                WHERE p.customer_id = ?
                ORDER BY rc.request_time DESC
                """,
                (customer_id,),
            ).fetchall()
            payment_stats = conn.execute(
                """
                SELECT COUNT(*) AS total_payments,
                       COALESCE(SUM(cumulative_refunded_cents), 0) AS total_refunded_cents,
                       COALESCE(SUM(amount_cents), 0) AS total_payment_volume_cents
                FROM payments WHERE customer_id = ?
                """,
                (customer_id,),
            ).fetchone()
            pending_approvals = 0
            recent_events_rows = conn.execute(
                """
                SELECT ae.* FROM audit_events ae
                JOIN refund_cases rc ON rc.case_id = ae.case_id
                JOIN payments p ON p.payment_id = rc.payment_id
                WHERE p.customer_id = ?
                ORDER BY ae.event_id DESC LIMIT 10
                """,
                (customer_id,),
            ).fetchall()
        else:
            case_rows = conn.execute(
                "SELECT * FROM refund_cases ORDER BY request_time DESC"
            ).fetchall()
            payment_stats = conn.execute(
                """
                SELECT COUNT(*) AS total_payments,
                       COALESCE(SUM(cumulative_refunded_cents), 0) AS total_refunded_cents,
                       COALESCE(SUM(amount_cents), 0) AS total_payment_volume_cents
                FROM payments
                """
            ).fetchone()
            if current_user.role == UserRole.OPS_CHECKER:
                pending_approvals = conn.execute(
                    "SELECT COUNT(*) FROM approval_requests "
                    "WHERE required_tier IN ('MAKER_CHECKER', 'OPS_MANAGER') AND status = 'PENDING'"
                ).fetchone()[0]
            elif current_user.role == UserRole.OPS_MANAGER:
                pending_approvals = conn.execute(
                    "SELECT COUNT(*) FROM approval_requests "
                    "WHERE required_tier = 'OPS_MANAGER' AND status = 'CHECKER_APPROVED'"
                ).fetchone()[0]
            elif current_user.role == UserRole.COMPLIANCE_OFFICER:
                pending_approvals = conn.execute(
                    "SELECT COUNT(*) FROM approval_requests "
                    "WHERE required_tier = 'COMPLIANCE_CLEARANCE' AND status = 'PENDING'"
                ).fetchone()[0]
            else:
                pending_approvals = conn.execute(
                    "SELECT COUNT(*) FROM approval_requests WHERE status IN ('PENDING', 'CHECKER_APPROVED')"
                ).fetchone()[0]
            recent_events_rows = conn.execute(
                "SELECT * FROM audit_events ORDER BY event_id DESC LIMIT 10"
            ).fetchall()

        by_state: dict[str, int] = {}
        by_reason: dict[str, int] = {}
        open_cases = 0
        closed_cases = 0
        requested_total_cents = 0

        for row in case_rows:
            state = row["decision_state"]
            reason = row["reason_code"]
            by_state[state] = by_state.get(state, 0) + 1
            by_reason[reason] = by_reason.get(reason, 0) + 1
            if row["status"] == "OPEN":
                open_cases += 1
            else:
                closed_cases += 1
            requested_total_cents += int(row["requested_amount_cents"] or 0)

        recent_cases = [
            {
                "case_id": row["case_id"],
                "payment_id": row["payment_id"],
                "channel": row["channel"],
                "requested_amount_cents": row["requested_amount_cents"],
                "reason_code": row["reason_code"],
                "decision_state": row["decision_state"],
                "status": row["status"],
                "request_time": row["request_time"],
                "human_approval_required": bool(row["human_approval_required"]),
            }
            for row in case_rows[:8]
        ]

        recent_activity = [
            {
                "event_id": row["event_id"],
                "case_id": row["case_id"],
                "actor": row["actor"],
                "event_type": row["event_type"],
                "timestamp": row["timestamp"],
                "payload": json.loads(row["payload_json"]) if row["payload_json"] else {},
            }
            for row in recent_events_rows
        ]

        return {
            "role": current_user.role.value,
            "total_cases": len(case_rows),
            "open_cases": open_cases,
            "closed_cases": closed_cases,
            "approved_cases": by_state.get("APPROVE", 0),
            "rejected_cases": by_state.get("REJECT", 0),
            "pending_evidence_cases": by_state.get("PENDING_EVIDENCE", 0),
            "pending_counterparty_cases": by_state.get("PENDING_COUNTERPARTY", 0),
            "refer_compliance_cases": by_state.get("REFER_COMPLIANCE", 0),
            "refer_scheme_cases": by_state.get("REFER_SCHEME", 0),
            "under_review_cases": (
                by_state.get("REFER_COMPLIANCE", 0)
                + by_state.get("REFER_SCHEME", 0)
                + by_state.get("PENDING_COUNTERPARTY", 0)
                + by_state.get("PENDING_EVIDENCE", 0)
            ),
            "pending_approvals": int(pending_approvals),
            "total_payments": int(payment_stats["total_payments"]),
            "total_payment_volume_cents": int(payment_stats["total_payment_volume_cents"]),
            "total_refunded_cents": int(payment_stats["total_refunded_cents"]),
            "total_requested_cents": requested_total_cents,
            "by_decision_state": by_state,
            "by_reason_code": by_reason,
            "recent_cases": recent_cases,
            "recent_activity": recent_activity,
        }
    finally:
        conn.close()
