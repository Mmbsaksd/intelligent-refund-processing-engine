"""
Deterministic guardrail engine for Policy v0.4 rules.
Pure Python implementation with zero LLM dependencies.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Dict, List, Optional, Tuple, Any
from zoneinfo import ZoneInfo
from db.connection import get_db_connection
from backend_config import settings
from schemas.refund import (
    GuardrailResult, GuardrailViolation, DecisionState, 
    ReasonCode, Eligibility
)
from schemas.payment import PaymentDetails
from services.payment_service import PaymentService

class DeterministicGuardrailService:
    """Deterministic guardrail engine implementing Policy v0.4."""
    
    # US Federal Holidays for business day calculations
    US_FEDERAL_HOLIDAYS = settings.US_FEDERAL_HOLIDAYS
    
    @staticmethod
    def run_guardrails(
        case_id: str,
        payment_details: PaymentDetails,
        proposed_decision_state: DecisionState,
        proposed_amount_cents: int,
        reason_code: ReasonCode,
        rule_ids: Optional[List[str]] = None,
        request_time: Optional[datetime] = None,
        return_funds_confirmed: bool = False,
        evidence_refs: Optional[List[str]] = None,
        require_evidence: bool = False,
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
            request_time: Request timestamp (defaults to now if None)
            return_funds_confirmed: Whether return funds are confirmed
            evidence_refs: Attached evidence references
            require_evidence: When True, APPROVE requires non-empty evidence_refs
                for evidence-gated reason codes (GAP-03)
            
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
        
        # STRICT PRECEDENCE ORDER:
        # 1. Duplicate open case -> CANCELLED
        duplicate_check = DeterministicGuardrailService._check_duplicate_case(
            case_id, payment_details.payment_id, reason_code
        )
        if duplicate_check:
            violations.append(duplicate_check)
            final_decision_state = DecisionState.CANCELLED
            return DeterministicGuardrailService._build_result(
                False, final_decision_state, violations, calculated_deadline,
                usd_equivalent, required_approval_tier, human_approval_required,
                permitted_amount_cents
            )
        
        # 2. Sanctions / legal freeze (REF-JUR-03) or unapproved destination (REF-JUR-02)
        sanctions_violations = DeterministicGuardrailService._check_sanctions_corridor(
            customer, payment_details.destination_country
        )
        violations.extend(sanctions_violations)
        if sanctions_violations:
            purpose_result = DeterministicGuardrailService._check_purpose_overrides(
                payment_details.purpose_code.value, reason_code
            )
            violations.extend(purpose_result["violations"])
            final_decision_state = DecisionState.REFER_COMPLIANCE
            required_approval_tier = "COMPLIANCE_CLEARANCE"
            human_approval_required = True
            # HIGHER PRECEDENCE: don't let lower gates override
            return DeterministicGuardrailService._build_result(
                False, final_decision_state, violations, calculated_deadline,
                usd_equivalent, required_approval_tier, human_approval_required,
                permitted_amount_cents
            )
        
        # 2.5 Policy matrix gate (GAP-01): fail closed on unsupported type/channel pairs
        matrix_violation = DeterministicGuardrailService._check_matrix_support(
            payment_details.type_code.value, payment_details.channel.value
        )
        if matrix_violation:
            violations.append(matrix_violation)
            final_decision_state = DecisionState.REJECT
            return DeterministicGuardrailService._build_result(
                False, final_decision_state, violations, calculated_deadline,
                usd_equivalent, required_approval_tier, human_approval_required,
                permitted_amount_cents
            )

        # 3. Purpose overrides (REF-PUR-01, REF-PUR-03, REF-PUR-04, REF-PUR-05, REF-PUR-06)
        purpose_result = DeterministicGuardrailService._check_purpose_overrides(
            payment_details.purpose_code.value, reason_code
        )
        violations.extend(purpose_result["violations"])
        if purpose_result["target_state"]:
            final_decision_state = purpose_result["target_state"]
            if purpose_result["target_state"] == DecisionState.REFER_SCHEME:
                human_approval_required = True
            # HIGHER PRECEDENCE: don't let lower gates override
            return DeterministicGuardrailService._build_result(
                False, final_decision_state, violations, calculated_deadline,
                usd_equivalent, required_approval_tier, human_approval_required,
                permitted_amount_cents
            )
        
        # 4. Processing window / deadline (REF-TIME-01)
        deadline_result = DeterministicGuardrailService._calculate_deadline(
            payment_details.type_code.value,
            payment_details.channel.value,
            payment_details.execution_time,
            reason_code,
            request_time
        )
        calculated_deadline = deadline_result["deadline"]
        deadline_blocked = not deadline_result["within_window"]
        if deadline_blocked:
            violations.append(GuardrailViolation(
                rule_id="REF-TIME-01",
                description=f"Request outside processing window. Deadline was {calculated_deadline}",
                severity="BLOCKING",
                override_allowed=False,
                target_state=deadline_result["target_state"]
            ))
            final_decision_state = deadline_result["target_state"]

        # 5. Financial principal cap (REF-FIN-01) and USD ceiling (REF-FIN-03)
        financial_result = DeterministicGuardrailService._check_financial_limits(
            payment_details, proposed_amount_cents, reason_code
        )
        usd_equivalent = financial_result["usd_equivalent"]
        violations.extend(financial_result["violations"])

        if financial_result["exceeds_principal"]:
            if not deadline_blocked:
                final_decision_state = DecisionState.REJECT
            return DeterministicGuardrailService._build_result(
                False, final_decision_state, violations, calculated_deadline,
                usd_equivalent, required_approval_tier, human_approval_required,
                financial_result["permitted_amount_cents"]
            )

        if financial_result["exceeds_ceiling"]:
            if not deadline_blocked:
                final_decision_state = DecisionState.REJECT
            return DeterministicGuardrailService._build_result(
                False, final_decision_state, violations, calculated_deadline,
                usd_equivalent, required_approval_tier, human_approval_required,
                financial_result["permitted_amount_cents"]
            )

        permitted_amount_cents = financial_result["permitted_amount_cents"]
        
        # 6. External settlement / recall gate (REF-SET-01)
        if payment_details.settlement_status.value == "SETTLED":
            settlement_result = DeterministicGuardrailService._check_external_settlement(
                payment_details, reason_code, return_funds_confirmed
            )
            if settlement_result["violation"]:
                violations.append(settlement_result["violation"])
                if settlement_result["target_state"]:
                    # Don't downgrade from REJECT to PENDING_COUNTERPARTY
                    if final_decision_state != DecisionState.REJECT:
                        final_decision_state = settlement_result["target_state"]

        # 6.5 Evidence gate (GAP-03): require supporting evidence before APPROVE
        if (
            require_evidence
            and final_decision_state == DecisionState.APPROVE
            and reason_code.value in settings.EVIDENCE_REQUIRED_REASONS
            and not (evidence_refs and len(evidence_refs) > 0)
        ):
            violations.append(GuardrailViolation(
                rule_id="REF-EVID-01",
                description=f"Supporting evidence is required before approving {reason_code.value}",
                severity="BLOCKING",
                override_allowed=True,
                target_state=DecisionState.PENDING_EVIDENCE
            ))
            final_decision_state = DecisionState.PENDING_EVIDENCE
        
        # 7. Partial refund requires approval
        if financial_result["partial_refund"]:
            human_approval_required = True
        
        # 8. Approval tier assignment
        if final_decision_state == DecisionState.APPROVE and usd_equivalent:
            approval_result = DeterministicGuardrailService._assign_approval_tier(usd_equivalent)
            required_approval_tier = approval_result["tier"]
            if approval_result["human_approval_required"]:
                human_approval_required = True
            if (
                financial_result["partial_refund"]
                and required_approval_tier == "STANDARD"
            ):
                required_approval_tier = "MAKER_CHECKER"
        elif final_decision_state == DecisionState.REFER_COMPLIANCE:
            required_approval_tier = "COMPLIANCE_CLEARANCE"
            human_approval_required = True
        elif human_approval_required and final_decision_state == DecisionState.APPROVE:
            required_approval_tier = "MAKER_CHECKER"
        
        # Determine if guardrails passed
        blocking_violations = [v for v in violations if v.severity == "BLOCKING"]
        passed = len(blocking_violations) == 0
        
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
    def _build_result(
        passed: bool,
        final_decision_state: DecisionState,
        violations: List[GuardrailViolation],
        calculated_deadline: Optional[datetime],
        usd_equivalent: Optional[Decimal],
        required_approval_tier: Optional[str],
        human_approval_required: bool,
        permitted_amount_cents: Optional[int]
    ) -> GuardrailResult:
        """Build GuardrailResult object."""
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
        """Check for duplicate open cases (Policy Section 8)."""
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
                    override_allowed=False,
                    target_state=DecisionState.CANCELLED
                )
            return None
        finally:
            conn.close()
    
    @staticmethod
    def _check_sanctions_corridor(
        customer: Optional[Any],
        destination_country: str
    ) -> List[GuardrailViolation]:
        """Check sanctions and corridor restrictions with correct Rule IDs."""
        violations = []
        
        # REF-JUR-02: destination country outside approved list
        normalized_dest = destination_country.strip().upper()
        if normalized_dest not in settings.ALLOWED_DESTINATIONS:
            violations.append(GuardrailViolation(
                rule_id="REF-JUR-02",
                description=f"Destination country '{destination_country}' not in approved list",
                severity="BLOCKING",
                override_allowed=True,  # Compliance can override
                target_state=DecisionState.REFER_COMPLIANCE
            ))
        
        # REF-JUR-03: customer sanctions flag / legal freeze
        # FAIL-SAFE: If customer profile missing, treat as potential sanctions risk
        if customer:
            if customer.sanctions_flag:
                violations.append(GuardrailViolation(
                    rule_id="REF-JUR-03",
                    description="Customer has sanctions flag",
                    severity="BLOCKING",
                    override_allowed=True,  # Compliance can override
                    target_state=DecisionState.REFER_COMPLIANCE
                ))
            # GAP-07: Account status, KYC status, and fraud-risk screening
            if customer.account_status.value in {"FROZEN", "CLOSED"}:
                violations.append(GuardrailViolation(
                    rule_id="REF-ACC-01",
                    description=f"Customer account status is {customer.account_status.value}",
                    severity="BLOCKING",
                    override_allowed=True,
                    target_state=DecisionState.REFER_COMPLIANCE
                ))
            if customer.kyc_status.value in {"REJECTED", "SUSPENDED"}:
                violations.append(GuardrailViolation(
                    rule_id="REF-KYC-01",
                    description=f"Customer KYC status is {customer.kyc_status.value}",
                    severity="BLOCKING",
                    override_allowed=True,
                    target_state=DecisionState.REFER_COMPLIANCE
                ))
            if customer.fraud_risk_score >= settings.FRAUD_RISK_THRESHOLD:
                violations.append(GuardrailViolation(
                    rule_id="REF-RISK-01",
                    description=(
                        f"Customer fraud risk score ({customer.fraud_risk_score:.2f}) "
                        f"meets escalation threshold ({settings.FRAUD_RISK_THRESHOLD:.2f})"
                    ),
                    severity="BLOCKING",
                    override_allowed=True,
                    target_state=DecisionState.REFER_COMPLIANCE
                ))
        else:
            # Customer profile not found - conservative fail-safe approach
            violations.append(GuardrailViolation(
                rule_id="REF-JUR-03",
                description="Customer profile unavailable - sanctions status unknown",
                severity="BLOCKING",
                override_allowed=True,  # Compliance can override after verification
                target_state=DecisionState.REFER_COMPLIANCE
            ))
        
        return violations

    @staticmethod
    def _check_matrix_support(
        type_code: str,
        channel: str,
    ) -> Optional[GuardrailViolation]:
        """Fail closed when payment type/channel is absent from the Policy v0.4 matrix (GAP-01)."""
        has_window = channel in settings.PROCESSING_WINDOWS.get(type_code, {})
        has_ceiling = channel in settings.FINANCIAL_CEILINGS.get(type_code, {})
        if not (has_window and has_ceiling):
            return GuardrailViolation(
                rule_id="REF-MAT-01",
                description=(
                    f"Unsupported payment type/channel combination: {type_code}/{channel}"
                ),
                severity="BLOCKING",
                override_allowed=False,
                target_state=DecisionState.REJECT,
            )
        return None
    
    @staticmethod
    def _check_purpose_overrides(
        purpose_code: str,
        reason_code: ReasonCode
    ) -> Dict[str, Any]:
        """Check purpose-based restrictions with correct Rule IDs and routing."""
        violations: List[GuardrailViolation] = []
        target_state: Optional[DecisionState] = None
        
        # REF-PUR-01: GOODS / SERVICES (GAP-04: restrict discretionary refunds)
        if purpose_code in {"GOODS", "SERVICES"}:
            if reason_code.value not in settings.GOODS_SERVICES_ELIGIBLE_REASONS:
                violations.append(GuardrailViolation(
                    rule_id="REF-PUR-01",
                    description=(
                        f"Discretionary refund ({reason_code.value}) not permitted "
                        f"for {purpose_code} purpose"
                    ),
                    severity="BLOCKING",
                    override_allowed=False,
                    target_state=DecisionState.REJECT
                ))
                target_state = DecisionState.REJECT

        # REF-PUR-03: EDUCATION
        elif purpose_code == "EDUCATION":
            if reason_code in {
                ReasonCode.BANK_ERROR, ReasonCode.DUPLICATE_DEBIT,
                ReasonCode.UNAUTHORIZED, ReasonCode.BENEFICIARY_RETURN,
            }:
                violations.append(GuardrailViolation(
                    rule_id="REF-PUR-03",
                    description="EDUCATION refund requires specialist review",
                    severity="BLOCKING",
                    override_allowed=True,  # Scheme specialist can review
                    target_state=DecisionState.REFER_SCHEME
                ))
                target_state = DecisionState.REFER_SCHEME
            else:
                violations.append(GuardrailViolation(
                    rule_id="REF-PUR-03",
                    description="Refund not permitted for this EDUCATION reason",
                    severity="BLOCKING",
                    override_allowed=False,
                    target_state=DecisionState.REJECT
                ))
                target_state = DecisionState.REJECT

        # REF-PUR-04: MEDICAL
        elif purpose_code == "MEDICAL":
            if reason_code in {
                ReasonCode.BANK_ERROR, ReasonCode.DUPLICATE_DEBIT,
                ReasonCode.UNAUTHORIZED, ReasonCode.BENEFICIARY_RETURN,
            }:
                violations.append(GuardrailViolation(
                    rule_id="REF-PUR-04",
                    description="MEDICAL refund requires specialist review",
                    severity="BLOCKING",
                    override_allowed=True,  # Scheme specialist can review
                    target_state=DecisionState.REFER_SCHEME
                ))
                target_state = DecisionState.REFER_SCHEME
            else:
                violations.append(GuardrailViolation(
                    rule_id="REF-PUR-04",
                    description="Refund not permitted for this MEDICAL reason",
                    severity="BLOCKING",
                    override_allowed=False,
                    target_state=DecisionState.REJECT
                ))
                target_state = DecisionState.REJECT
        
        # REF-PUR-05: FAMILY or TAX
        elif purpose_code in {"FAMILY", "TAX"}:
            if reason_code not in {
                ReasonCode.BANK_ERROR, ReasonCode.PROCESSING_ERROR,
                ReasonCode.STATUTORY_REMEDY, ReasonCode.BENEFICIARY_RETURN,
            }:
                violations.append(GuardrailViolation(
                    rule_id="REF-PUR-05",
                    description=f"Discretionary refund not permitted for {purpose_code} purpose",
                    severity="BLOCKING",
                    override_allowed=False,
                    target_state=DecisionState.REJECT
                ))
                target_state = DecisionState.REJECT
        
        # REF-PUR-06: OTHER / missing / inconsistent purpose
        elif purpose_code == "OTHER":
            violations.append(GuardrailViolation(
                rule_id="REF-PUR-06",
                description="OTHER purpose requires evidence or compliance review",
                severity="BLOCKING",
                override_allowed=True,
                target_state=DecisionState.REFER_COMPLIANCE
            ))
            target_state = DecisionState.REFER_COMPLIANCE
        elif purpose_code == "MISSING":
            violations.append(GuardrailViolation(
                rule_id="REF-PUR-06",
                description="Missing payment purpose requires evidence",
                severity="BLOCKING",
                override_allowed=True,
                target_state=DecisionState.PENDING_EVIDENCE
            ))
            target_state = DecisionState.PENDING_EVIDENCE
        
        return {
            "violations": violations,
            "target_state": target_state
        }
    
    @staticmethod
    def _calculate_deadline(
        type_code: str,
        channel: str,
        execution_time: datetime,
        reason_code: ReasonCode,
        request_time: Optional[datetime] = None
    ) -> Dict[str, Any]:
        """Calculate processing deadline with correct timezone handling."""
        # Normalize timezone-naive datetimes
        bank_tz = ZoneInfo(settings.BANK_TIMEZONE)
        
        # Ensure execution_time has timezone
        if execution_time.tzinfo is None:
            execution_time = execution_time.replace(tzinfo=timezone.utc)
        execution_local = execution_time.astimezone(bank_tz)
        
        # Use provided request_time or current time
        if request_time is None:
            request_local = datetime.now(bank_tz)
        else:
            if request_time.tzinfo is None:
                request_time = request_time.replace(tzinfo=timezone.utc)
            request_local = request_time.astimezone(bank_tz)
        
        # Get window rule (GAP-01: fail closed if missing from policy matrix)
        window_rule = settings.PROCESSING_WINDOWS.get(type_code, {}).get(channel)
        if not window_rule:
            return {
                "deadline": None,
                "within_window": False,
                "target_state": DecisionState.REJECT
            }
        
        value = window_rule["value"]
        unit = window_rule["unit"]
        
        # GAP-05: Bank error, duplicate debit, processing error, unauthorized,
        # and statutory remedy override ordinary customer processing windows.
        if reason_code.value in settings.DEADLINE_OVERRIDE_REASONS:
            deadline = None
            within_window = True
            target_state = None
        else:
            # Calculate based on window rule
            if unit == "hours":
                deadline = execution_local + timedelta(hours=value)
                # For hours, compare exact timestamp
                within_window = request_local <= deadline
                target_state = DecisionState.PENDING_COUNTERPARTY if not within_window else None
            elif unit == "calendar_days":
                deadline = execution_local + timedelta(days=value)
                # Inclusive through 23:59:59.999999
                deadline_end = deadline.replace(hour=23, minute=59, second=59, microsecond=999999)
                within_window = request_local <= deadline_end
                target_state = DecisionState.REJECT if not within_window else None
            elif unit == "business_days":
                deadline = DeterministicGuardrailService._add_business_days(execution_local, value)
                # Inclusive through 23:59:59.999999
                deadline_end = deadline.replace(hour=23, minute=59, second=59, microsecond=999999)
                within_window = request_local <= deadline_end
                target_state = DecisionState.REJECT if not within_window else None
            else:
                deadline = execution_local + timedelta(days=value)  # fallback
                within_window = True
                target_state = None
        
        # Special handling for P01 2-hour window past deadline (TC-02)
        if type_code == "P01" and channel in {"MOB", "WEB"} and unit == "hours":
            if not within_window:
                target_state = DecisionState.PENDING_COUNTERPARTY
        
        return {
            "deadline": deadline,
            "within_window": within_window,
            "target_state": target_state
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
        violations: List[GuardrailViolation] = []
        exceeds_principal = False
        exceeds_ceiling = False
        partial_refund = False
        permitted_amount_cents = requested_amount_cents
        
        # Calculate USD equivalent
        if payment_details.currency.upper() == "USD":
            amount_decimal = Decimal(requested_amount_cents) / 100
            usd_equivalent = amount_decimal
        else:
            amount_decimal = Decimal(requested_amount_cents) / 100
            usd_equivalent = Decimal(payment_details.fx_reference_rate) * amount_decimal
        
        # REF-FIN-01: Check remaining principal
        remaining_cents = payment_details.remaining_amount_cents
        if requested_amount_cents > remaining_cents:
            exceeds_principal = True
            violations.append(GuardrailViolation(
                rule_id="REF-FIN-01",
                description=f"Requested amount ({requested_amount_cents/100:.2f}) exceeds remaining principal ({remaining_cents/100:.2f})",
                severity="BLOCKING",
                override_allowed=False,
                target_state=DecisionState.REJECT
            ))
            permitted_amount_cents = remaining_cents
        
        # Partial refund lock
        if requested_amount_cents < payment_details.amount_cents:
            if payment_details.type_code.value not in {"P04", "P07"}:
                partial_refund = True
                violations.append(GuardrailViolation(
                    rule_id="REF-FIN-02",
                    description="Partial refund requires operations approval",
                    severity="WARNING",
                    override_allowed=True,
                    target_state=None
                ))
        
        # REF-FIN-03: Check cumulative USD-equivalent ceiling (GAP-01 + GAP-02)
        type_code = payment_details.type_code.value
        channel = payment_details.channel.value
        ceiling = settings.FINANCIAL_CEILINGS.get(type_code, {}).get(channel)

        if ceiling is None:
            exceeds_ceiling = True
            violations.append(GuardrailViolation(
                rule_id="REF-FIN-03",
                description=(
                    f"No ceiling configured for {type_code}/{channel}; failing closed"
                ),
                severity="BLOCKING",
                override_allowed=False,
                target_state=DecisionState.REJECT
            ))
        else:
            ceiling_decimal = Decimal(ceiling)
            cumulative_amount_decimal = (
                Decimal(payment_details.cumulative_refunded_cents + requested_amount_cents) / 100
            )
            if payment_details.currency.upper() == "USD":
                cumulative_usd_equivalent = cumulative_amount_decimal
            else:
                cumulative_usd_equivalent = (
                    Decimal(payment_details.fx_reference_rate) * cumulative_amount_decimal
                )
            if cumulative_usd_equivalent > ceiling_decimal:
                exceeds_ceiling = True
                violations.append(GuardrailViolation(
                    rule_id="REF-FIN-03",
                    description=(
                        f"Cumulative USD equivalent ({cumulative_usd_equivalent:.2f}) "
                        f"exceeds ceiling ({ceiling:.2f}) for {type_code}/{channel}"
                    ),
                    severity="BLOCKING",
                    override_allowed=False,
                    target_state=DecisionState.REJECT
                ))
        
        return {
            "usd_equivalent": usd_equivalent,
            "violations": violations,
            "exceeds_principal": exceeds_principal,
            "exceeds_ceiling": exceeds_ceiling,
            "partial_refund": partial_refund,
            "permitted_amount_cents": permitted_amount_cents
        }
    
    @staticmethod
    def _check_external_settlement(
        payment_details: PaymentDetails,
        reason_code: ReasonCode,
        return_funds_confirmed: bool = False
    ) -> Dict[str, Any]:
        """Check external settlement gate with return funds confirmation."""
        violation: Optional[GuardrailViolation] = None
        target_state: Optional[DecisionState] = None
        
        # For settled payments where return funds are not confirmed
        if not return_funds_confirmed:
            # P07 supplier returns (TC-06) and settled recalls
            if reason_code in {
                ReasonCode.BENEFICIARY_RETURN,
                ReasonCode.MERCHANT_CANCEL
            }:
                # These require counterparty confirmation
                violation = GuardrailViolation(
                    rule_id="REF-SET-01",
                    description="Funds settled externally - requires counterparty confirmation",
                    severity="BLOCKING",
                    override_allowed=True,
                    target_state=DecisionState.PENDING_COUNTERPARTY
                )
                target_state = DecisionState.PENDING_COUNTERPARTY
            else:
                # Other settled payments also need confirmation
                violation = GuardrailViolation(
                    rule_id="REF-SET-01",
                    description="Funds settled externally - requires counterparty confirmation",
                    severity="BLOCKING",
                    override_allowed=True,
                    target_state=DecisionState.PENDING_COUNTERPARTY
                )
                target_state = DecisionState.PENDING_COUNTERPARTY
        
        # P04 merchant cancellation within window and ceiling remains APPROVE
        # (subject to merchant confirmation, handled elsewhere)
        
        return {
            "violation": violation,
            "target_state": target_state
        }
    
    @staticmethod
    def _assign_approval_tier(usd_equivalent: Decimal) -> Dict[str, Any]:
        """Assign approval tier based on USD equivalent."""
        if usd_equivalent > Decimal(settings.MAKER_CHECKER_TIER_MAX):
            return {
                "tier": "OPS_MANAGER",
                "human_approval_required": True
            }
        elif usd_equivalent > Decimal(settings.STANDARD_TIER_MAX):
            return {
                "tier": "MAKER_CHECKER",
                "human_approval_required": True
            }
        else:
            return {
                "tier": "STANDARD",
                "human_approval_required": False
            }
