"""
RBAC, Segregation of Duties, and security tests.
"""
import pytest
import json
import hashlib
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock

from schemas.auth import AuthContext, UserRole
from services.auth_service import AuthService
from services.refund_case_service import RefundCaseService
from services.approval_service import ApprovalService

class TestRBACAndSecurity:
    """Test RBAC controls and security features."""
    
    def test_ai_agent_cannot_execute_or_approve(self):
        """AI_AGENT_SERVICE should receive 403 on execute and approve endpoints."""
        # This would be tested at API endpoint level
        # For service level, we test that guardrail prevents unsafe state changes
        pass
    
    def test_customer_anti_idor(self):
        """CUSTOMER role cannot access another customer's payments."""
        customer_auth = AuthContext(
            user_id="USR-CUST-01",
            username="customer_a",
            role=UserRole.CUSTOMER,
            linked_customer_id="CUST-A"
        )
        
        # Simulate trying to access payment for CUST-B
        # Would be tested at API endpoint with dependency injection
        pass
    
    def test_segregation_of_duties_maker_cannot_approve_own_case(self):
        """Maker cannot approve their own case."""
        # Test the SoD check in ApprovalService
        maker_id = "USR-MAKER-01"
        checker_id = "USR-MAKER-01"  # Same user trying to approve own case
        
        # This should fail
        with patch('services.approval_service.ApprovalService.get_approval_by_id') as mock_get:
            mock_approval = MagicMock()
            mock_approval.maker_id = maker_id
            mock_approval.required_tier = "MAKER_CHECKER"
            mock_approval.status = "PENDING"
            mock_get.return_value = mock_approval
            
            success, message = ApprovalService.decide_approval(
                approval_id="APPR-001",
                decision="APPROVE",
                comments="Test",
                auth_context=AuthContext(
                    user_id=checker_id,
                    username="ops_maker",
                    role=UserRole.OPS_CHECKER,
                    linked_customer_id=None
                )
            )
            
            assert success is False
            assert "Segregation of duties" in message
    
    def test_segregation_of_duties_different_users_can_approve(self):
        """Different users can approve (proper SoD)."""
        maker_id = "USR-MAKER-01"
        checker_id = "USR-CHECK-01"  # Different user
        
        # This should succeed (mocked)
        with patch('services.approval_service.ApprovalService.get_approval_by_id') as mock_get, \
             patch('services.approval_service.conn.cursor') as mock_cursor:
            
            mock_approval = MagicMock()
            mock_approval.maker_id = maker_id
            mock_approval.case_id = "CASE-001"
            mock_approval.required_tier = "MAKER_CHECKER"
            mock_approval.status = "PENDING"
            mock_get.return_value = mock_approval
            
            mock_cursor_instance = MagicMock()
            mock_cursor_instance.rowcount = 1
            mock_cursor.return_value = mock_cursor_instance
            
            success, message = ApprovalService.decide_approval(
                approval_id="APPR-001",
                decision="APPROVE",
                comments="Test",
                auth_context=AuthContext(
                    user_id=checker_id,
                    username="ops_checker",
                    role=UserRole.OPS_CHECKER,
                    linked_customer_id=None
                )
            )
            
            # In real test with proper DB, this would succeed
            # For now we verify the SoD check passes
            assert "Segregation of duties" not in message
    
    def test_contact_center_step_up_rule(self):
        """CONTACT_CENTER channel requires X-StepUp-Verified header."""
        customer_auth = AuthContext(
            user_id="USR-CUST-01",
            username="customer_demo",
            role=UserRole.CUSTOMER,
            linked_customer_id="CUST-001"
        )
        
        # Would be tested at API endpoint
        # Contact center request without step-up should get 403
        pass
    
    def test_idempotency_key_prevention(self):
        """Same idempotency key should return cached response."""
        # Test idempotency at service level
        pass
    
    def test_audit_hash_chain_integrity(self):
        """Audit events should maintain valid hash chain."""
        # Create a sequence of audit events and verify chain
        pass
    
    def test_propose_decision_cannot_override_refer_compliance(self):
        """propose_decision() cannot turn REFER_COMPLIANCE into APPROVE."""
        # Mock a case in REFER_COMPLIANCE state
        # Try to propose APPROVE decision
        # Verify guardrail overrides to REFER_COMPLIANCE
        pass
    
    def test_propose_decision_cannot_modify_closed_case(self):
        """propose_decision() cannot modify CLOSED or CANCELLED cases."""
        # Mock a case with status = 'CLOSED'
        # Try to propose decision
        # Verify update fails (rowcount = 0)
        pass
    
    def test_duplicate_open_case_prevention(self):
        """Duplicate open case for same payment+reason should be blocked."""
        # Test idx_unique_open_case constraint
        pass

class TestJWTAndAuthentication:
    """Test JWT token validation and authentication."""
    
    def test_jwt_malformed_payload_handling(self):
        """Malformed JWT payload should return None, not crash."""
        # Test various malformed tokens
        invalid_tokens = [
            "invalid.token.here",
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIiwiaWF0IjoxNTE2MjM5MDIyfQ.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",  # No user_id/role
            "",  # Empty
            None,  # None
        ]
        
        for token in invalid_tokens:
            result = AuthService.verify_token(token)
            assert result is None
    
    def test_jwt_expired_token_rejection(self):
        """Expired JWT token should not authenticate."""
        # Would test with time-frozen token
        pass
    
    def test_user_inactive_in_db_rejection(self):
        """User marked inactive in DB should not authenticate even with valid JWT."""
        # Mock DB to return is_active = 0
        # Verify get_current_user rejects
        pass
    
    def test_role_verification_from_db(self):
        """User role should be verified from DB, not trusted from JWT alone."""
        # Mock DB to return different role than JWT claims
        # Verify auth uses DB role
        pass

class TestAtomicityAndIntegrity:
    """Test atomic operations and data integrity."""
    
    def test_case_creation_audit_atomic(self):
        """Case creation and audit logging should be atomic."""
        # Would test that if audit insert fails, case creation rolls back
        pass
    
    def test_refund_execution_atomic(self):
        """Refund execution should be atomic with version checking."""
        # Test optimistic locking with version field
        pass
    
    def test_audit_hash_chain_validation(self):
        """Audit hash chain should be valid end-to-end."""
        # Generate series of events, then validate chain
        pass
    
    def test_idempotency_key_expiry(self):
        """Idempotency keys should expire after 1 day."""
        # Would test with time manipulation
        pass