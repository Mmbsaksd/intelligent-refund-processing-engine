"""
Payment and customer schemas for the refund processing system.
"""
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field, computed_field

class CustomerSegment(str, Enum):
    """Customer segmentation."""
    RETAIL = "RET"
    PREMIUM = "PRM"
    SME = "SME"
    CORPORATE = "CORP"
    INSTITUTIONAL = "INST"

class KYCStatus(str, Enum):
    """KYC verification status."""
    VERIFIED = "VERIFIED"
    PENDING = "PENDING"
    REJECTED = "REJECTED"
    SUSPENDED = "SUSPENDED"

class AccountStatus(str, Enum):
    """Account status."""
    ACTIVE = "ACTIVE"
    DORMANT = "DORMANT"
    FROZEN = "FROZEN"
    CLOSED = "CLOSED"

class Channel(str, Enum):
    """Payment channels."""
    MOBILE = "MOB"
    WEB = "WEB"
    BRANCH = "BR"
    API = "API"
    RELATIONSHIP_MANAGER = "RM"

class PaymentType(str, Enum):
    """Payment type codes."""
    P01 = "P01"
    P02 = "P02"
    P03 = "P03"
    P04 = "P04"
    P05 = "P05"
    P06 = "P06"
    P07 = "P07"

class PurposeCode(str, Enum):
    """Payment purpose codes."""
    GOODS = "GOODS"
    SERVICES = "SERVICES"
    FAMILY = "FAMILY"
    SUPPLIER = "SUPPLIER"
    EDUCATION = "EDUCATION"
    MEDICAL = "MEDICAL"
    TAX = "TAX"
    OTHER = "OTHER"
    MISSING = "MISSING"

class SettlementStatus(str, Enum):
    """Settlement status."""
    PENDING = "PENDING"
    SETTLED = "SETTLED"
    FAILED = "FAILED"
    NOT_SETTLED = "NOT_SETTLED"
    IN_PROGRESS = "IN_PROGRESS"
    CANCELLED = "CANCELLED"

class CustomerProfile(BaseModel):
    """Customer profile schema."""
    customer_id: str = Field(..., description="Unique customer identifier")
    full_name: str = Field(..., description="Customer's full name")
    segment: CustomerSegment = Field(..., description="Customer segment")
    kyc_status: KYCStatus = Field(..., description="KYC verification status")
    account_status: AccountStatus = Field(..., description="Account status")
    sanctions_flag: bool = Field(default=False, description="Sanctions flag")
    fraud_risk_score: float = Field(default=0.0, description="Fraud risk score (0.0-1.0)")

class PaymentDetails(BaseModel):
    """Payment details schema with masking support for AI agents."""
    payment_id: str = Field(..., description="Unique payment identifier")
    customer_id: str = Field(..., description="Customer ID")
    channel: Channel = Field(..., description="Payment channel")
    type_code: PaymentType = Field(..., description="Payment type code")
    purpose_code: PurposeCode = Field(..., description="Payment purpose")
    amount_cents: int = Field(..., description="Amount in minor units (cents)")
    currency: str = Field(..., description="Currency code")
    fx_reference_rate: str = Field(..., description="FX reference rate as Decimal string")
    origin_country: str = Field(..., description="Origin country")
    destination_country: str = Field(..., description="Destination country")
    beneficiary_id: Optional[str] = Field(None, description="Beneficiary identifier")
    beneficiary_name: Optional[str] = Field(None, description="Beneficiary name")
    execution_time: datetime = Field(..., description="Payment execution timestamp")
    settlement_status: SettlementStatus = Field(..., description="Settlement status")
    payment_status: str = Field(..., description="Payment status")
    original_fees_cents: int = Field(default=0, description="Original fees in cents")
    cumulative_refunded_cents: int = Field(default=0, description="Cumulative refunded amount in cents")
    policy_version: str = Field(default="v0.4", description="Policy version")
    
    @computed_field
    @property
    def amount_decimal(self) -> Decimal:
        """Amount as Decimal."""
        return Decimal(self.amount_cents) / 100
    
    @computed_field
    @property
    def remaining_amount_cents(self) -> int:
        """Remaining amount available for refund in cents."""
        return max(0, self.amount_cents - self.cumulative_refunded_cents)
    
    @computed_field
    @property
    def remaining_amount_decimal(self) -> Decimal:
        """Remaining amount as Decimal."""
        return Decimal(self.remaining_amount_cents) / 100
    
    @computed_field
    @property
    def usd_equivalent(self) -> Decimal:
        """USD equivalent amount."""
        if self.currency.upper() == "USD":
            return self.amount_decimal
        return Decimal(self.fx_reference_rate) * self.amount_decimal
    
    def mask_for_ai_agent(self) -> "PaymentDetails":
        """Return a masked version for AI agent access with comprehensive PII protection."""
        masked = self.model_copy()

        # Mask beneficiary information
        if masked.beneficiary_id:
            masked.beneficiary_id = f"XXXX-{masked.beneficiary_id[-4:]}" if len(masked.beneficiary_id) > 4 else "XXXX"

        # Mask beneficiary name (preserve first letter only)
        if masked.beneficiary_name:
            parts = masked.beneficiary_name.split()
            if len(parts) > 0:
                masked.beneficiary_name = f"{parts[0][0]}******" if len(parts[0]) > 1 else "X******"

        return masked

class PaymentResponse(BaseModel):
    """Payment response with customer context."""
    payment: PaymentDetails
    customer: Optional[CustomerProfile] = None
    
class CustomerPaymentQuery(BaseModel):
    """Query for customer payments."""
    customer_id: Optional[str] = Field(None, description="Customer ID filter")
    start_date: Optional[datetime] = Field(None, description="Start date filter")
    end_date: Optional[datetime] = Field(None, description="End date filter")
    channel: Optional[Channel] = Field(None, description="Channel filter")
    purpose_code: Optional[PurposeCode] = Field(None, description="Purpose code filter")
