"""
Manual test of guardrail logic to verify Policy v0.4 compliance.
"""
import sys
sys.path.append('.')

from datetime import datetime, timezone, timedelta
from decimal import Decimal

from schemas.payment import PaymentDetails, Channel, PaymentType, PurposeCode, SettlementStatus
from schemas.refund import ReasonCode, DecisionState
from services.guardrail_service import DeterministicGuardrailService

def test_tc01():
    """TC-01: Merchant cancel within P04 15-day window, under $10K ceiling -> APPROVE."""
    print("Testing TC-01: Merchant cancel APPROVE")
    payment = PaymentDetails(
        payment_id="PAY-TC01",
        customer_id="CUST-001",
        channel=Channel.WEB,
        type_code=PaymentType.P04,
        purpose_code=PurposeCode.GOODS,
        amount_cents=500000,  # $5,000
        currency="USD",
        fx_reference_rate="1.0",
        origin_country="United States",
        destination_country="United States",
        beneficiary_id="BEN-001",
        beneficiary_name="Test",
        execution_time=datetime.now(timezone.utc) - timedelta(days=10),
        settlement_status=SettlementStatus.SETTLED,
        payment_status="COMPLETED",
        original_fees_cents=0,
        cumulative_refunded_cents=0,
        policy_version="v0.4"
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
    
    print(f"  Result: {result.final_decision_state.value}")
    print(f"  Passed: {result.passed}")
    print(f"  Tier: {result.required_approval_tier}")
    print(f"  Human approval: {result.human_approval_required}")
    
    assert result.final_decision_state == DecisionState.APPROVE
    assert result.required_approval_tier == "STANDARD"
    assert not result.human_approval_required
    print("  ✓ TC-01 PASSED\n")

def test_tc03():
    """TC-03: EDUCATION purpose, discretionary refund -> REJECT."""
    print("Testing TC-03: EDUCATION discretionary REJECT")
    payment = PaymentDetails(
        payment_id="PAY-TC03",
        customer_id="CUST-001",
        channel=Channel.WEB,
        type_code=PaymentType.P02,
        purpose_code=PurposeCode.EDUCATION,
        amount_cents=200000,  # $2,000
        currency="USD",
        fx_reference_rate="1.0",
        origin_country="United States",
        destination_country="United States",
        beneficiary_id="BEN-001",
        beneficiary_name="Test",
        execution_time=datetime.now(timezone.utc) - timedelta(days=1),
        settlement_status=SettlementStatus.SETTLED,
        payment_status="COMPLETED",
        original_fees_cents=0,
        cumulative_refunded_cents=0,
        policy_version="v0.4"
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
    
    print(f"  Result: {result.final_decision_state.value}")
    print(f"  Passed: {result.passed}")
    print(f"  Violations: {[v.rule_id for v in result.violations]}")
    
    assert result.final_decision_state == DecisionState.REJECT
    assert any(v.rule_id == "REF-PUR-03" for v in result.violations)
    print("  ✓ TC-03 PASSED\n")

def test_tc05():
    """TC-05: EUR 60,000 (~$72,000) exceeds P03 $50K ceiling -> REJECT."""
    print("Testing TC-05: EUR 60K FX ceiling REJECT")
    payment = PaymentDetails(
        payment_id="PAY-TC05",
        customer_id="CUST-001",
        channel=Channel.WEB,
        type_code=PaymentType.P03,
        purpose_code=PurposeCode.GOODS,
        amount_cents=6000000,  # €60,000
        currency="EUR",
        fx_reference_rate="1.2",  # 1 EUR = 1.2 USD
        origin_country="United States",
        destination_country="United States",
        beneficiary_id="BEN-001",
        beneficiary_name="Test",
        execution_time=datetime.now(timezone.utc) - timedelta(days=1),
        settlement_status=SettlementStatus.SETTLED,
        payment_status="COMPLETED",
        original_fees_cents=0,
        cumulative_refunded_cents=0,
        policy_version="v0.4"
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
    
    print(f"  Result: {result.final_decision_state.value}")
    print(f"  Passed: {result.passed}")
    print(f"  USD Equivalent: {result.usd_equivalent}")
    print(f"  Violations: {[v.rule_id for v in result.violations]}")
    
    assert result.final_decision_state == DecisionState.REJECT
    assert result.usd_equivalent > Decimal(50000)  # $72,000 > $50K ceiling
    assert any(v.rule_id == "REF-FIN-03" for v in result.violations)
    print("  ✓ TC-05 PASSED\n")

def test_tc08():
    """TC-08: OTHER purpose + unsupported destination -> REFER_COMPLIANCE."""
    print("Testing TC-08: OTHER + unsupported destination REFER_COMPLIANCE")
    payment = PaymentDetails(
        payment_id="PAY-TC08",
        customer_id="CUST-001",
        channel=Channel.WEB,
        type_code=PaymentType.P02,
        purpose_code=PurposeCode.OTHER,
        amount_cents=250000,  # $2,500
        currency="USD",
        fx_reference_rate="1.0",
        origin_country="United States",
        destination_country="North Korea",  # Not in approved list
        beneficiary_id="BEN-001",
        beneficiary_name="Test",
        execution_time=datetime.now(timezone.utc) - timedelta(days=1),
        settlement_status=SettlementStatus.SETTLED,
        payment_status="COMPLETED",
        original_fees_cents=0,
        cumulative_refunded_cents=0,
        policy_version="v0.4"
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
    
    print(f"  Result: {result.final_decision_state.value}")
    print(f"  Passed: {result.passed}")
    print(f"  Tier: {result.required_approval_tier}")
    print(f"  Human approval: {result.human_approval_required}")
    print(f"  Violations: {[v.rule_id for v in result.violations]}")
    
    assert result.final_decision_state == DecisionState.REFER_COMPLIANCE
    assert result.required_approval_tier == "COMPLIANCE_CLEARANCE"
    assert result.human_approval_required is True
    assert any(v.rule_id == "REF-JUR-02" for v in result.violations)  # Destination
    assert any(v.rule_id == "REF-PUR-06" for v in result.violations)  # OTHER purpose
    print("  ✓ TC-08 PASSED\n")

def test_boundary_usd_equivalent():
    """Test USD equivalent calculation for USD currency."""
    print("Testing USD equivalent calculation for USD currency")
    
    # USD payment should use amount directly, not multiply by FX rate
    payment_usd = PaymentDetails(
        payment_id="PAY-USD",
        customer_id="CUST-001",
        channel=Channel.WEB,
        type_code=PaymentType.P02,
        purpose_code=PurposeCode.GOODS,
        amount_cents=100000,  # $1,000
        currency="USD",
        fx_reference_rate="0.0",  # Should be ignored for USD
        origin_country="United States",
        destination_country="United States",
        beneficiary_id="BEN-001",
        beneficiary_name="Test",
        execution_time=datetime.now(timezone.utc) - timedelta(days=1),
        settlement_status=SettlementStatus.SETTLED,
        payment_status="COMPLETED",
        original_fees_cents=0,
        cumulative_refunded_cents=0,
        policy_version="v0.4"
    )
    
    assert payment_usd.usd_equivalent == Decimal(1000)  # $1,000
    
    # EUR payment should multiply by FX rate
    payment_eur = PaymentDetails(
        payment_id="PAY-EUR",
        customer_id="CUST-001",
        channel=Channel.WEB,
        type_code=PaymentType.P02,
        purpose_code=PurposeCode.GOODS,
        amount_cents=100000,  # €1,000
        currency="EUR",
        fx_reference_rate="1.1",  # 1 EUR = 1.1 USD
        origin_country="United States",
        destination_country="United States",
        beneficiary_id="BEN-001",
        beneficiary_name="Test",
        execution_time=datetime.now(timezone.utc) - timedelta(days=1),
        settlement_status=SettlementStatus.SETTLED,
        payment_status="COMPLETED",
        original_fees_cents=0,
        cumulative_refunded_cents=0,
        policy_version="v0.4"
    )
    
    assert payment_eur.usd_equivalent == Decimal(1100)  # $1,100
    print("  ✓ USD equivalent calculation PASSED\n")

def main():
    print("=" * 60)
    print("Policy v0.4 Guardrail Logic Test")
    print("=" * 60)
    
    try:
        test_tc01()
        test_tc03()
        test_tc05()
        test_tc08()
        test_boundary_usd_equivalent()
        
        print("=" * 60)
        print("ALL TESTS PASSED ✓")
        print("Guardrail engine is Policy v0.4 compliant")
        print("=" * 60)
        
    except AssertionError as e:
        print(f"\n✗ TEST FAILED: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
    except Exception as e:
        print(f"\n✗ ERROR: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

if __name__ == "__main__":
    main()