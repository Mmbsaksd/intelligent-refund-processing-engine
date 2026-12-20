from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator


class PolicyQueryStatus(str, Enum):
    ANSWERED = "answered"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    CLARIFICATION_REQUIRED = "clarification_required"
    AUTHORIZATION_REQUIRED = "authorization_required"
    INVALID_REQUEST = "invalid_request"
    GUARDRAIL_REJECTED = "guardrail_rejected"
    RETRIEVAL_FAILURE = "retrieval_failure"
    GENERATION_FAILURE = "generation_failure"
    OUTPUT_VALIDATION_FAILED = "output_validation_failed"


class PolicyQueryRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=4000)
    top_k: int = Field(default=5, ge=1, le=50)

    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Query cannot be empty.")
        return value.strip()


class PolicyQueryResponse(BaseModel):
    status: PolicyQueryStatus
    answer: str
    sources: list[dict[str, Any]]
    advisory: bool = True
    retrieval_mode: str = "hybrid"
    partial_retrieval: bool = False
    diagnostics: dict[str, Any] = Field(default_factory=dict)


class PolicyIngestionResponse(BaseModel):
    filename: str
    records: int
    chunks_indexed: int
    job_id: str | None = None
    status: str = "COMPLETED"


class PolicyIngestionJob(BaseModel):
    job_id: str
    filename: str
    actor_user_id: str
    status: str
    records: int = 0
    chunks_indexed: int = 0
    error_message: str | None = None
    created_at: str
    updated_at: str
