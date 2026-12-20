"""Orchestration endpoint exposing the end-to-end policy-grounded refund workflow."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, status

from endpoints.deps import get_payment_for_customer, require_roles
from schemas.auth import AuthContext, UserRole
from schemas.orchestration import OrchestrateRefundRequest, OrchestrationResult
from src.engine.decision_orchestrator import RefundDecisionOrchestrator

router = APIRouter()

ORCHESTRATE_ROLES = [
    UserRole.AI_AGENT_SERVICE,
    UserRole.OPS_MAKER,
    UserRole.OPS_CHECKER,
    UserRole.OPS_MANAGER,
]


@router.post(
    "/agent/refunds/orchestrate",
    response_model=OrchestrationResult,
    tags=["orchestration"],
)
def orchestrate_refund(
    request: OrchestrateRefundRequest,
    current_user: AuthContext = Depends(require_roles(ORCHESTRATE_ROLES)),
    stepup_verified: str | None = Header(default=None, alias="X-StepUp-Verified"),
) -> OrchestrationResult:
    """Run the full proposal-only refund workflow (lookup → evidence → policy KG → guardrails → propose).

    Hard boundary: this endpoint never approves human gates or executes payouts.
    """
    if request.channel == "CONTACT_CENTER" and stepup_verified != "true":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No refund on voice assertion alone",
        )
    get_payment_for_customer(request.payment_id, current_user)
    orchestrator = RefundDecisionOrchestrator()
    return orchestrator.orchestrate(request, current_user)
