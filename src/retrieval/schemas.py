from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class GuardrailDecision(str, Enum):
    ALLOW = "allow"
    BLOCK = "block"
    CLARIFICATION_REQUIRED = "clarification_required"
    AUTHORIZATION_REQUIRED = "authorization_required"


class GuardrailResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: GuardrailDecision
    reason_code: str
    message: str


class CustomerInformation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: str | None = None
    transaction_id: str | None = None
    payment_reference: str | None = None
    merchant: str | None = None
    amount: str | None = None
    currency: str | None = None
    transaction_date: str | None = None
    payment_method: str | None = None
    refund_amount: str | None = None
    refund_reason: str | None = None
    order_status: str | None = None
    provenance: dict[str, str] = Field(default_factory=dict)
    missing_fields: list[str] = Field(default_factory=list)


class QueryUnderstanding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    original_query: str
    normalized_query: str
    intent: str
    entities: list[str] = Field(default_factory=list)
    customer_information: CustomerInformation
    missing_information: list[str] = Field(default_factory=list)
    retrieval_queries: list[str] = Field(default_factory=list)
    searchable_terms: list[str] = Field(default_factory=list)
    requires_clarification: bool = False


class RetrievalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=50)
    application_context: dict[str, Any] | None = None
    authorization_context: dict[str, Any] | None = None


class RetrievalStatus(str, Enum):
    ANSWERED = "answered"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    CLARIFICATION_REQUIRED = "clarification_required"
    AUTHORIZATION_REQUIRED = "authorization_required"
    INVALID_REQUEST = "invalid_request"
    GUARDRAIL_REJECTED = "guardrail_rejected"
    RETRIEVAL_FAILURE = "retrieval_failure"
    GENERATION_FAILURE = "generation_failure"
    OUTPUT_VALIDATION_FAILED = "output_validation_failed"


class ContextResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    sources: list[dict[str, Any]] = Field(default_factory=list)
    truncated: bool = False
    sufficient: bool = False


class RetrievalResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: RetrievalStatus
    answer: str
    sources: list[dict[str, Any]] = Field(default_factory=list)
    query_understanding: QueryUnderstanding | None = None
    guardrail: GuardrailResult | None = None
    error: str | None = None
    retrieval_mode: str = "hybrid"
    partial_retrieval: bool = False
    diagnostics: dict[str, Any] = Field(default_factory=dict)
