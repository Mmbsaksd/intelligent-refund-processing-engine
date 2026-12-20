"""
Approval workflow schemas for the refund processing system.
"""
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import List, Optional
from pydantic import BaseModel, Field, computed_field

class ApprovalTier(str, Enum):
    """Approval tiers for segregation of duties."""
    STANDARD = "STANDARD"
    MAKER_CHECKER = "MAKER_CHECKER"
    OPS_MANAGER = "OPS_MANAGER"
    COMPLIANCE_CLEARANCE = "COMPLIANCE_CLEARANCE"

class ApprovalStatus(str, Enum):
    """Approval request status."""
    PENDING = "PENDING"
    CHECKER_APPROVED = "CHECKER_APPROVED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"

class ApprovalDecision(str, Enum):
    """Approval decision."""
    APPROVE = "APPROVE"
    REJECT = "REJECT"

class ApprovalRequest(BaseModel):
    """Approval request schema."""
    approval_id: str = Field(..., description="Unique approval identifier")
    case_id: str = Field(..., description="Case ID")
    required_tier: ApprovalTier = Field(..., description="Required approval tier")
    maker_id: str = Field(..., description="Maker user ID")
    checker_id: Optional[str] = Field(None, description="Checker user ID")
    manager_id: Optional[str] = Field(None, description="Manager user ID")
    compliance_officer_id: Optional[str] = Field(None, description="Compliance officer ID")
    status: ApprovalStatus = Field(..., description="Approval status")
    comments: Optional[str] = Field(None, description="Comments")
    created_at: datetime = Field(..., description="Creation timestamp")
    updated_at: datetime = Field(..., description="Update timestamp")

class PendingApproval(BaseModel):
    """Pending approval response."""
    approval_id: str = Field(..., description="Approval ID")
    case_id: str = Field(..., description="Case ID")
    required_tier: ApprovalTier = Field(..., description="Required tier")
    maker_id: str = Field(..., description="Maker ID")
    maker_username: Optional[str] = Field(None, description="Maker username")
    request_time: datetime = Field(..., description="Request timestamp")
    amount_cents: int = Field(..., description="Amount in cents")
    currency: str = Field(..., description="Currency")
    customer_name: Optional[str] = Field(None, description="Customer name")
    reason_code: str = Field(..., description="Reason code")
    decision_state: str = Field(..., description="Decision state")
    
    @computed_field
    @property
    def amount_decimal(self) -> Decimal:
        """Amount as decimal."""
        return Decimal(self.amount_cents) / 100

class ApprovalDecisionInput(BaseModel):
    """Approval decision input."""
    decision: ApprovalDecision = Field(..., description="Approval decision")
    comments: Optional[str] = Field(None, description="Decision comments")

class ApprovalDecisionResponse(BaseModel):
    """Approval decision response."""
    approval_id: str = Field(..., description="Approval ID")
    case_id: str = Field(..., description="Case ID")
    decision: ApprovalDecision = Field(..., description="Decision")
    decided_by: str = Field(..., description="User who made the decision")
    comments: Optional[str] = Field(None, description="Comments")
    timestamp: datetime = Field(..., description="Decision timestamp")
    next_action: str = Field(..., description="Next action")

class ExecutionResult(BaseModel):
    """Refund execution result."""
    case_id: str = Field(..., description="Case ID")
    refund_posting_id: str = Field(..., description="Refund posting ID")
    executed_amount_cents: int = Field(..., description="Executed amount in cents")
    currency: str = Field(..., description="Currency")
    execution_time: datetime = Field(..., description="Execution timestamp")
    external_recall_reference: Optional[str] = Field(None, description="External recall reference")
    new_cumulative_refunded_cents: int = Field(..., description="New cumulative refunded amount")
    status: str = Field(..., description="Execution status")
    
    @computed_field
    @property
    def executed_amount_decimal(self) -> Decimal:
        """Executed amount as decimal."""
        return Decimal(self.executed_amount_cents) / 100

class IdempotencyKeyInput(BaseModel):
    """Idempotency key input for POST endpoints."""
    idempotency_key: Optional[str] = Field(None, description="Idempotency key")

class PendingApprovalsResponse(BaseModel):
    """Response containing pending approvals."""
    pending_approvals: List[PendingApproval] = Field(..., description="Pending approvals")
    total_count: int = Field(..., description="Total count")
    page: int = Field(default=1, description="Page number")
    page_size: int = Field(default=20, description="Page size")