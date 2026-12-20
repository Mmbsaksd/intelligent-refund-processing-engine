"""
Refund case and decision schemas for the refund processing system.
"""
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import List, Optional, Dict, Any, Literal
from pydantic import BaseModel, Field, computed_field

class CaseStatus(str, Enum):
    """Refund case status."""
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"

class CaseClassification(str, Enum):
    """Case classification."""
    ERROR = "ERROR"
    DISPUTE = "DISPUTE"
    AUTHORIZED_RETURN = "AUTHORIZED_RETURN"
    DISCRETIONARY = "DISCRETIONARY"

class DecisionState(str, Enum):
    """Decision state from guardrail engine."""
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    PENDING_EVIDENCE = "PENDING_EVIDENCE"
    PENDING_COUNTERPARTY = "PENDING_COUNTERPARTY"
    REFER_COMPLIANCE = "REFER_COMPLIANCE"
    REFER_SCHEME = "REFER_SCHEME"
    CANCELLED = "CANCELLED"

class Eligibility(str, Enum):
    """Eligibility status."""
    TRUE = "true"
    FALSE = "false"
    CONDITIONAL = "conditional"

class ReasonCode(str, Enum):
    """Refund reason codes."""
    BANK_ERROR = "BANK_ERROR"
    DUPLICATE_DEBIT = "DUPLICATE_DEBIT"
    UNAUTHORIZED = "UNAUTHORIZED"
    BENEFICIARY_RETURN = "BENEFICIARY_RETURN"
    MERCHANT_CANCEL = "MERCHANT_CANCEL"
    PROCESSING_ERROR = "PROCESSING_ERROR"
    STATUTORY_REMEDY = "STATUTORY_REMEDY"
    DISCRETIONARY = "DISCRETIONARY"

class RefundCase(BaseModel):
    """Refund case schema."""
    case_id: str = Field(..., description="Unique case identifier")
    payment_id: str = Field(..., description="Payment ID")
    requester_id: str = Field(..., description="User ID of requester")
    channel: str = Field(..., description="Request channel")
    request_time: datetime = Field(..., description="Request timestamp")
    requested_amount_cents: int = Field(..., gt=0, description="Requested amount in cents")
    reason_code: ReasonCode = Field(..., description="Refund reason code")
    case_classification: Optional[CaseClassification] = Field(None, description="Case classification")
    evidence_refs: Optional[List[str]] = Field(None, description="Evidence file references")
    decision_state: DecisionState = Field(..., description="Decision state")
    eligibility: Optional[Eligibility] = Field(None, description="Eligibility status")
    matched_rule_ids: Optional[List[str]] = Field(None, description="Matched policy rule IDs")
    calculated_deadline: Optional[datetime] = Field(None, description="Calculated deadline")
    permitted_amount_cents: Optional[int] = Field(None, description="Permitted amount in cents")
    compliance_status: Optional[str] = Field(None, description="Compliance status")
    human_approval_required: bool = Field(default=False, description="Human approval required")
    explanation: Optional[str] = Field(None, description="Explanation text")
    next_action: Optional[str] = Field(None, description="Next action")
    external_recall_reference: Optional[str] = Field(None, description="External recall reference")
    refund_posting_id: Optional[str] = Field(None, description="Refund posting ID")
    return_funds_confirmed: bool = Field(default=False, description="Whether counterparty return funds have been confirmed")
    status: CaseStatus = Field(default=CaseStatus.OPEN, description="Case status")
    version: int = Field(default=1, description="Optimistic locking version")
    
    @computed_field
    @property
    def requested_amount_decimal(self) -> Decimal:
        """Requested amount as Decimal."""
        return Decimal(self.requested_amount_cents) / 100
    
    @computed_field
    @property
    def permitted_amount_decimal(self) -> Optional[Decimal]:
        """Permitted amount as Decimal."""
        if self.permitted_amount_cents is None:
            return None
        return Decimal(self.permitted_amount_cents) / 100

class GuardrailViolation(BaseModel):
    """Guardrail violation details."""
    rule_id: str = Field(..., description="Policy rule ID")
    description: str = Field(..., description="Violation description")
    severity: str = Field(..., description="Violation severity")
    override_allowed: bool = Field(default=False, description="Whether override is allowed")
    target_state: Optional[DecisionState] = Field(None, description="Target decision state for this violation")

class GuardrailResult(BaseModel):
    """Guardrail engine result."""
    passed: bool = Field(..., description="Whether guardrails passed")
    final_decision_state: DecisionState = Field(..., description="Final decision state")
    violations: List[GuardrailViolation] = Field(default_factory=list, description="Guardrail violations")
    calculated_deadline: Optional[datetime] = Field(None, description="Calculated deadline")
    usd_equivalent: Optional[Decimal] = Field(None, description="USD equivalent amount")
    required_approval_tier: Optional[str] = Field(None, description="Required approval tier")
    human_approval_required: bool = Field(default=False, description="Human approval required")
    permitted_amount_cents: Optional[int] = Field(None, description="Permitted amount in cents")
    
    @computed_field
    @property
    def permitted_amount_decimal(self) -> Optional[Decimal]:
        """Permitted amount as Decimal."""
        if self.permitted_amount_cents is None:
            return None
        return Decimal(self.permitted_amount_cents) / 100

class DecisionPayload(BaseModel):
    """Standardized decision payload."""
    eligibility: Eligibility = Field(..., description="Eligibility status")
    decision_state: DecisionState = Field(..., description="Decision state")
    reason_codes: List[str] = Field(..., description="Reason codes")
    rule_ids: List[str] = Field(..., description="Policy rule IDs")
    policy_version: str = Field(..., description="Policy version")
    evidence_required: bool = Field(default=False, description="Evidence required")
    refund_ceiling: Optional[Decimal] = Field(None, description="Refund ceiling")
    amount_remaining: Decimal = Field(..., description="Amount remaining")
    next_action: str = Field(..., description="Next action")
    human_approval_required: bool = Field(default=False, description="Human approval required")
    explanation: str = Field(..., description="Explanation text")

class CaseCreateRequest(BaseModel):
    """Request to create a new refund case."""
    payment_id: str = Field(..., description="Payment ID")
    requester_id: str = Field(..., description="User ID of requester")
    channel: Literal["WEB", "MOB", "API", "BR", "CONTACT_CENTER"] = Field(..., description="Request channel")
    requested_amount_cents: int = Field(..., gt=0, description="Requested amount in cents")
    reason_code: ReasonCode = Field(..., description="Refund reason code")
    evidence_refs: Optional[List[str]] = Field(None, description="Evidence file references")
    idempotency_key: Optional[str] = Field(None, description="Idempotency key")

class ValidateRequest(BaseModel):
    """Request to validate a proposed decision."""
    proposed_decision_state: DecisionState = Field(..., description="Proposed decision state")
    proposed_amount_cents: int = Field(..., gt=0, description="Proposed amount in cents")
    reason_code: ReasonCode = Field(..., description="Refund reason code")
    rule_ids: Optional[List[str]] = Field(None, description="Policy rule IDs")
    evidence_refs: Optional[List[str]] = Field(None, description="Optional evidence refs to validate")
    return_funds_confirmed: bool = Field(default=False, description="Whether counterparty return is confirmed")

class ProposeDecisionRequest(BaseModel):
    """Request to propose a decision."""
    decision_payload: DecisionPayload = Field(..., description="Decision payload")
    evidence_refs: Optional[List[str]] = Field(None, description="Evidence file references")

class ConfirmReturnRequest(BaseModel):
    """Human-only request to confirm returned counterparty funds."""
    external_recall_reference: str = Field(..., min_length=1, max_length=120, description="Recall or return settlement reference")
    confirmation_note: Optional[str] = Field(None, max_length=1000, description="Operator confirmation note")

class AuditTrailResponse(BaseModel):
    """Audit trail response."""
    case_id: str = Field(..., description="Case ID")
    events: List[Dict[str, Any]] = Field(..., description="Audit events")
    hash_chain_valid: bool = Field(..., description="Whether hash chain is valid")