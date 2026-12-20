"""End-to-end refund decision orchestrator connecting all project subsystems.

This orchestrator wires together:
1. Customer & payment lookup (PII-masked for AI_AGENT_SERVICE)
2. Duplicate case detection
3. Evidence document verification
4. Policy knowledge-graph retrieval (advisory only; gracefully degrades offline)
5. Idempotent refund case creation/linking
6. Deterministic Policy v0.4 guardrails (source of truth; zero LLM math/calendar)
7. Optional LLM explanation writer grounded in policy citations + guardrail result
8. Proposal persistence (+ automatic human approval request creation)

Hard boundary: The orchestrator never clears compliance holds, never approves
human approval requests, and never executes refunds/payouts.
"""
from __future__ import annotations

import logging
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Optional

_API_DIR = str(Path(__file__).resolve().parents[1] / "api")
if _API_DIR not in sys.path:
    sys.path.insert(0, _API_DIR)

from backend_config import settings
from schemas.auth import AuthContext, UserRole
from schemas.orchestration import (
    EvidenceCheckSummary,
    OrchestrateRefundRequest,
    OrchestrationResult,
    PolicyAdvisorySummary,
)
from schemas.refund import (
    CaseCreateRequest,
    DecisionPayload,
    DecisionState,
    Eligibility,
    GuardrailResult,
)
from services.evidence_service import EvidenceService
from services.guardrail_service import DeterministicGuardrailService
from services.payment_service import PaymentService
from services.policy_knowledge_service import PolicyKnowledgeService
from services.refund_case_service import RefundCaseService

logger = logging.getLogger(__name__)

PolicyQueryFn = Callable[..., dict[str, Any]]
ExplanationFn = Callable[[str, GuardrailResult, PolicyAdvisorySummary], str]


class RefundDecisionOrchestrator:
    """Connects retrieval, evidence verification, deterministic guardrails, and case APIs."""

    def __init__(
        self,
        policy_query_fn: Optional[PolicyQueryFn] = None,
        explanation_fn: Optional[ExplanationFn] = None,
    ) -> None:
        self._policy_query_fn = policy_query_fn or PolicyKnowledgeService.query
        self._explanation_fn = explanation_fn

    def orchestrate(
        self,
        request: OrchestrateRefundRequest,
        auth_context: AuthContext,
    ) -> OrchestrationResult:
        """Execute the full proposal-only refund decision workflow."""
        steps: list[str] = []

        # 1. Lookup payment (PII-masked when called as AI_AGENT_SERVICE)
        payment = PaymentService.get_payment_details(request.payment_id, auth_context)
        if payment is None:
            return OrchestrationResult(
                ok=False,
                outcome="PAYMENT_NOT_FOUND",
                next_action="Verify payment_id before retrying",
                steps_executed=["lookup_payment"],
            )
        steps.append("lookup_payment")

        # Full payment record is required internally for deterministic guardrails
        # (never leaked in full to external agent outputs).
        internal_payment = PaymentService.get_payment_details(request.payment_id)
        if internal_payment is None:
            return OrchestrationResult(
                ok=False,
                outcome="PAYMENT_NOT_FOUND",
                next_action="Verify payment_id before retrying",
                steps_executed=steps,
            )

        customer = PaymentService.get_customer_profile(payment.customer_id)
        steps.append("lookup_customer")

        # 2. Check existing open cases for duplicate detection (unless evaluating an explicit case_id)
        existing_cases = RefundCaseService.get_cases_by_payment(request.payment_id)
        steps.append("check_existing_cases")
        if request.case_id is None:
            duplicate = next(
                (
                    c
                    for c in existing_cases
                    if c.status.value == "OPEN" and c.reason_code == request.reason_code
                ),
                None,
            )
            if duplicate is not None:
                return OrchestrationResult(
                    ok=False,
                    outcome="DUPLICATE_LINKED",
                    case=duplicate,
                    duplicate_linked=True,
                    existing_case_id=duplicate.case_id,
                    next_action=f"Use existing open case {duplicate.case_id}",
                    steps_executed=steps,
                )

        # 3. Verify attached evidence artifacts
        evidence_checks: list[EvidenceCheckSummary] = []
        verified_refs: list[str] = []
        for file_name in request.evidence_refs:
            verification = EvidenceService.verify(request.payment_id, file_name)
            verified = bool(verification.get("verified"))
            evidence_checks.append(
                EvidenceCheckSummary(
                    evidence_file_name=file_name,
                    verified=verified,
                    reason=verification.get("reason") or verification.get("message"),
                    matches={
                        k: bool(v)
                        for k, v in (verification.get("matches") or {}).items()
                    },
                )
            )
            if verified:
                verified_refs.append(file_name)
        if request.evidence_refs:
            steps.append("verify_evidence")

        # 4. Query policy knowledge graph for cited advisory guidance
        policy_advisory = self._retrieve_policy_advisory(
            request=request,
            payment_type=internal_payment.type_code.value,
            purpose_code=internal_payment.purpose_code.value,
            channel=request.channel,
            auth_context=auth_context,
        )
        if request.include_policy_search:
            steps.append("search_refund_policy")

        # 5. Open or retrieve the target refund case
        case = None
        if request.case_id is not None:
            case = RefundCaseService.get_case_by_id(request.case_id)
            if case is None or case.status.value != "OPEN":
                return OrchestrationResult(
                    ok=False,
                    outcome="CASE_NOT_FOUND_OR_CLOSED",
                    evidence_checks=evidence_checks,
                    policy_advisory=policy_advisory,
                    next_action="Supply an OPEN refund case_id or omit case_id to open a new case",
                    steps_executed=steps + ["load_case"],
                )
            steps.append("load_case")
        else:
            create_req = CaseCreateRequest(
                payment_id=request.payment_id,
                requester_id=auth_context.user_id,
                channel=request.channel,
                requested_amount_cents=request.requested_amount_cents,
                reason_code=request.reason_code,
                evidence_refs=request.evidence_refs or None,
                idempotency_key=request.idempotency_key,
            )
            case, message = RefundCaseService.create_refund_case(
                request=create_req,
                auth_context=auth_context,
                idempotency_key=request.idempotency_key,
            )
            if case is None:
                if message.startswith("IDEMPOTENT_RETURN: "):
                    from schemas.refund import RefundCase

                    case = RefundCase.model_validate_json(
                        message.removeprefix("IDEMPOTENT_RETURN: ")
                    )
                else:
                    return OrchestrationResult(
                        ok=False,
                        outcome="DUPLICATE_LINKED"
                        if message.startswith("DUPLICATE_LINKED")
                        else "CASE_CREATION_FAILED",
                        duplicate_linked=message.startswith("DUPLICATE_LINKED"),
                        evidence_checks=evidence_checks,
                        policy_advisory=policy_advisory,
                        next_action=message,
                        steps_executed=steps + ["open_case"],
                    )
            steps.append("open_case")

        # 6. Run deterministic Policy v0.4 guardrails (authoritative decision engine)
        #    Note: Only verified evidence counts toward evidence gating for APPROVE.
        return_funds_confirmed = (
            case.return_funds_confirmed
            if auth_context.role == UserRole.AI_AGENT_SERVICE
            else case.return_funds_confirmed
        )
        effective_evidence_refs = (
            verified_refs if request.evidence_refs else (case.evidence_refs or [])
        )
        guardrail_result = DeterministicGuardrailService.run_guardrails(
            case_id=case.case_id,
            payment_details=internal_payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=case.requested_amount_cents,
            reason_code=case.reason_code,
            request_time=case.request_time,
            return_funds_confirmed=return_funds_confirmed,
            evidence_refs=effective_evidence_refs,
            require_evidence=True,
        )
        steps.append("run_deterministic_guardrails")

        # 7. Build standardized DecisionPayload grounded in guardrail outcome + policy citations
        final_state = guardrail_result.final_decision_state
        eligibility = (
            Eligibility.TRUE
            if final_state == DecisionState.APPROVE
            else Eligibility.FALSE
            if final_state in {DecisionState.REJECT, DecisionState.CANCELLED}
            else Eligibility.CONDITIONAL
        )
        rule_ids = [v.rule_id for v in guardrail_result.violations]
        ceiling_val = settings.FINANCIAL_CEILINGS.get(
            internal_payment.type_code.value, {}
        ).get(internal_payment.channel.value)
        ceiling_decimal = Decimal(ceiling_val) if ceiling_val is not None else None
        next_action = self._derive_next_action(guardrail_result)
        explanation = self._build_explanation(
            guardrail_result=guardrail_result,
            policy_advisory=policy_advisory,
            evidence_checks=evidence_checks,
            customer_found=customer is not None,
        )
        decision_payload = DecisionPayload(
            eligibility=eligibility,
            decision_state=final_state,
            reason_codes=[case.reason_code.value],
            rule_ids=rule_ids,
            policy_version=settings.POLICY_VERSION,
            evidence_required=(
                case.reason_code.value in settings.EVIDENCE_REQUIRED_REASONS
                or final_state == DecisionState.PENDING_EVIDENCE
            ),
            refund_ceiling=ceiling_decimal,
            amount_remaining=internal_payment.remaining_amount_decimal,
            next_action=next_action,
            human_approval_required=guardrail_result.human_approval_required,
            explanation=explanation,
        )

        # 8. Persist proposal & create approval request if needed (never executes payout).
        #    Pass only verified refs when evidence was supplied so unverified attachments
        #    cannot bypass the REF-EVID-01 gate inside propose_decision.
        persisted_evidence_refs = (
            verified_refs if request.evidence_refs else (case.evidence_refs or [])
        )
        success, save_message, enforced_result = RefundCaseService.propose_decision(
            case_id=case.case_id,
            decision_payload=decision_payload.model_dump(mode="json"),
            auth_context=auth_context,
            evidence_refs=persisted_evidence_refs,
            mode="enforced",
        )
        steps.append("save_proposed_decision")

        updated_case = RefundCaseService.get_case_by_id(case.case_id) or case
        final_guardrail = enforced_result or guardrail_result
        return OrchestrationResult(
            ok=success,
            outcome=final_guardrail.final_decision_state.value if success else save_message,
            case=updated_case,
            guardrail_result=final_guardrail,
            decision_payload=decision_payload,
            evidence_checks=evidence_checks,
            policy_advisory=policy_advisory,
            approval_required=final_guardrail.human_approval_required,
            required_approval_tier=final_guardrail.required_approval_tier,
            next_action=updated_case.next_action or next_action,
            steps_executed=steps,
            executed_payout=False,
        )

    def _retrieve_policy_advisory(
        self,
        request: OrchestrateRefundRequest,
        payment_type: str,
        purpose_code: str,
        channel: str,
        auth_context: AuthContext,
    ) -> Optional[PolicyAdvisorySummary]:
        if not request.include_policy_search:
            return None

        query_text = request.query or (
            f"Refund eligibility, window, ceiling, and evidence rules for "
            f"{payment_type} {purpose_code} payment via {channel} with reason "
            f"{request.reason_code.value}."
        )
        try:
            raw = self._policy_query_fn(
                query_text,
                request.top_k,
                authorization_context={
                    "user_id": auth_context.user_id,
                    "role": auth_context.role.value,
                },
            )
            return PolicyAdvisorySummary(
                status=str(raw.get("status", "unavailable")),
                answer=raw.get("answer"),
                sources=list(raw.get("sources") or []),
                advisory=True,
            )
        except Exception as exc:
            logger.warning("Policy knowledge retrieval unavailable: %s", exc)
            return PolicyAdvisorySummary(
                status="unavailable",
                answer="Policy knowledge graph is currently unavailable; deterministic guardrails applied.",
                sources=[],
                advisory=True,
            )

    @staticmethod
    def _derive_next_action(guardrail_result: GuardrailResult) -> str:
        state = guardrail_result.final_decision_state
        tier = guardrail_result.required_approval_tier
        if state == DecisionState.REFER_COMPLIANCE:
            return "Route to Compliance Officer for clearance"
        if state == DecisionState.REFER_SCHEME:
            return "Route to specialist / scheme dispute review"
        if state == DecisionState.PENDING_COUNTERPARTY:
            return "Obtain confirmed counterparty return before approving payout"
        if state == DecisionState.PENDING_EVIDENCE:
            return "Collect and verify supporting PDF/invoice evidence"
        if state == DecisionState.REJECT:
            return "Notify customer that the request is not eligible under Policy v0.4"
        if state == DecisionState.CANCELLED:
            return "Close duplicate or cancelled request"
        if tier and tier != "STANDARD":
            return f"Awaiting {tier} human approval before staff execution"
        return "Eligible proposal saved; awaiting authorized staff execution"

    def _build_explanation(
        self,
        guardrail_result: GuardrailResult,
        policy_advisory: Optional[PolicyAdvisorySummary],
        evidence_checks: list[EvidenceCheckSummary],
        customer_found: bool,
    ) -> str:
        if self._explanation_fn is not None and policy_advisory is not None:
            try:
                return self._explanation_fn(
                    guardrail_result.final_decision_state.value,
                    guardrail_result,
                    policy_advisory,
                )
            except Exception as exc:
                logger.warning("Custom explanation function failed: %s", exc)

        parts = [
            f"Deterministic Policy {settings.POLICY_VERSION} outcome: "
            f"{guardrail_result.final_decision_state.value}."
        ]
        if guardrail_result.usd_equivalent is not None:
            parts.append(f"USD equivalent: ${guardrail_result.usd_equivalent:,.2f}.")
        if guardrail_result.required_approval_tier:
            parts.append(f"Approval tier: {guardrail_result.required_approval_tier}.")
        if guardrail_result.violations:
            rules = ", ".join(
                f"{v.rule_id} ({v.description})" for v in guardrail_result.violations
            )
            parts.append(f"Rules triggered: {rules}.")
        if evidence_checks:
            verified_count = sum(1 for item in evidence_checks if item.verified)
            parts.append(
                f"Evidence verified: {verified_count}/{len(evidence_checks)} documents."
            )
        if not customer_found:
            parts.append("Customer profile unavailable; fail-safe compliance routing applied.")
        if policy_advisory and policy_advisory.sources:
            parts.append(
                f"Advisory policy citations retrieved: {len(policy_advisory.sources)} source(s)."
            )
        elif policy_advisory:
            parts.append(f"Policy advisory status: {policy_advisory.status}.")
        return " ".join(parts)
