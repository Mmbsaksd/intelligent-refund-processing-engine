"""
Refund case endpoints for case creation, validation, and execution.
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Header
from schemas.refund import (
    RefundCase, CaseCreateRequest, GuardrailResult, ValidateRequest,
    ProposeDecisionRequest, AuditTrailResponse, CaseStatus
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
    
    # Run guardrails
    result = DeterministicGuardrailService.run_guardrails(
        case_id=case_id,
        payment_details=payment,
        proposed_decision_state=validate_request.proposed_decision_state,
        proposed_amount_cents=validate_request.proposed_amount_cents,
        reason_code=validate_request.reason_code,
        rule_ids=validate_request.rule_ids,
        request_time=case.request_time
    )
    
    return result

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