"""
Refund case endpoints for case creation, validation, and execution.
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status, Header
from db.connection import get_db_connection
from services.approval_service import ApprovalService
from schemas.refund import (
    RefundCase, CaseCreateRequest, GuardrailResult, ValidateRequest,
    ProposeDecisionRequest, ConfirmReturnRequest, AuditTrailResponse, CaseStatus
)
from schemas.auth import AuthContext, UserRole
from schemas.approval import ExecutionResult
from services.refund_case_service import RefundCaseService
from services.guardrail_service import DeterministicGuardrailService
from services.payment_service import PaymentService
from services.audit_service import AuditService
from services.simulator_service import SimulatorService, RefundExecutionError
from endpoints.deps import get_current_user, get_payment_for_customer, require_roles

router = APIRouter()

@router.get("/refunds/cases", response_model=List[RefundCase])
async def list_refund_cases(
    case_status: Optional[str] = Query(None, alias="status"),
    decision_state: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: AuthContext = Depends(get_current_user),
) -> List[RefundCase]:
    """List refund cases with filters (anti-IDOR scoped for CUSTOMER)."""
    conn = get_db_connection()
    try:
        clauses: list[str] = []
        params: list[object] = []
        if current_user.role == UserRole.CUSTOMER:
            clauses.append("p.customer_id = ?")
            params.append(current_user.linked_customer_id)
        if case_status:
            clauses.append("rc.status = ?")
            params.append(case_status.strip().upper())
        if decision_state:
            clauses.append("rc.decision_state = ?")
            params.append(decision_state.strip().upper())
        if search:
            like = f"%{search.strip()}%"
            clauses.append("(rc.case_id LIKE ? OR rc.payment_id LIKE ? OR rc.reason_code LIKE ?)")
            params.extend([like, like, like])
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"""
            SELECT rc.* FROM refund_cases rc
            JOIN payments p ON p.payment_id = rc.payment_id
            {where_sql}
            ORDER BY rc.request_time DESC
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()
        return [RefundCaseService._row_to_case(row) for row in rows]
    finally:
        conn.close()

@router.get("/refunds/cases/{case_id}")
async def get_refund_case_detail(
    case_id: str,
    current_user: AuthContext = Depends(get_current_user),
):
    """Return full case details with payment, approvals, and audit trail."""
    case = RefundCaseService.get_case_by_id(case_id)
    if not case:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Case not found",
        )
    get_payment_for_customer(case.payment_id, current_user)
    payment = PaymentService.get_payment_details(case.payment_id, current_user)
    customer = (
        None
        if current_user.role == UserRole.AI_AGENT_SERVICE or payment is None
        else PaymentService.get_customer_profile(payment.customer_id)
    )
    conn = get_db_connection()
    try:
        approval_rows = conn.execute(
            "SELECT * FROM approval_requests WHERE case_id = ? ORDER BY created_at DESC",
            (case_id,),
        ).fetchall()
        approvals = [dict(row) for row in approval_rows]
    finally:
        conn.close()
    approval_summary = ApprovalService.check_case_approval_status(case_id)
    events = AuditService.get_case_events(case_id)
    return {
        "case": case.model_dump(mode="json"),
        "payment": payment.model_dump(mode="json") if payment else None,
        "customer": customer.model_dump(mode="json") if customer else None,
        "approvals": approvals,
        "approval_summary": approval_summary,
        "audit_events": events,
        "hash_chain_valid": AuditService.verify_events(events),
    }

@router.get("/refunds/by-payment/{payment_id}", response_model=List[RefundCase])
async def get_refund_cases_by_payment(
    payment_id: str,
    current_user: AuthContext = Depends(get_current_user)
) -> List[RefundCase]:
    """
    List existing refund cases for duplicate detection.
    
    AI Agent accessible endpoint.
    """
    # Verify payment exists and user is authorized
    get_payment_for_customer(payment_id, current_user)
    
    cases = RefundCaseService.get_cases_by_payment(payment_id)
    return cases

@router.post("/refunds/cases", response_model=RefundCase)
async def create_refund_case(
    request: CaseCreateRequest,
    current_user: AuthContext = Depends(get_current_user),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    stepup_verified: Optional[str] = Header(None, alias="X-StepUp-Verified"),
):
    """
    Idempotently create a new refund case.
    
    Supports Idempotency-Key header to prevent duplicate POST requests.
    Returns DUPLICATE_LINKED if open case exists for same payment+reason.
    """
    if request.channel == "CONTACT_CENTER" and stepup_verified != "true":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No refund on voice assertion alone",
        )
    get_payment_for_customer(request.payment_id, current_user)
    request = request.model_copy(update={"requester_id": current_user.user_id})

    # Create case
    case, message = RefundCaseService.create_refund_case(
        request=request,
        auth_context=current_user,
        idempotency_key=idempotency_key
    )
    
    if not case:
        if message.startswith("IDEMPOTENT_RETURN: "):
            return RefundCase.model_validate_json(message.removeprefix("IDEMPOTENT_RETURN: "))
        if "Idempotency-Key" in message:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=message)
        if "DUPLICATE_LINKED" in message:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=message
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=message
        )
    
    return case

@router.post("/refunds/{case_id}/validate", response_model=GuardrailResult)
async def validate_refund_decision(
    case_id: str,
    validate_request: ValidateRequest,
    current_user: AuthContext = Depends(get_current_user)
) -> GuardrailResult:
    """
    Run deterministic guardrails on a proposed decision.
    
    AI Agent accessible endpoint.
    Returns guardrail result with violations and final decision state.
    """
    # Get case
    case = RefundCaseService.get_case_by_id(case_id)
    if not case:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Case not found"
        )
    get_payment_for_customer(case.payment_id, current_user)
    
    # Get payment details
    payment = PaymentService.get_payment_details(case.payment_id, current_user)
    if not payment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment not found"
        )
    
    # Run guardrails (fail-closed evidence + counterparty confirmation)
    effective_evidence_refs = (
        validate_request.evidence_refs
        if validate_request.evidence_refs is not None
        else (case.evidence_refs or [])
    )
    result = DeterministicGuardrailService.run_guardrails(
        case_id=case_id,
        payment_details=payment,
        proposed_decision_state=validate_request.proposed_decision_state,
        proposed_amount_cents=validate_request.proposed_amount_cents,
        reason_code=validate_request.reason_code,
        rule_ids=validate_request.rule_ids,
        request_time=case.request_time,
        return_funds_confirmed=(
            validate_request.return_funds_confirmed or case.return_funds_confirmed
        ),
        evidence_refs=effective_evidence_refs,
        require_evidence=True,
    )
    
    return result

@router.post("/refunds/{case_id}/confirm-return", response_model=RefundCase)
async def confirm_counterparty_return(
    case_id: str,
    confirm_request: ConfirmReturnRequest,
    current_user: AuthContext = Depends(require_roles([
        UserRole.OPS_MAKER, UserRole.OPS_CHECKER, UserRole.OPS_MANAGER
    ]))
) -> RefundCase:
    """Record confirmed return of externally settled counterparty funds (GAP-06).

    Human-only endpoint: AI_AGENT_SERVICE receives 403 Forbidden.
    """
    success, message, updated_case = RefundCaseService.confirm_counterparty_return(
        case_id=case_id,
        external_recall_reference=confirm_request.external_recall_reference,
        auth_context=current_user,
        confirmation_note=confirm_request.confirmation_note,
    )
    if not success or updated_case is None:
        code = (
            status.HTTP_404_NOT_FOUND
            if "not found" in message.lower()
            else status.HTTP_409_CONFLICT
        )
        raise HTTPException(status_code=code, detail=message)
    return updated_case

@router.post("/refunds/{case_id}/propose-decision")
async def propose_decision(
    case_id: str,
    propose_request: ProposeDecisionRequest,
    current_user: AuthContext = Depends(require_roles([
        UserRole.AI_AGENT_SERVICE, UserRole.OPS_MAKER
    ]))
):
    """
    Persist a standardized decision.
    
    AI Agent accessible endpoint.
    Automatically creates approval request if required_tier != STANDARD.
    Never executes a payout.
    """
    # Get case
    case = RefundCaseService.get_case_by_id(case_id)
    if not case:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Case not found"
        )
    
    # Propose decision with guardrail enforcement
    success, message, guardrail_result = RefundCaseService.propose_decision(
        case_id=case_id,
        decision_payload=propose_request.decision_payload.model_dump(),
        auth_context=current_user,
        evidence_refs=propose_request.evidence_refs,
        mode="enforced"  # Always enforce guardrails
    )
    
    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=message
        )
    
    return {
        "case_id": case_id,
        "status": "DECISION_PROPOSED",
        "guardrail_result": guardrail_result.model_dump() if guardrail_result else None,
        "message": message
    }

@router.post("/refunds/{case_id}/execute", response_model=ExecutionResult)
async def execute_refund(
    case_id: str,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1),
    current_user: AuthContext = Depends(require_roles([
        UserRole.OPS_MAKER, UserRole.OPS_CHECKER, UserRole.OPS_MANAGER
    ]))
):
    """
    Execute approved refund (Controlled Refund Simulator).
    
    Human-only endpoint: AI_AGENT_SERVICE receives 403 Forbidden.
    Requires Idempotency-Key for atomic execution.
    Updates cumulative_refunded_cents and closes case.
    """
    try:
        return SimulatorService.execute(
            case_id=case_id,
            idempotency_key=idempotency_key,
            actor=current_user.user_id,
        )
    except RefundExecutionError as exc:
        detail = str(exc)
        code = status.HTTP_404_NOT_FOUND if detail == "Refund case not found" else status.HTTP_409_CONFLICT
        raise HTTPException(status_code=code, detail=detail) from exc

@router.get("/refunds/{case_id}/audit", response_model=AuditTrailResponse)
async def get_audit_trail(
    case_id: str,
    current_user: AuthContext = Depends(require_roles([
        UserRole.OPS_MAKER, UserRole.OPS_CHECKER, 
        UserRole.OPS_MANAGER, UserRole.COMPLIANCE_OFFICER
    ]))
) -> AuditTrailResponse:
    """
    Get full ordered, hash-chained audit trail for a case.
    
    Human-only endpoint for audit and compliance.
    """
    case = RefundCaseService.get_case_by_id(case_id)
    if not case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")
    events = AuditService.get_case_events(case_id)
    return AuditTrailResponse(
        case_id=case_id,
        events=events,
        hash_chain_valid=AuditService.verify_events(events),
    )

@router.patch("/refunds/{case_id}/status")
async def update_case_status(
    case_id: str,
    new_status: CaseStatus,
    current_user: AuthContext = Depends(require_roles([
        UserRole.OPS_MAKER, UserRole.OPS_CHECKER, UserRole.OPS_MANAGER
    ]))
):
    """
    Update case status (e.g., close or cancel).
    """
    success = RefundCaseService.close_case(
        case_id=case_id,
        status=new_status,
        auth_context=current_user
    )
    
    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Case not found or not OPEN"
        )
    
    return {"case_id": case_id, "status": new_status.value, "message": "Case status updated"}