"""
Payment endpoints for customer and payment lookups.
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Query
from schemas.payment import PaymentDetails, CustomerProfile, PaymentResponse, CustomerPaymentQuery
from schemas.auth import AuthContext, UserRole
from services.payment_service import PaymentService
from endpoints.deps import get_current_user, get_payment_for_customer

router = APIRouter()

@router.get("/customers/{customer_id}", response_model=CustomerProfile)
async def get_customer_profile(
    customer_id: str,
    current_user: AuthContext = Depends(get_current_user)
) -> CustomerProfile:
    """
    Get customer profile by ID.
    
    Enforces Anti-IDOR: CUSTOMER role can only access own profile.
    """
    # Anti-IDOR check
    if current_user.role == UserRole.CUSTOMER:
        if current_user.linked_customer_id != customer_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to access this customer profile"
            )
    
    customer = PaymentService.get_customer_profile(customer_id)
    if not customer:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer not found"
        )
    
    return customer

@router.get("/payments/{payment_id}", response_model=PaymentResponse)
async def get_payment_details(
    payment_id: str,
    current_user: AuthContext = Depends(get_current_user)
) -> PaymentResponse:
    """
    Get payment details with PII masking for AI agents.
    
    Returns original payment record, FX reference rate, USD equivalent,
    cumulative refunded amount, and amount remaining.
    """
    # Get payment with anti-IDOR enforcement
    payment_row = get_payment_for_customer(payment_id, current_user)
    
    payment = PaymentService.get_payment_details(payment_id, current_user)
    if not payment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment not found"
        )
    
    # Get customer profile if authorized
    customer = None
    if current_user.role != UserRole.AI_AGENT_SERVICE:
        customer = PaymentService.get_customer_profile(payment.customer_id)
    
    return PaymentResponse(payment=payment, customer=customer)

@router.get("/payments")
async def get_customer_payments(
    customer_id: Optional[str] = Query(None, description="Customer ID filter"),
    start_date: Optional[str] = Query(None, description="Start date (ISO format)"),
    end_date: Optional[str] = Query(None, description="End date (ISO format)"),
    channel: Optional[str] = Query(None, description="Channel filter"),
    purpose_code: Optional[str] = Query(None, description="Purpose code filter"),
    limit: int = Query(100, ge=1, le=1000, description="Maximum results"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
    current_user: AuthContext = Depends(get_current_user)
) -> List[PaymentDetails]:
    """
    Get payments with filters.
    
    CUSTOMER role can only query own payments.
    """
    from datetime import datetime
    from schemas.payment import Channel, PurposeCode
    
    # Convert query params
    start_dt = datetime.fromisoformat(start_date) if start_date else None
    end_dt = datetime.fromisoformat(end_date) if end_date else None
    channel_enum = Channel(channel) if channel else None
    purpose_enum = PurposeCode(purpose_code) if purpose_code else None
    
    # Anti-IDOR: CUSTOMER can only query own payments
    if current_user.role == UserRole.CUSTOMER:
        if customer_id and customer_id != current_user.linked_customer_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to query other customers' payments"
            )
        # Force customer_id to linked customer
        customer_id = current_user.linked_customer_id
    
    if not customer_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="customer_id is required for this user role"
        )
    
    payments = PaymentService.get_customer_payments(
        customer_id=customer_id,
        start_date=start_dt,
        end_date=end_dt,
        channel=channel_enum,
        purpose_code=purpose_enum,
        limit=limit,
        offset=offset
    )
    
    # Apply PII masking for AI agents
    if current_user.role == UserRole.AI_AGENT_SERVICE:
        return [p.mask_for_ai_agent() for p in payments]
    
    return payments

@router.get("/payments/{payment_id}/remaining")
async def get_remaining_principal(
    payment_id: str,
    current_user: AuthContext = Depends(get_current_user)
):
    """
    Get remaining principal for a payment.
    """
    # Get payment with anti-IDOR enforcement
    get_payment_for_customer(payment_id, current_user)
    
    remaining = PaymentService.get_remaining_principal(payment_id)
    if remaining is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment not found"
        )
    
    return {
        "payment_id": payment_id,
        "remaining_principal": float(remaining),
        "remaining_cents": int(remaining * 100)
    }