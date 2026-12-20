"""
Payment endpoints for customer and payment lookups.
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Query
from schemas.payment import PaymentDetails, CustomerProfile, PaymentResponse, CustomerPaymentQuery
from schemas.auth import AuthContext, UserRole
from services.payment_service import PaymentService
from endpoints.deps import get_current_user, get_payment_for_customer, require_roles
from db.connection import get_db_connection

router = APIRouter()

@router.get("/customers", response_model=List[CustomerProfile])
async def list_customers(
    search: Optional[str] = Query(None, description="Search by customer ID or name"),
    limit: int = Query(50, ge=1, le=200),
    current_user: AuthContext = Depends(require_roles([
        UserRole.OPS_MAKER, UserRole.OPS_CHECKER, UserRole.OPS_MANAGER,
        UserRole.COMPLIANCE_OFFICER, UserRole.AI_AGENT_SERVICE,
    ])),
) -> List[CustomerProfile]:
    """List customers for staff workflows (masked name for AI agent)."""
    conn = get_db_connection()
    try:
        if search:
            like = f"%{search.strip()}%"
            rows = conn.execute(
                "SELECT * FROM customers WHERE customer_id LIKE ? OR full_name LIKE ? "
                "ORDER BY customer_id LIMIT ?",
                (like, like, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM customers ORDER BY customer_id LIMIT ?",
                (limit,),
            ).fetchall()
        customers = [
            CustomerProfile(
                customer_id=row["customer_id"],
                full_name=(
                    row["full_name"][0] + "******"
                    if current_user.role == UserRole.AI_AGENT_SERVICE and row["full_name"]
                    else row["full_name"]
                ),
                segment=row["segment"],
                kyc_status=row["kyc_status"],
                account_status=row["account_status"],
                sanctions_flag=bool(row["sanctions_flag"]),
                fraud_risk_score=row["fraud_risk_score"],
            )
            for row in rows
        ]
        return customers
    finally:
        conn.close()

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
    search: Optional[str] = Query(None, description="Search by payment ID, customer, or beneficiary"),
    payment_status: Optional[str] = Query(None, description="Filter by payment status"),
    start_date: Optional[str] = Query(None, description="Start date (ISO format)"),
    end_date: Optional[str] = Query(None, description="End date (ISO format)"),
    channel: Optional[str] = Query(None, description="Channel filter"),
    purpose_code: Optional[str] = Query(None, description="Purpose code filter"),
    limit: int = Query(100, ge=1, le=1000, description="Maximum results"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
    current_user: AuthContext = Depends(get_current_user)
) -> List[PaymentDetails]:
    """Get payments with search & filters. CUSTOMER role is restricted to own payments."""
    from datetime import datetime
    from schemas.payment import Channel, PaymentType, PurposeCode, SettlementStatus

    if current_user.role == UserRole.CUSTOMER:
        if customer_id and customer_id != current_user.linked_customer_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to query other customers' payments"
            )
        customer_id = current_user.linked_customer_id

    clauses: list[str] = []
    params: list[object] = []
    if customer_id:
        clauses.append("customer_id = ?")
        params.append(customer_id)
    if search:
        like = f"%{search.strip()}%"
        clauses.append("(payment_id LIKE ? OR customer_id LIKE ? OR COALESCE(beneficiary_name, '') LIKE ?)")
        params.extend([like, like, like])
    if payment_status:
        clauses.append("UPPER(payment_status) = ?")
        params.append(payment_status.strip().upper())
    if start_date:
        clauses.append("execution_time >= ?")
        params.append(datetime.fromisoformat(start_date).isoformat())
    if end_date:
        clauses.append("execution_time <= ?")
        params.append(datetime.fromisoformat(end_date).isoformat())
    if channel:
        clauses.append("channel = ?")
        params.append(Channel(channel).value)
    if purpose_code:
        clauses.append("purpose_code = ?")
        params.append(PurposeCode(purpose_code).value)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    conn = get_db_connection()
    try:
        rows = conn.execute(
            f"SELECT * FROM payments {where_sql} ORDER BY execution_time DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        payments = [
            PaymentDetails(
                payment_id=row["payment_id"],
                customer_id=row["customer_id"],
                channel=Channel(row["channel"]),
                type_code=PaymentType(row["type_code"]),
                purpose_code=PurposeCode(row["purpose_code"]),
                amount_cents=row["amount_cents"],
                currency=row["currency"],
                fx_reference_rate=row["fx_reference_rate"],
                origin_country=row["origin_country"],
                destination_country=row["destination_country"],
                beneficiary_id=row["beneficiary_id"],
                beneficiary_name=row["beneficiary_name"],
                execution_time=datetime.fromisoformat(row["execution_time"]),
                settlement_status=SettlementStatus(row["settlement_status"]),
                payment_status=row["payment_status"],
                original_fees_cents=row["original_fees_cents"],
                cumulative_refunded_cents=row["cumulative_refunded_cents"],
                policy_version=row["policy_version"],
            )
            for row in rows
        ]
    finally:
        conn.close()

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