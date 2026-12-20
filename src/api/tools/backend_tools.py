import logging
from decimal import Decimal
from typing import Optional

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from schemas.auth import AuthContext, UserRole
from schemas.payment import PaymentDetails
from schemas.refund import (
    CaseCreateRequest,
    DecisionPayload,
    DecisionState,
    ReasonCode,
)
from services.evidence_service import EvidenceService
from services.guardrail_service import DeterministicGuardrailService
from services.payment_service import PaymentService
from services.policy_knowledge_service import PolicyKnowledgeService
from services.refund_case_service import RefundCaseService

logger = logging.getLogger(__name__)
AGENT_AUTH = AuthContext(
    user_id="USR-AGENT-01",
    username="ai_agent_service",
    role=UserRole.AI_AGENT_SERVICE,
)


class CustomerArgs(BaseModel):
    customer_id: str


class PaymentArgs(BaseModel):
    payment_id: str


class ExistingCasesArgs(BaseModel):
    payment_id: str
    reason_code: Optional[str] = None


class EvidenceArgs(BaseModel):
    payment_id: str
    evidence_file_name: str


class OpenCaseArgs(BaseModel):
    payment_id: str
    requester_id: str
    channel: str
    requested_amount: float = Field(gt=0)
    reason_code: str
    evidence_refs: list[str] = Field(default_factory=list)


class GuardrailArgs(BaseModel):
    case_id: str
    proposed_decision_state: str
    proposed_amount: float = Field(gt=0)
    reason_code: str
    rule_ids: list[str] = Field(default_factory=list)
    evidence_refs: Optional[list[str]] = None
    return_funds_confirmed: bool = False


class SaveDecisionArgs(BaseModel):
    case_id: str
    decision_payload: dict


class PolicyQueryArgs(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=5, ge=1, le=50)


def _failure(exc: Exception) -> dict:
    logger.exception("Agent backend tool failed")
    if isinstance(exc, (ValueError, KeyError)):
        return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": "Internal backend tool error"}


@tool(args_schema=CustomerArgs)
def get_customer_profile(customer_id: str) -> dict:
    """Fetch a customer profile needed to assess a refund request."""
    try:
        customer = PaymentService.get_customer_profile(customer_id)
        if not customer:
            return {"ok": False, "error": "Customer not found"}
        data = customer.model_dump(mode="json")
        if data.get("full_name"):
            data["full_name"] = data["full_name"][0] + "******"
        return {"ok": True, "customer": data}
    except Exception as exc:
        return _failure(exc)


@tool(args_schema=PaymentArgs)
def get_payment_details(payment_id: str) -> dict:
    """Fetch payment details with beneficiary PII masked."""
    try:
        payment = PaymentService.get_payment_details(payment_id, AGENT_AUTH)
        if not payment:
            return {"ok": False, "error": "Payment not found"}
        return {"ok": True, "payment": payment.model_dump(mode="json")}
    except Exception as exc:
        return _failure(exc)


@tool(args_schema=ExistingCasesArgs)
def check_existing_refund_cases(
    payment_id: str, reason_code: Optional[str] = None
) -> dict:
    """List existing refund cases for duplicate detection."""
    try:
        cases = RefundCaseService.get_cases_by_payment(payment_id)
        if reason_code:
            cases = [case for case in cases if case.reason_code.value == reason_code]
        return {
            "ok": True,
            "cases": [case.model_dump(mode="json") for case in cases],
        }
    except Exception as exc:
        return _failure(exc)


@tool(args_schema=EvidenceArgs)
def verify_evidence_document(payment_id: str, evidence_file_name: str) -> dict:
    """Verify a previously uploaded PDF receipt against its payment."""
    try:
        return {
            "ok": True,
            **EvidenceService.verify(payment_id, evidence_file_name),
        }
    except Exception as exc:
        return _failure(exc)


@tool(args_schema=OpenCaseArgs)
def open_or_link_refund_case(
    payment_id: str,
    requester_id: str,
    channel: str,
    requested_amount: float,
    reason_code: str,
    evidence_refs: list[str],
) -> dict:
    """Create a refund case or report the already-open duplicate."""
    try:
        amount = Decimal(str(requested_amount)) * 100
        if amount != amount.to_integral_value():
            return {"ok": False, "error": "Requested amount must use whole cents"}
        request = CaseCreateRequest(
            payment_id=payment_id,
            requester_id=requester_id,
            channel=channel,
            requested_amount_cents=int(amount),
            reason_code=ReasonCode(reason_code),
            evidence_refs=evidence_refs,
        )
        case, message = RefundCaseService.create_refund_case(request, AGENT_AUTH)
        if case:
            return {"ok": True, "case": case.model_dump(mode="json")}
        return {
            "ok": False,
            "error": message,
            "duplicate_linked": message.startswith("DUPLICATE_LINKED"),
        }
    except Exception as exc:
        return _failure(exc)


@tool(args_schema=GuardrailArgs)
def run_deterministic_guardrails(
    case_id: str,
    proposed_decision_state: str,
    proposed_amount: float,
    reason_code: str,
    rule_ids: list[str],
    evidence_refs: Optional[list[str]] = None,
    return_funds_confirmed: bool = False,
) -> dict:
    """Validate a proposed refund decision using deterministic policy rules."""
    try:
        case = RefundCaseService.get_case_by_id(case_id)
        if not case:
            return {"ok": False, "error": "Case not found"}
        payment: Optional[PaymentDetails] = PaymentService.get_payment_details(case.payment_id)
        if not payment:
            return {"ok": False, "error": "Payment not found"}
        amount = Decimal(str(proposed_amount)) * 100
        if amount != amount.to_integral_value():
            return {"ok": False, "error": "Proposed amount must use whole cents"}
        effective_evidence = (
            evidence_refs if evidence_refs is not None else (case.evidence_refs or [])
        )
        result = DeterministicGuardrailService.run_guardrails(
            case_id,
            payment,
            DecisionState(proposed_decision_state),
            int(amount),
            ReasonCode(reason_code),
            rule_ids=rule_ids,
            request_time=case.request_time,
            return_funds_confirmed=(return_funds_confirmed or case.return_funds_confirmed),
            evidence_refs=effective_evidence,
            require_evidence=True,
        )
        return {"ok": True, "guardrails": result.model_dump(mode="json")}
    except Exception as exc:
        return _failure(exc)


@tool(args_schema=SaveDecisionArgs)
def save_proposed_decision(case_id: str, decision_payload: dict) -> dict:
    """Persist an agent proposal; this tool cannot execute a refund."""
    try:
        payload = DecisionPayload.model_validate(decision_payload)
        success, message, result = RefundCaseService.propose_decision(
            case_id=case_id,
            decision_payload=payload.model_dump(mode="json"),
            auth_context=AGENT_AUTH,
        )
        return {
            "ok": success,
            "message": message,
            "guardrail_result": result.model_dump(mode="json") if result else None,
        }
    except Exception as exc:
        return _failure(exc)


@tool(args_schema=PolicyQueryArgs)
def search_refund_policy(query: str, top_k: int = 5) -> dict:
    """Retrieve advisory refund-policy guidance with source citations."""
    try:
        result = PolicyKnowledgeService.query(
            query,
            top_k,
            authorization_context={
                "user_id": AGENT_AUTH.user_id,
                "role": AGENT_AUTH.role.value,
            },
        )
        return {
            "ok": result["status"] in {"answered", "insufficient_evidence"},
            **result,
            "advisory": True,
        }
    except Exception as exc:
        return _failure(exc)


backend_tools = [
    get_customer_profile,
    get_payment_details,
    check_existing_refund_cases,
    verify_evidence_document,
    search_refund_policy,
    open_or_link_refund_case,
    run_deterministic_guardrails,
    save_proposed_decision,
]
