"""User and role management endpoints (no password hashes ever returned)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from db.connection import get_db_connection
from endpoints.deps import require_roles
from schemas.auth import AuthContext, UserRole

router = APIRouter()


class UpdateUserStatusRequest(BaseModel):
    is_active: bool


@router.get("/users", tags=["users"])
def list_users(
    current_user: AuthContext = Depends(
        require_roles([UserRole.OPS_MANAGER, UserRole.COMPLIANCE_OFFICER])
    ),
) -> list[dict[str, Any]]:
    """List accounts and roles without exposing password hashes."""
    del current_user
    conn = get_db_connection()
    try:
        rows = conn.execute(
            """
            SELECT user_id, username, role, linked_customer_id, is_active, created_at
            FROM users
            ORDER BY role, username
            """
        ).fetchall()
        return [
            {
                "user_id": row["user_id"],
                "username": row["username"],
                "role": row["role"],
                "linked_customer_id": row["linked_customer_id"],
                "is_active": bool(row["is_active"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]
    finally:
        conn.close()


@router.patch("/users/{user_id}/status", tags=["users"])
def update_user_status(
    user_id: str,
    body: UpdateUserStatusRequest,
    current_user: AuthContext = Depends(require_roles([UserRole.OPS_MANAGER])),
) -> dict[str, Any]:
    """Enable or disable a user account (OPS_MANAGER only; cannot disable self)."""
    if user_id == current_user.user_id and not body.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot deactivate the currently authenticated account",
        )
    conn = get_db_connection()
    try:
        cursor = conn.execute(
            "UPDATE users SET is_active = ? WHERE user_id = ?",
            (1 if body.is_active else 0, user_id),
        )
        if cursor.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )
        conn.commit()
        row = conn.execute(
            "SELECT user_id, username, role, linked_customer_id, is_active, created_at "
            "FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        return {
            "user_id": row["user_id"],
            "username": row["username"],
            "role": row["role"],
            "linked_customer_id": row["linked_customer_id"],
            "is_active": bool(row["is_active"]),
            "created_at": row["created_at"],
        }
    finally:
        conn.close()
