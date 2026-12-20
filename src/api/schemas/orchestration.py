"""Schemas for end-to-end refund decision orchestration."""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from schemas.refund import (
    DecisionPayload,
    GuardrailResult,
    ReasonCode,
    RefundCase,
)


class OrchestrateRefundRequest(BaseModel):
    """Input to run the full policy-grounded refund orchestration flow."""

    payment_id: str = Field(..., min_length=1, description="Original payment ID")
    channel: Literal["WEB", "MOB", "API", "BR", "CONTACT_CENTER"] = Field(
        ..., description="Refund request channel"
    )
    requested_amount_cents: int = Field(
        ..., gt=0, description="Requested refund amount in minor units (cents)"
    )
    reason_code: ReasonCode = Field(..., description="Structured refund reason code")
    evidence_refs: list[str] = Field(
        default_factory=list,
        description="Stored evidence filenames to verify before decisioning",
    )
    case_id: Optional[str] = Field(
        default=None,
        description="Existing open case ID to evaluate instead of opening a new case",
    )
    query: Optional[str] = Field(
        default=None,
        description="Optional natural-language context for policy retrieval",
    )
    top_k: int = Field(default=5, ge=1, le=20, description="Policy chunks to retrieve")
    include_policy_search: bool = Field(
        default=True,
        description="Whether to query Neo4j policy knowledge graph for advisory citations",
    )
    idempotency_key: Optional[str] = Field(
        default=None, description="Optional idempotency key for case creation"
    )


class EvidenceCheckSummary(BaseModel):
    """Outcome of verifying one attached evidence artifact."""

    evidence_file_name: str
    verified: bool
    reason: Optional[str] = None
    matches: dict[str, bool] = Field(default_factory=dict)


class PolicyAdvisorySummary(BaseModel):
    """Advisory policy retrieval result (never overrides deterministic guardrails)."""

    status: str
    answer: Optional[str] = None
    sources: list[dict[str, Any]] = Field(default_factory=list)
    advisory: bool = True


class OrchestrationResult(BaseModel):
    """Structured output returned after orchestrating a refund request."""

    ok: bool
    outcome: str
    case: Optional[RefundCase] = None
    duplicate_linked: bool = False
    existing_case_id: Optional[str] = None
    guardrail_result: Optional[GuardrailResult] = None
    decision_payload: Optional[DecisionPayload] = None
    evidence_checks: list[EvidenceCheckSummary] = Field(default_factory=list)
    policy_advisory: Optional[PolicyAdvisorySummary] = None
    approval_required: bool = False
    required_approval_tier: Optional[str] = None
    next_action: str
    steps_executed: list[str] = Field(default_factory=list)
    executed_payout: bool = Field(
        default=False,
        description="Always false: orchestration can only propose, never execute payouts",
    )
