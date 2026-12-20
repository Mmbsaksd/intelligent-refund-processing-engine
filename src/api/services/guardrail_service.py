"""
Deterministic guardrail engine for Policy v0.4 rules.
Pure Python implementation with zero LLM dependencies.
"""
import hashlib
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Optional, Tuple, Any
from zoneinfo import ZoneInfo
from db.connection import get_db_connection
from config import settings
from schemas.refund import (
    GuardrailResult, GuardrailViolation, DecisionState, 
    ReasonCode, Eligibility
)
from schemas.payment import PaymentDetails
from services.payment_service import PaymentService

class DeterministicGuardrailService:
    """Deterministic guardrail engine implementing Policy v0.4."""
    
    # US Federal Holidays for business day calculations (2024-2025)
    US_FEDERAL_HOLIDAYS = settings.US_FEDERAL_HOLIDAYS
    
    @staticmethod
    def run_guardrails(
        case_id: str,
        payment_details: PaymentDetails,
        proposed_decision_state: DecisionState,
        proposed_amount_cents: int,
        reason_code: ReasonCode,
        rule_ids: Optional[List[str]] = None
    ) -> GuardrailResult:
        """
        Run deterministic guardrails on a proposed decision.
        
        Args:
            case_id: Case ID
            payment_details: Payment details
            proposed_decision_state: Proposed decision state
            proposed_amount_cents: Proposed amount in cents
            reason_code: Refund reason code
            rule_ids: Optional policy rule IDs
            
        Returns:
            Guardrail result with violations and final decision
        """
        violations: List[GuardrailViolation] = []
        final_decision_state = proposed_decision_state
        usd_equivalent = None
        required_approval_tier = None
        human_approval_required = False
        permitted_amount_cents = proposed_amount_cents
        calculated_deadline = None
        
        # Get customer profile for sanctions check
        customer = PaymentService.get_customer_profile(payment_details.customer_id)
        
        # 1. Duplicate Case Gate (Policy Section 8)
        duplicate_check = DeterministicGuardrailService._check_duplicate_case(
            case_id, payment_details.payment_id, reason_code
        )
        if duplicate_check:
            violations.append(duplicate_check)
            if duplicate_check.severity == "BLOCKING":
                final_decision_state = DecisionState.CANCELLED
        
        # 2. Sanctions & Corridor Overrides (REF-JUR-02, REF-JUR-03)
        if not any(v.rule_id in {"REF-JUR-02", "REF-JUR-03"} for v in violations):
            sanctions_violations = DeterministicGuardrailService._check_sanctions_corridor(
                customer, payment_details.destination_country
            )
            violations.extend(sanctions_violations)
            if sanctions_violations:
                final_decision_state = DecisionState.REFER_COMPLIANCE
                human_approval_required = True
        
        # 3. Purpose Overrides (REF-PUR-03 to REF-PUR-06)
        purpose_violations = DeterministicGuardrailService._check_purpose_overrides(
            payment_details.purpose_code.value, reason_code
        )
        violations.extend(purpose_violations)
        for violation in purpose_violations:
            if violation.severity == "BLOCKING":
                if "REFER_SCHEME" in violation.description:
                    final_decision_state = DecisionState.REFER_SCHEME
                else:
                    final_decision_state = DecisionState.REJECT
        
        # 4. US Bank Processing Calendar & Deadline Math
        deadline_result = DeterministicGuardrailService._calculate_deadline(
            payment_details.type_code.value,
            payment_details.channel.value,
            payment_details.execution_time,
            reason_code
        )
        calculated_deadline = deadline_result["deadline"]
        if not deadline_result["within_window"]:
            violations.append(GuardrailViolation(
                rule_id="REF-TIME-01",
                description=f"Request outside processing window. Deadline was {calculated_deadline}",
                severity="BLOCKING",
                override_allowed=False
            ))
            final_decision_state = DecisionState.PENDING_COUNTERPARTY
        
        # 5. Financial & Original-Execution FX Ceiling Math
        financial_result = DeterministicGuardrailService._check_financial_limits(
            payment_details,
            proposed_amount_cents,
            reason_code
        )
        usd_equivalent = financial_result["usd_equivalent"]
        violations.extend(financial_result["violations"])
        
        if financial_result["exceeds_ceiling"]:
            final_decision_state = DecisionState.REJECT
        
        if financial_result["partial_refund"]:
            human_approval_required = True
        
        permitted_amount_cents = financial_result["permitted_amount_cents"]
        
        # 6. External Settlement / Recall Gate (Policy Section 5.8)
        if payment_details.settlement_status.value == "SETTLED":
            recall_violation = DeterministicGuardrailService._check_external_settlement(
                payment_details, reason_code
            )
            if recall_violation:
                violations.append(recall_violation)
                final_decision_state = DecisionState.PENDING_COUNTERPARTY
        
        # 7. Approval Tier Assignment (Policy Section 8 & 11.3)
        if final_decision_state == DecisionState.APPROVE and usd_equivalent:
            required_approval_tier = DeterministicGuardrailService._assign_approval_tier(
                usd_equivalent,
                payment_details.channel.value
            )
        
        # Determine if guardrails passed
        passed = len([v for v in violations if v.severity == "BLOCKING"]) == 0
        
        return GuardrailResult(
            passed=passed,
            final_decision_state=final_decision_state,
            violations=violations,
            calculated_deadline=calculated_deadline,
            usd_equivalent=usd_equivalent,
            required_approval_tier=required_approval_tier,
            human_approval_required=human_approval_required,
            permitted_amount_cents=permitted_amount_cents
        )
    
    @staticmethod
    def _check_duplicate_case(
        case_id: str,
        payment_id: str,
        reason_code: ReasonCode
    ) -> Optional[GuardrailViolation]:
        """Check for duplicate open cases."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT case_id FROM refund_cases 
                WHERE payment_id = ? AND reason_code = ? AND status = 'OPEN'
                """,
                (payment_id, reason_code.value)
            )
            duplicate = cursor.fetchone()
            
            if duplicate and duplicate["case_id"] != case_id:
                return GuardrailViolation(
                    rule_id="REF-DUP-01",
                    description=f"Duplicate open case {duplicate['case_id']} exists for same payment and reason",
                    severity="BLOCKING",
                    override_allowed=False
                )
            return None
        finally:
            conn.close()
    
    @staticmethod
    def _check_sanctions_corridor(
        customer: Optional[Any],
        destination_country: str
    ) -> List[GuardrailViolation]:
        """Check sanctions and corridor restrictions."""
        violations = []
        
        # Check customer sanctions flag
        if customer and customer.sanctions_flag:
            violations.append(GuardrailViolation(
                rule_id="REF-JUR-02",
                description="Customer has sanctions flag",
                severity="BLOCKING",
                override_allowed=True  # Compliance can override
            ))
        
        # Check destination country
        normalized_dest = destination_country.strip().upper()
        if normalized_dest not in settings.ALLOWED_DESTINATIONS:
            violations.append(GuardrailViolation(
                rule_id="REF-JUR-03",
                description=f"Destination country '{destination_country}' not in approved list",
                severity="BLOCKING",
                override_allowed=True  # Compliance can override
            ))
        
        return violations
    
    @staticmethod
    def _check_purpose_overrides(
        purpose_code: str,
        reason_code: ReasonCode
    ) -> List[GuardrailViolation]:
        """Check purpose-based restrictions."""
        violations = []
        
        # EDUCATION or MEDICAL: Discretionary refund NOT permitted
        if purpose_code in {"EDUCATION", "MEDICAL"}:
            if reason_code == ReasonCode.DISCRETIONARY:
                violations.append(GuardrailViolation(
                    rule_id="REF-PUR-03" if purpose_code == "EDUCATION" else "REF-PUR-04",
                    description=f"Discretionary refund not permitted for {purpose_code} purpose",
                    severity="BLOCKING",
                    override_allowed=False
                ))
            elif reason_code in {
                ReasonCode.BANK_ERROR, ReasonCode.DUPLICATE_DEBIT,
                ReasonCode.UNAUTHORIZED, ReasonCode.BENEFICIARY_RETURN
            }:
                violations.append(GuardrailViolation(
                    rule_id="REF-PUR-05",
                    description=f"{purpose_code} refund requires specialist review",
                    severity="BLOCKING",
                    override_allowed=True  # Scheme specialist can review
                ))
        
        # FAMILY or TAX: No discretionary refund
        elif purpose_code in {"FAMILY", "TAX"} and reason_code == ReasonCode.DISCRETIONARY:
            violations.append(GuardrailViolation(
                rule_id="REF-PUR-06",
                description=f"Discretionary refund not permitted for {purpose_code} purpose",
                severity="BLOCKING",
                override_allowed=False
            ))
        
        # OTHER or missing/inconsistent
        elif purpose_code == "OTHER":
            violations.append(GuardrailViolation(
                rule_id="REF-PUR-07",
                description="OTHER purpose requires evidence or compliance review",
                severity="WARNING",
                override_allowed=True
            ))
        
        return violations
    
    @staticmethod
    def _calculate_deadline(
        type_code: str,
        channel: str,
        execution_time: datetime,
        reason_code: ReasonCode
    ) -> Dict[str, Any]:
        """Calculate processing deadline based on policy windows."""
        # Convert to bank timezone
        bank_tz = ZoneInfo(settings.BANK_TIMEZONE)
        execution_local = execution_time.astimezone(bank_tz)
        now_local = datetime.now(bank_tz)
        
        # Get window rule
        window_rule = settings.PROCESSING_WINDOWS.get(type_code, {}).get(channel)
        if not window_rule:
            return {
                "deadline": None,
                "within_window": True  # No rule, assume valid
            }
        
        # Bank error, duplicate debit, unauthorized override ordinary windows
        if reason_code in {
            ReasonCode.BANK_ERROR, 
            ReasonCode.DUPLICATE_DEBIT, 
            ReasonCode.UNAUTHORIZED
        }:
            # Extended window for error cases
            deadline = execution_local + timedelta(days=30)
        else:
            # Calculate based on window rule
            value = window_rule["value"]
            unit = window_rule["unit"]
            
            if unit == "hours":
                deadline = execution_local + timedelta(hours=value)
            elif unit == "calendar_days":
                deadline = execution_local + timedelta(days=value)
            elif unit == "business_days":
                deadline = DeterministicGuardrailService._add_business_days(
                    execution_local, value
                )
            else:
                deadline = execution_local + timedelta(days=value)  # fallback
        
        # Check if within window (inclusive through 23:59:59)
        deadline_end = deadline.replace(hour=23, minute=59, second=59, microsecond=999999)
        within_window = now_local <= deadline_end
        
        return {
            "deadline": deadline,
            "within_window": within_window
        }
    
    @staticmethod
    def _add_business_days(start_date: datetime, business_days: int) -> datetime:
        """Add business days excluding weekends and US federal holidays."""
        current = start_date
        days_added = 0
        
        while days_added < business_days:
            current += timedelta(days=1)
            
            # Skip weekends
            if current.weekday() >= 5:  # 5=Saturday, 6=Sunday
                continue
            
            # Skip US federal holidays
            date_str = current.strftime("%Y-%m-%d")
            if date_str in DeterministicGuardrailService.US_FEDERAL_HOLIDAYS:
                continue
            
            days_added += 1
        
        return current
    
    @staticmethod
    def _check_financial_limits(
        payment_details: PaymentDetails,
        requested_amount_cents: int,
        reason_code: ReasonCode
    ) -> Dict[str, Any]:
        """Check financial limits and FX ceilings."""
        violations = []
        exceeds_ceiling = False
        partial_refund = False
        permitted_amount_cents = requested_amount_cents
        
        # Calculate USD equivalent
        usd_equivalent = payment_details.usd_equivalent * (
            Decimal(requested_amount_cents) / Decimal(payment_details.amount_cents)
        )
        
        # Check remaining principal
        remaining_cents = payment_details.remaining_amount_cents
        if requested_amount_cents > remaining_cents:
            violations.append(GuardrailViolation(
                rule_id="REF-FIN-01",
                description=f"Requested amount ({requested_amount_cents/100:.2f}) exceeds remaining principal ({remaining_cents/100:.2f})",
                severity="BLOCKING",
                override_allowed=False
            ))
            permitted_amount_cents = remaining_cents
        
        # Check partial refund lock
        if requested_amount_cents < payment_details.amount_cents:
            if payment_details.type_code.value not in {"P04", "P07"}:
                partial_refund = True
                violations.append(GuardrailViolation(
                    rule_id="REF-FIN-02",
                    description="Partial refund requires operations approval",
                    severity="WARNING",
                    override_allowed=True
                ))
        
        # Check USD-equivalent ceiling
        type_code = payment_details.type_code.value
        channel = payment_details.channel.value
        ceiling = settings.FINANCIAL_CEILINGS.get(type_code, {}).get(channel)
        
        if ceiling:
            ceiling_decimal = Decimal(ceiling)
            if usd_equivalent > ceiling_decimal:
                exceeds_ceiling = True
                violations.append(GuardrailViolation(
                    rule_id="REF-FIN-03",
                    description=f"USD equivalent ({usd_equivalent:.2f}) exceeds ceiling ({ceiling:.2f}) for {type_code}/{channel}",
                    severity="BLOCKING",
                    override_allowed=False
                ))
        
        return {
            "usd_equivalent": usd_equivalent,
            "violations": violations,
            "exceeds_ceiling": exceeds_ceiling,
            "partial_refund": partial_refund,
            "permitted_amount_cents": permitted_amount_cents
        }
    
    @staticmethod
    def _check_external_settlement(
        payment_details: PaymentDetails,
        reason_code: ReasonCode
    ) -> Optional[GuardrailViolation]:
        """Check external settlement gate."""
        # For settled payments without confirmed return
        if reason_code not in {
            ReasonCode.BENEFICIARY_RETURN,
            ReasonCode.MERCHANT_CANCEL
        }:
            return GuardrailViolation(
                rule_id="REF-SET-01",
                description="Funds settled externally - requires counterparty confirmation",
                severity="BLOCKING",
                override_allowed=True
            )
        return None
    
    @staticmethod
    def _assign_approval_tier(
        usd_equivalent: Decimal,
        channel: str
    ) -> str:
        """Assign approval tier based on USD equivalent and channel."""
        if usd_equivalent > Decimal(settings.MAKER_CHECKER_TIER_MAX):
            return "OPS_MANAGER"
        elif usd_equivalent > Decimal(settings.STANDARD_TIER_MAX) or (
            channel == "API" and usd_equivalent > Decimal(50000)
        ):
            return "MAKER_CHECKER"
        else:
            return "STANDARD"