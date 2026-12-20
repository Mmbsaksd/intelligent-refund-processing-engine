"""Audit log listing endpoint with per-case hash-chain verification."""
from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query

from db.connection import get_db_connection
from endpoints.deps import require_roles
from schemas.auth import AuthContext, UserRole
from services.audit_service import AuditService

router = APIRouter()

AUDIT_ROLES = [
    UserRole.OPS_MAKER,
    UserRole.OPS_CHECKER,
    UserRole.OPS_MANAGER,
    UserRole.COMPLIANCE_OFFICER,
]


@router.get("/audit/events", tags=["audit"])
def list_audit_events(
    case_id: Optional[str] = Query(None, description="Filter by refund case ID"),
    event_type: Optional[str] = Query(None, description="Filter by event type"),
    actor: Optional[str] = Query(None, description="Filter by actor user ID"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: AuthContext = Depends(require_roles(AUDIT_ROLES)),
) -> dict[str, Any]:
    """List append-only audit events with hash-chain integrity checks."""
    del current_user
    conn = get_db_connection()
    try:
        where_clauses: list[str] = []
        params: list[Any] = []
        if case_id:
            where_clauses.append("case_id = ?")
            params.append(case_id.strip())
        if event_type:
            where_clauses.append("event_type = ?")
            params.append(event_type.strip().upper())
        if actor:
            where_clauses.append("actor = ?")
            params.append(actor.strip())

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        total = conn.execute(
            f"SELECT COUNT(*) FROM audit_events {where_sql}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM audit_events {where_sql} ORDER BY event_id DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()

        case_ids = sorted({row["case_id"] for row in rows})
        chain_validity = {
            cid: AuditService.verify_events(AuditService.get_case_events(cid))
            for cid in case_ids
        }

        events = [
            {
                "event_id": row["event_id"],
                "case_id": row["case_id"],
                "timestamp": row["timestamp"],
                "actor": row["actor"],
                "event_type": row["event_type"],
                "payload": json.loads(row["payload_json"]) if row["payload_json"] else {},
                "prev_hash": row["prev_hash"],
                "event_hash": row["event_hash"],
                "chain_valid": chain_validity.get(row["case_id"], True),
            }
            for row in rows
        ]
        return {
            "total": int(total),
            "limit": limit,
            "offset": offset,
            "all_chains_valid": all(chain_validity.values()) if chain_validity else True,
            "events": events,
        }
    finally:
        conn.close()
