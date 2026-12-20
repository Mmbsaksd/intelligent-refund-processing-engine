"""
Approval workflow endpoints.
"""
from typing import List
from fastapi import APIRouter, Depends, HTTPException, Query, status
from schemas.approval import (
    PendingApproval, ApprovalDecisionInput, ApprovalDecisionResponse,
    PendingApprovalsResponse
)
from schemas.auth import AuthContext, UserRole
from services.approval_service import ApprovalService
from endpoints.deps import get_current_user, require_roles

router = APIRouter()

@router.get("/approvals/pending", response_model=PendingApprovalsResponse)
async def get_pending_approvals(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: AuthContext = Depends(require_roles([
        UserRole.OPS_CHECKER, UserRole.OPS_MANAGER, UserRole.COMPLIANCE_OFFICER
    ]))
) -> PendingApprovalsResponse:
    """
    Get pending approval requests scoped to caller's role.
    
    Human-only endpoint: AI_AGENT_SERVICE receives 403 Forbidden.
    """
    pending_approvals, total = ApprovalService.get_pending_approvals(
        auth_context=current_user,
        page=page,
        page_size=page_size
    )
    
    return PendingApprovalsResponse(
        pending_approvals=pending_approvals,
        total_count=total,
        page=page,
        page_size=page_size
    )

@router.post("/approvals/{approval_id}/decide", response_model=ApprovalDecisionResponse)
async def decide_approval(
    approval_id: str,
    decision_input: ApprovalDecisionInput,
    current_user: AuthContext = Depends(require_roles([
        UserRole.OPS_CHECKER, UserRole.OPS_MANAGER, UserRole.COMPLIANCE_OFFICER
    ]))
) -> ApprovalDecisionResponse:
    """
    Approve or reject an approval request.
    
    Human-only endpoint: AI_AGENT_SERVICE receives 403 Forbidden.
    Enforces Segregation of Duties (approver != maker).
    """
    from datetime import datetime, timezone
    
    success, message = ApprovalService.decide_approval(
        approval_id=approval_id,
        decision=decision_input.decision,
        comments=decision_input.comments,
        auth_context=current_user
    )
    
    if not success:
        raise HTTPException(
            status_code=(
                status.HTTP_403_FORBIDDEN
                if "Segregation" in message or "not authorized" in message
                else status.HTTP_404_NOT_FOUND
                if message == "Approval not found"
                else status.HTTP_409_CONFLICT
            ),
            detail=message
        )
    
    # Get approval to return details
    approval = ApprovalService.get_approval_by_id(approval_id)
    if not approval:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Approval not found after decision"
        )
    
    return ApprovalDecisionResponse(
        approval_id=approval_id,
        case_id=approval.case_id,
        decision=decision_input.decision,
        decided_by=current_user.user_id,
        comments=decision_input.comments,
        timestamp=datetime.now(timezone.utc),
        next_action=(
            "Awaiting operations manager approval"
            if approval.status.value == "CHECKER_APPROVED"
            else "Proceed to execution"
            if decision_input.decision.value == "APPROVE"
            else "Case closed"
        )
    )

@router.get("/approvals/case/{case_id}/status")
async def get_case_approval_status(
    case_id: str,
    current_user: AuthContext = Depends(require_roles([
        UserRole.OPS_MAKER, UserRole.OPS_CHECKER, UserRole.OPS_MANAGER,
        UserRole.COMPLIANCE_OFFICER,
    ]))
):
    """
    Check approval status for a case.
    
    Returns whether all required approvals are satisfied.
    """
    status_summary = ApprovalService.check_case_approval_status(case_id)
    
    return {
        "case_id": case_id,
        **status_summary
    }