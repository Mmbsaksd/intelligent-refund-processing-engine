"""
Test cases TC-01 through TC-08 for Policy v0.4 guardrail engine.
"""
import pytest
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from schemas.payment import PaymentDetails, Channel, PaymentType, PurposeCode, SettlementStatus
from schemas.refund import ReasonCode, DecisionState
from services.guardrail_service import DeterministicGuardrailService

# Test helper: create payment details
def create_payment(
    payment_id="PAY-001",
    customer_id="CUST-001",
    channel=Channel.WEB,
    type_code=PaymentType.P01,
    purpose_code=PurposeCode.GOODS,
    amount_cents=10000,  # $100.00
    currency="USD",
    fx_reference_rate="1.0",
    origin_country="United States",
    destination_country="United States",
    beneficiary_id="BEN-001",
    beneficiary_name="Test Beneficiary",
    execution_time=None,
    settlement_status=SettlementStatus.SETTLED,
    payment_status="COMPLETED",
    original_fees_cents=0,
    cumulative_refunded_cents=0,
    policy_version="v0.4"
):
    if execution_time is None:
        execution_time = datetime.now(timezone.utc) - timedelta(hours=1)
    
    return PaymentDetails(
        payment_id=payment_id,
        customer_id=customer_id,
        channel=channel,
        type_code=type_code,
        purpose_code=purpose_code,
        amount_cents=amount_cents,
        currency=currency,
        fx_reference_rate=fx_reference_rate,
        origin_country=origin_country,
        destination_country=destination_country,
        beneficiary_id=beneficiary_id,
        beneficiary_name=beneficiary_name,
        execution_time=execution_time,
        settlement_status=settlement_status,
        payment_status=payment_status,
        original_fees_cents=original_fees_cents,
        cumulative_refunded_cents=cumulative_refunded_cents,
        policy_version=policy_version
    )

class TestGuardrailGoldenCases:
    """Test the 8 golden cases from Policy v0.4 companion doc."""
    
    def test_tc01_merchant_cancel_approve(self):
        """TC-01: Merchant cancel within P04 15-day window, under $10K ceiling -> APPROVE."""
        payment = create_payment(
            type_code=PaymentType.P04,
            channel=Channel.WEB,
            purpose_code=PurposeCode.GOODS,
            amount_cents=500000,  # $5,000
            execution_time=datetime.now(timezone.utc) - timedelta(days=10),
            settlement_status=SettlementStatus.SETTLED
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-TC01",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=500000,
            reason_code=ReasonCode.MERCHANT_CANCEL,
            request_time=datetime.now(timezone.utc),
            return_funds_confirmed=True
        )
        
        assert result.passed is True
        assert result.final_decision_state == DecisionState.APPROVE
        assert result.required_approval_tier == "STANDARD"  # $5,000 < $50K
        assert result.human_approval_required is False
    
    def test_tc02_p01_5h_late_pending_counterparty(self):
        """TC-02: P01 MOB 5 hours late (2-hour window) -> PENDING_COUNTERPARTY."""
        execution_time = datetime.now(timezone.utc) - timedelta(hours=5)
        request_time = datetime.now(timezone.utc)
        
        payment = create_payment(
            type_code=PaymentType.P01,
            channel=Channel.MOBILE,
            purpose_code=PurposeCode.GOODS,
            amount_cents=100000,  # $1,000
            execution_time=execution_time,
            settlement_status=SettlementStatus.SETTLED
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-TC02",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=100000,
            reason_code=ReasonCode.MERCHANT_CANCEL,
            request_time=request_time,
            return_funds_confirmed=False
        )
        
        assert result.passed is False
        assert result.final_decision_state == DecisionState.PENDING_COUNTERPARTY
        assert any(v.rule_id == "REF-TIME-01" for v in result.violations)
    
    def test_tc03_education_discretionary_reject(self):
        """TC-03: EDUCATION purpose, discretionary refund -> REJECT."""
        payment = create_payment(
            type_code=PaymentType.P02,
            channel=Channel.WEB,
            purpose_code=PurposeCode.EDUCATION,
            amount_cents=200000,  # $2,000
            execution_time=datetime.now(timezone.utc) - timedelta(days=1),
            settlement_status=SettlementStatus.SETTLED
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-TC03",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=200000,
            reason_code=ReasonCode.DISCRETIONARY,
            request_time=datetime.now(timezone.utc),
            return_funds_confirmed=True
        )
        
        assert result.passed is False
        assert result.final_decision_state == DecisionState.REJECT
        assert any(v.rule_id == "REF-PUR-03" for v in result.violations)
    
    def test_tc04_medical_duplicate_debit_refer_scheme(self):
        """TC-04: MEDICAL purpose, duplicate debit -> REFER_SCHEME."""
        payment = create_payment(
            type_code=PaymentType.P03,
            channel=Channel.WEB,
            purpose_code=PurposeCode.MEDICAL,
            amount_cents=150000,  # $1,500
            execution_time=datetime.now(timezone.utc) - timedelta(days=2),
            settlement_status=SettlementStatus.SETTLED
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-TC04",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=150000,
            reason_code=ReasonCode.DUPLICATE_DEBIT,
            request_time=datetime.now(timezone.utc),
            return_funds_confirmed=True
        )
        
        assert result.passed is False
        assert result.final_decision_state == DecisionState.REFER_SCHEME
        assert any(v.rule_id == "REF-PUR-04" for v in result.violations)
        assert result.human_approval_required is True
    
    def test_tc05_eur_60000_fx_ceiling_reject(self):
        """TC-05: EUR 60,000 (~$72,000) exceeds P03 $50K ceiling -> REJECT."""
        payment = create_payment(
            type_code=PaymentType.P03,
            channel=Channel.WEB,
            purpose_code=PurposeCode.GOODS,
            amount_cents=6000000,  # €60,000
            currency="EUR",
            fx_reference_rate="1.2",  # 1 EUR = 1.2 USD
            execution_time=datetime.now(timezone.utc) - timedelta(days=1),
            settlement_status=SettlementStatus.SETTLED
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-TC05",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=6000000,
            reason_code=ReasonCode.MERCHANT_CANCEL,
            request_time=datetime.now(timezone.utc),
            return_funds_confirmed=True
        )
        
        assert result.passed is False
        assert result.final_decision_state == DecisionState.REJECT
        # USD equivalent: 60,000 * 1.2 = $72,000 > $50K ceiling for P03 WEB
        assert any(v.rule_id == "REF-FIN-03" for v in result.violations)
    
    def test_tc06_p07_supplier_pending_counterparty(self):
        """TC-06: P07 supplier, settled, return not confirmed -> PENDING_COUNTERPARTY."""
        payment = create_payment(
            type_code=PaymentType.P07,
            channel=Channel.WEB,
            purpose_code=PurposeCode.SUPPLIER,
            amount_cents=3000000,  # $30,000
            execution_time=datetime.now(timezone.utc) - timedelta(days=2),
            settlement_status=SettlementStatus.SETTLED
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-TC06",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=3000000,
            reason_code=ReasonCode.BENEFICIARY_RETURN,
            request_time=datetime.now(timezone.utc),
            return_funds_confirmed=False  # Key: return not confirmed
        )
        
        assert result.passed is False
        assert result.final_decision_state == DecisionState.PENDING_COUNTERPARTY
        assert any(v.rule_id == "REF-SET-01" for v in result.violations)
    
    def test_tc07_p04_day17_late_reject(self):
        """TC-07: P04 day 17 (15-day window expired) -> REJECT."""
        execution_time = datetime.now(timezone.utc) - timedelta(days=17)
        request_time = datetime.now(timezone.utc)
        
        payment = create_payment(
            type_code=PaymentType.P04,
            channel=Channel.WEB,
            purpose_code=PurposeCode.GOODS,
            amount_cents=800000,  # $8,000
            execution_time=execution_time,
            settlement_status=SettlementStatus.SETTLED
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-TC07",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=800000,
            reason_code=ReasonCode.MERCHANT_CANCEL,
            request_time=request_time,
            return_funds_confirmed=True
        )
        
        assert result.passed is False
        assert result.final_decision_state == DecisionState.REJECT
        assert any(v.rule_id == "REF-TIME-01" for v in result.violations)
    
    def test_tc08_other_unsupported_destination_refer_compliance(self):
        """TC-08: OTHER purpose + unsupported destination -> REFER_COMPLIANCE."""
        payment = create_payment(
            type_code=PaymentType.P02,
            channel=Channel.WEB,
            purpose_code=PurposeCode.OTHER,
            amount_cents=250000,  # $2,500
            destination_country="North Korea",  # Not in approved list
            execution_time=datetime.now(timezone.utc) - timedelta(days=1),
            settlement_status=SettlementStatus.SETTLED
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-TC08",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=250000,
            reason_code=ReasonCode.DISCRETIONARY,
            request_time=datetime.now(timezone.utc),
            return_funds_confirmed=True
        )
        
        assert result.passed is False
        assert result.final_decision_state == DecisionState.REFER_COMPLIANCE
        # Should have both violations
        assert any(v.rule_id == "REF-JUR-02" for v in result.violations)  # Destination
        assert any(v.rule_id == "REF-PUR-06" for v in result.violations)  # OTHER purpose
        assert result.required_approval_tier == "COMPLIANCE_CLEARANCE"
        assert result.human_approval_required is True

class TestGuardrailBoundaryCases:
    """Test boundary conditions for guardrail engine."""
    
    def test_p01_mob_2h00m_pass(self):
        """P01 MOB at exactly 2h00m should pass."""
        execution_time = datetime.now(timezone.utc) - timedelta(hours=2)
        request_time = execution_time + timedelta(hours=2)
        
        payment = create_payment(
            type_code=PaymentType.P01,
            channel=Channel.MOBILE,
            execution_time=execution_time
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-BOUNDARY-1",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=100000,
            reason_code=ReasonCode.MERCHANT_CANCEL,
            request_time=request_time
        )
        
        # Should pass the time check
        time_violations = [v for v in result.violations if v.rule_id == "REF-TIME-01"]
        assert len(time_violations) == 0
    
    def test_p01_mob_2h00m01s_fail(self):
        """P01 MOB at 2h00m01s should fail -> PENDING_COUNTERPARTY."""
        execution_time = datetime.now(timezone.utc) - timedelta(hours=2, seconds=1)
        request_time = datetime.now(timezone.utc)
        
        payment = create_payment(
            type_code=PaymentType.P01,
            channel=Channel.MOBILE,
            execution_time=execution_time
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-BOUNDARY-2",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=100000,
            reason_code=ReasonCode.MERCHANT_CANCEL,
            request_time=request_time
        )
        
        assert result.passed is False
        assert result.final_decision_state == DecisionState.PENDING_COUNTERPARTY
        assert any(v.rule_id == "REF-TIME-01" for v in result.violations)
    
    def test_p04_day15_2359_pass(self):
        """P04 at Day 15 23:59 ET should pass."""
        bank_tz = ZoneInfo("America/New_York")
        # Create execution at 00:00 ET, request at 23:59 ET on day 15
        execution_time = datetime.now(bank_tz).replace(hour=0, minute=0, second=0, microsecond=0)
        request_time = execution_time + timedelta(days=15, hours=23, minutes=59)
        
        payment = create_payment(
            type_code=PaymentType.P04,
            channel=Channel.WEB,
            execution_time=execution_time.astimezone(timezone.utc)
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-BOUNDARY-3",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=100000,
            reason_code=ReasonCode.MERCHANT_CANCEL,
            request_time=request_time.astimezone(timezone.utc)
        )
        
        # Should pass the time check
        time_violations = [v for v in result.violations if v.rule_id == "REF-TIME-01"]
        assert len(time_violations) == 0
    
    def test_p04_day16_0000_fail(self):
        """P04 at Day 16 00:00 ET should fail -> REJECT."""
        bank_tz = ZoneInfo("America/New_York")
        execution_time = datetime.now(bank_tz).replace(hour=0, minute=0, second=0, microsecond=0)
        request_time = execution_time + timedelta(days=16)
        
        payment = create_payment(
            type_code=PaymentType.P04,
            channel=Channel.WEB,
            execution_time=execution_time.astimezone(timezone.utc)
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-BOUNDARY-4",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=100000,
            reason_code=ReasonCode.MERCHANT_CANCEL,
            request_time=request_time.astimezone(timezone.utc)
        )
        
        assert result.passed is False
        assert result.final_decision_state == DecisionState.REJECT
        assert any(v.rule_id == "REF-TIME-01" for v in result.violations)
    
    def test_fx_ceiling_50000_pass(self):
        """USD equivalent at exactly $50,000 ceiling should pass."""
        payment = create_payment(
            type_code=PaymentType.P03,
            channel=Channel.WEB,
            amount_cents=5000000,  # $50,000
            execution_time=datetime.now(timezone.utc) - timedelta(days=1)
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-BOUNDARY-5",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=5000000,
            reason_code=ReasonCode.MERCHANT_CANCEL,
            request_time=datetime.now(timezone.utc)
        )
        
        # Should pass ceiling check
        ceiling_violations = [v for v in result.violations if v.rule_id == "REF-FIN-03"]
        assert len(ceiling_violations) == 0
    
    def test_fx_ceiling_50000_01_fail(self):
        """USD equivalent at $50,000.01 should fail -> REJECT."""
        payment = create_payment(
            type_code=PaymentType.P03,
            channel=Channel.WEB,
            amount_cents=5000001,  # $50,000.01
            execution_time=datetime.now(timezone.utc) - timedelta(days=1)
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-BOUNDARY-6",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=5000001,
            reason_code=ReasonCode.MERCHANT_CANCEL,
            request_time=datetime.now(timezone.utc)
        )
        
        assert result.passed is False
        assert result.final_decision_state == DecisionState.REJECT
        assert any(v.rule_id == "REF-FIN-03" for v in result.violations)
    
    def test_requested_amount_exceeds_remaining_principal(self):
        """Requested amount > remaining principal should reject."""
        payment = create_payment(
            type_code=PaymentType.P02,
            channel=Channel.WEB,
            amount_cents=1000000,  # $10,000
            cumulative_refunded_cents=600000,  # Already refunded $6,000
            execution_time=datetime.now(timezone.utc) - timedelta(days=1)
        )
        
        # Remaining: $10,000 - $6,000 = $4,000
        # Requesting: $5,000 > $4,000 remaining
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-BOUNDARY-7",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=500000,  # $5,000
            reason_code=ReasonCode.MERCHANT_CANCEL,
            request_time=datetime.now(timezone.utc)
        )
        
        assert result.passed is False
        assert result.final_decision_state == DecisionState.REJECT
        assert any(v.rule_id == "REF-FIN-01" for v in result.violations)
        assert result.permitted_amount_cents == 400000  # Should cap at $4,000

class TestGuardrailPrecedence:
    """Test strict precedence order."""
    
    def test_precedence_sanctions_overrides_settlement(self):
        """Sanctions flag should take precedence over external settlement gate."""
        # This test verifies that a settled payment with sanctions flag
        # goes to REFER_COMPLIANCE, not PENDING_COUNTERPARTY
        pass  # Will be implemented with proper customer fixture
    
    def test_precedence_purpose_overrides_deadline(self):
        """Purpose override (MEDICAL reject) should take precedence over deadline check."""
        # MEDICAL + discretionary should be REJECT even if within deadline
        payment = create_payment(
            type_code=PaymentType.P04,
            channel=Channel.WEB,
            purpose_code=PurposeCode.MEDICAL,
            amount_cents=500000,
            execution_time=datetime.now(timezone.utc) - timedelta(days=5)  # Within 15-day window
        )
        
        result = DeterministicGuardrailService.run_guardrails(
            case_id="CASE-PRECEDENCE-1",
            payment_details=payment,
            proposed_decision_state=DecisionState.APPROVE,
            proposed_amount_cents=500000,
            reason_code=ReasonCode.DISCRETIONARY,
            request_time=datetime.now(timezone.utc)
        )
        
        assert result.final_decision_state == DecisionState.REJECT
        assert any(v.rule_id == "REF-PUR-04" for v in result.violations)
        # Should NOT have time violation since purpose override takes precedence