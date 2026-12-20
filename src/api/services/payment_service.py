"""
Payment service for customer and payment lookups, PII masking, and financial calculations.
"""
from datetime import datetime
from decimal import Decimal
from typing import Optional, Dict, Any, List
from db.connection import get_db_connection
from schemas.payment import (
    CustomerProfile, PaymentDetails, CustomerSegment, 
    KYCStatus, AccountStatus, Channel, PaymentType, 
    PurposeCode, SettlementStatus
)
from schemas.auth import AuthContext, UserRole
from services.auth_service import AuthService

class PaymentService:
    """Service for payment and customer operations."""
    
    @staticmethod
    def get_customer_profile(customer_id: str) -> Optional[CustomerProfile]:
        """
        Get customer profile by ID.
        
        Args:
            customer_id: Customer ID
            
        Returns:
            Customer profile if found, None otherwise
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM customers WHERE customer_id = ?",
                (customer_id,)
            )
            customer = cursor.fetchone()
            
            if not customer:
                return None
            
            return CustomerProfile(
                customer_id=customer["customer_id"],
                full_name=customer["full_name"],
                segment=CustomerSegment(customer["segment"]),
                kyc_status=KYCStatus(customer["kyc_status"]),
                account_status=AccountStatus(customer["account_status"]),
                sanctions_flag=bool(customer["sanctions_flag"]),
                fraud_risk_score=customer["fraud_risk_score"],
            )
        finally:
            conn.close()
    
    @staticmethod
    def get_payment_details(
        payment_id: str,
        auth_context: Optional[AuthContext] = None
    ) -> Optional[PaymentDetails]:
        """
        Get payment details with optional PII masking for AI agents.
        
        Args:
            payment_id: Payment ID
            auth_context: Authentication context for PII masking
            
        Returns:
            Payment details if found, None otherwise
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM payments WHERE payment_id = ?",
                (payment_id,)
            )
            payment = cursor.fetchone()
            
            if not payment:
                return None
            
            # Convert to PaymentDetails
            payment_details = PaymentDetails(
                payment_id=payment["payment_id"],
                customer_id=payment["customer_id"],
                channel=Channel(payment["channel"]),
                type_code=PaymentType(payment["type_code"]),
                purpose_code=PurposeCode(payment["purpose_code"]),
                amount_cents=payment["amount_cents"],
                currency=payment["currency"],
                fx_reference_rate=payment["fx_reference_rate"],
                origin_country=payment["origin_country"],
                destination_country=payment["destination_country"],
                beneficiary_id=payment["beneficiary_id"],
                beneficiary_name=payment["beneficiary_name"],
                execution_time=datetime.fromisoformat(payment["execution_time"]),
                settlement_status=SettlementStatus(payment["settlement_status"]),
                payment_status=payment["payment_status"],
                original_fees_cents=payment["original_fees_cents"],
                cumulative_refunded_cents=payment["cumulative_refunded_cents"],
                policy_version=payment["policy_version"],
            )
            
            # Mask PII for AI agents if needed
            if auth_context and auth_context.role == UserRole.AI_AGENT_SERVICE:
                return payment_details.mask_for_ai_agent()
            
            return payment_details
        finally:
            conn.close()
    
    @staticmethod
    def get_customer_payments(
        customer_id: str,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        channel: Optional[Channel] = None,
        purpose_code: Optional[PurposeCode] = None,
        limit: int = 100,
        offset: int = 0
    ) -> List[PaymentDetails]:
        """
        Get payments for a customer with filters.
        
        Args:
            customer_id: Customer ID
            start_date: Start date filter
            end_date: End date filter
            channel: Channel filter
            purpose_code: Purpose code filter
            limit: Maximum number of results
            offset: Offset for pagination
            
        Returns:
            List of payment details
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            
            # Build query
            query = "SELECT * FROM payments WHERE customer_id = ?"
            params = [customer_id]
            
            if start_date:
                query += " AND execution_time >= ?"
                params.append(start_date.isoformat())
            
            if end_date:
                query += " AND execution_time <= ?"
                params.append(end_date.isoformat())
            
            if channel:
                query += " AND channel = ?"
                params.append(channel.value)
            
            if purpose_code:
                query += " AND purpose_code = ?"
                params.append(purpose_code.value)
            
            query += " ORDER BY execution_time DESC LIMIT ? OFFSET ?"
            params.extend([limit, offset])
            
            cursor.execute(query, params)
            payments = cursor.fetchall()
            
            return [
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
                for row in payments
            ]
        finally:
            conn.close()
    
    @staticmethod
    def calculate_usd_equivalent(
        amount_cents: int,
        fx_rate: str,
        currency: str
    ) -> Decimal:
        """
        Calculate USD equivalent amount.
        
        Args:
            amount_cents: Amount in cents
            fx_rate: FX reference rate as Decimal string
            currency: Currency code
            
        Returns:
            USD equivalent as Decimal
        """
        amount = Decimal(amount_cents) / 100
        rate = Decimal(fx_rate)
        
        if currency.upper() == "USD":
            return amount
        return amount * rate
    
    @staticmethod
    def get_remaining_principal(payment_id: str) -> Optional[Decimal]:
        """
        Get remaining principal for a payment.
        
        Args:
            payment_id: Payment ID
            
        Returns:
            Remaining principal in Decimal, None if payment not found
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT amount_cents, cumulative_refunded_cents 
                FROM payments WHERE payment_id = ?
                """,
                (payment_id,)
            )
            row = cursor.fetchone()
            
            if not row:
                return None
            
            remaining_cents = max(0, row["amount_cents"] - row["cumulative_refunded_cents"])
            return Decimal(remaining_cents) / 100
        finally:
            conn.close()
    
    @staticmethod
    def update_cumulative_refund(
        payment_id: str,
        refund_amount_cents: int
    ) -> bool:
        """
        Update cumulative refunded amount for a payment.
        
        Args:
            payment_id: Payment ID
            refund_amount_cents: Refund amount in cents
            
        Returns:
            True if successful, False otherwise
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            
            # Use atomic update with check
            cursor.execute(
                """
                UPDATE payments 
                SET cumulative_refunded_cents = cumulative_refunded_cents + ?
                WHERE payment_id = ? AND amount_cents >= cumulative_refunded_cents + ?
                """,
                (refund_amount_cents, payment_id, refund_amount_cents)
            )
            
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()
    
    @staticmethod
    def get_payment_summary(payment_id: str) -> Optional[Dict[str, Any]]:
        """
        Get payment summary with calculated fields.
        
        Args:
            payment_id: Payment ID
            
        Returns:
            Payment summary dictionary
        """
        payment = PaymentService.get_payment_details(payment_id)
        if not payment:
            return None
        
        customer = PaymentService.get_customer_profile(payment.customer_id)
        
        return {
            "payment": payment,
            "customer": customer,
            "usd_equivalent": payment.usd_equivalent,
            "remaining_amount_decimal": payment.remaining_amount_decimal,
            "remaining_amount_cents": payment.remaining_amount_cents,
            "cumulative_refunded_decimal": Decimal(payment.cumulative_refunded_cents) / 100,
        }