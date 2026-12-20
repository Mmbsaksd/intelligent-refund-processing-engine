"""
Approval service for Maker-Checker, Manager, and Compliance approval workflows.
"""
import json
import secrets
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple, Any
from db.connection import get_db_connection
from schemas.approval import (
    ApprovalRequest, PendingApproval, ApprovalTier, 
    ApprovalStatus, ApprovalDecision
)
from schemas.auth import AuthContext, UserRole
from services.auth_service import AuthService

class ApprovalService:
    """Service for approval workflow operations."""
    
    @staticmethod
    def create_approval_request(
        case_id: str,
        required_tier: ApprovalTier,
        maker_id: str,
        guardrail_result: Optional[Dict[str, Any]] = None
    ) -> Optional[ApprovalRequest]:
        """
        Create approval request for a case.
        
        Args:
            case_id: Case ID
            required_tier: Required approval tier
            maker_id: Maker user ID
            guardrail_result: Optional guardrail result
            
        Returns:
            Approval request if created, None otherwise
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            
            # Generate approval ID
            approval_id = f"APPR-{secrets.token_hex(8).upper()}"
            
            # Create approval request
            approval = ApprovalRequest(
                approval_id=approval_id,
                case_id=case_id,
                required_tier=required_tier,
                maker_id=maker_id,
                status=ApprovalStatus.PENDING,
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
            )
            
            # Insert into database
            cursor.execute(
                """
                INSERT INTO approval_requests 
                (approval_id, case_id, required_tier, maker_id, status,
                 created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    approval.approval_id,
                    approval.case_id,
                    approval.required_tier.value,
                    approval.maker_id,
                    approval.status.value,
                    approval.created_at.isoformat(),
                    approval.updated_at.isoformat(),
                )
            )
            
            conn.commit()
            return approval
            
        finally:
            conn.close()
    
    @staticmethod
    def get_pending_approvals(
        auth_context: AuthContext,
        page: int = 1,
        page_size: int = 20
    ) -> Tuple[List[PendingApproval], int]:
        """
        Get pending approvals for the current user's role.
        
        Args:
            auth_context: Authentication context
            page: Page number (1-indexed)
            page_size: Page size
            
        Returns:
            Tuple of (pending approvals, total count)
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            
            # Build query based on user role
            if auth_context.role == UserRole.OPS_CHECKER:
                # Checker sees MAKER_CHECKER tier approvals
                tier_condition = "required_tier = 'MAKER_CHECKER'"
            elif auth_context.role == UserRole.OPS_MANAGER:
                # Manager sees OPS_MANAGER tier approvals
                tier_condition = "required_tier = 'OPS_MANAGER'"
            elif auth_context.role == UserRole.COMPLIANCE_OFFICER:
                # Compliance officer sees COMPLIANCE_CLEARANCE tier
                tier_condition = "required_tier = 'COMPLIANCE_CLEARANCE'"
            else:
                return [], 0
            
            # Count total
            cursor.execute(
                f"""
                SELECT COUNT(*) as count FROM approval_requests ar
                JOIN refund_cases rc ON ar.case_id = rc.case_id
                WHERE ar.status = 'PENDING' AND {tier_condition}
                """,
            )
            total = cursor.fetchone()["count"]
            
            # Get paginated results
            offset = (page - 1) * page_size
            cursor.execute(
                f"""
                SELECT 
                    ar.approval_id, ar.case_id, ar.required_tier, 
                    ar.maker_id, ar.created_at,
                    rc.requested_amount_cents, rc.channel, rc.reason_code,
                    rc.decision_state,
                    p.currency, p.beneficiary_name,
                    c.full_name as customer_name,
                    u.username as maker_username
                FROM approval_requests ar
                JOIN refund_cases rc ON ar.case_id = rc.case_id
                JOIN payments p ON rc.payment_id = p.payment_id
                JOIN customers c ON p.customer_id = c.customer_id
                JOIN users u ON ar.maker_id = u.user_id
                WHERE ar.status = 'PENDING' AND {tier_condition}
                ORDER BY ar.created_at DESC
                LIMIT ? OFFSET ?
                """,
                (page_size, offset)
            )
            
            rows = cursor.fetchall()
            
            pending_approvals = [
                PendingApproval(
                    approval_id=row["approval_id"],
                    case_id=row["case_id"],
                    required_tier=ApprovalTier(row["required_tier"]),
                    maker_id=row["maker_id"],
                    maker_username=row["maker_username"],
                    request_time=datetime.fromisoformat(row["created_at"]),
                    amount_cents=row["requested_amount_cents"],
                    currency=row["currency"],
                    customer_name=row["customer_name"],
                    reason_code=row["reason_code"],
                    decision_state=row["decision_state"],
                )
                for row in rows
            ]
            
            return pending_approvals, total
            
        finally:
            conn.close()
    
    @staticmethod
    def get_approval_by_id(approval_id: str) -> Optional[ApprovalRequest]:
        """
        Get approval request by ID.
        
        Args:
            approval_id: Approval ID
            
        Returns:
            Approval request if found, None otherwise
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM approval_requests WHERE approval_id = ?",
                (approval_id,)
            )
            row = cursor.fetchone()
            
            if not row:
                return None
            
            return ApprovalService._row_to_approval(row)
        finally:
            conn.close()
    
    @staticmethod
    def decide_approval(
        approval_id: str,
        decision: ApprovalDecision,
        comments: Optional[str],
        auth_context: AuthContext
    ) -> Tuple[bool, str]:
        """
        Make a decision on an approval request.
        
        Args:
            approval_id: Approval ID
            decision: Approval decision
            comments: Decision comments
            auth_context: Authentication context
            
        Returns:
            Tuple of (success, message)
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            
            # Get approval request
            approval = ApprovalService.get_approval_by_id(approval_id)
            if not approval:
                return False, "Approval not found"
            
            # Check segregation of duties
            if not AuthService.check_segregation_of_duties(
                approval.maker_id,
                auth_context.user_id,
                approval.required_tier.value
            ):
                return False, "Segregation of duties violation: cannot approve own case"
            
            # Determine new status based on tier and decision
            new_status = ApprovalService._determine_new_status(
                approval.required_tier,
                decision,
                approval.status
            )
            
            # Update approval request
            cursor.execute(
                """
                UPDATE approval_requests 
                SET status = ?, checker_id = ?, manager_id = ?, 
                    compliance_officer_id = ?, comments = ?, updated_at = ?
                WHERE approval_id = ? AND status = 'PENDING'
                """,
                (
                    new_status.value,
                    auth_context.user_id if approval.required_tier == ApprovalTier.MAKER_CHECKER else None,
                    auth_context.user_id if approval.required_tier == ApprovalTier.OPS_MANAGER else None,
                    auth_context.user_id if approval.required_tier == ApprovalTier.COMPLIANCE_CLEARANCE else None,
                    comments,
                    datetime.now(timezone.utc).isoformat(),
                    approval_id
                )
            )
            
            if cursor.rowcount == 0:
                return False, "Approval is not pending or already decided"
            
            conn.commit()
            
            # Log audit event
            ApprovalService._log_approval_decision(
                case_id=approval.case_id,
                actor=auth_context.user_id,
                decision=decision.value,
                comments=comments,
                approval_tier=approval.required_tier.value
            )
            
            return True, "Decision recorded successfully"
            
        finally:
            conn.close()
    
    @staticmethod
    def check_case_approval_status(case_id: str) -> Dict[str, Any]:
        """
        Check approval status for a case.
        
        Args:
            case_id: Case ID
            
        Returns:
            Approval status summary
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            
            # Get all approval requests for the case
            cursor.execute(
                """
                SELECT * FROM approval_requests 
                WHERE case_id = ? 
                ORDER BY created_at DESC
                """,
                (case_id,)
            )
            
            approvals = cursor.fetchall()
            
            # Determine overall status
            if not approvals:
                return {
                    "approved": True,
                    "approvals_required": [],
                    "pending_approvals": [],
                    "rejected": False,
                }
            
            # Check for any rejections
            rejected = any(
                row["status"] == ApprovalStatus.REJECTED.value
                for row in approvals
            )
            
            if rejected:
                return {
                    "approved": False,
                    "approvals_required": [],
                    "pending_approvals": [],
                    "rejected": True,
                    "rejection_reason": "Approval rejected",
                }
            
            # Check pending approvals
            pending = [
                row for row in approvals
                if row["status"] == ApprovalStatus.PENDING.value
            ]
            
            # Check if all required approvals are satisfied
            approved = len(pending) == 0
            
            return {
                "approved": approved,
                "approvals_required": [
                    ApprovalService._row_to_approval(row)
                    for row in approvals
                ],
                "pending_approvals": [
                    ApprovalService._row_to_approval(row)
                    for row in pending
                ],
                "rejected": False,
            }
            
        finally:
            conn.close()
    
    @staticmethod
    def _determine_new_status(
        required_tier: ApprovalTier,
        decision: ApprovalDecision,
        current_status: ApprovalStatus
    ) -> ApprovalStatus:
        """Determine new status based on tier and decision."""
        if decision == ApprovalDecision.REJECT:
            return ApprovalStatus.REJECTED
        
        if required_tier == ApprovalTier.MAKER_CHECKER:
            if current_status == ApprovalStatus.PENDING:
                return ApprovalStatus.CHECKER_APPROVED
            elif current_status == ApprovalStatus.CHECKER_APPROVED:
                return ApprovalStatus.APPROVED
        
        return ApprovalStatus.APPROVED
    
    @staticmethod
    def _row_to_approval(row: Dict[str, Any]) -> ApprovalRequest:
        """Convert database row to ApprovalRequest object."""
        return ApprovalRequest(
            approval_id=row["approval_id"],
            case_id=row["case_id"],
            required_tier=ApprovalTier(row["required_tier"]),
            maker_id=row["maker_id"],
            checker_id=row["checker_id"],
            manager_id=row["manager_id"],
            compliance_officer_id=row["compliance_officer_id"],
            status=ApprovalStatus(row["status"]),
            comments=row["comments"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )
    
    @staticmethod
    def _log_approval_decision(
        case_id: str,
        actor: str,
        decision: str,
        comments: Optional[str],
        approval_tier: str
    ):
        """Log approval decision audit event."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            
            # Get previous hash
            cursor.execute(
                """
                SELECT event_hash FROM audit_events 
                WHERE case_id = ? 
                ORDER BY timestamp DESC LIMIT 1
                """,
                (case_id,)
            )
            prev_row = cursor.fetchone()
            prev_hash = prev_row["event_hash"] if prev_row else None
            
            # Create event data
            event_data = {
                "case_id": case_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "actor": actor,
                "event_type": "APPROVAL_DECIDED",
                "payload": {
                    "decision": decision,
                    "comments": comments,
                    "approval_tier": approval_tier,
                },
                "prev_hash": prev_hash,
            }
            
            # Calculate event hash
            import hashlib
            event_json = json.dumps(event_data, sort_keys=True, default=str)
            event_hash = hashlib.sha256(event_json.encode()).hexdigest()
            
            # Insert audit event
            cursor.execute(
                """
                INSERT INTO audit_events 
                (case_id, timestamp, actor, event_type, payload_json, prev_hash, event_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case_id,
                    event_data["timestamp"],
                    actor,
                    "APPROVAL_DECIDED",
                    json.dumps(event_data["payload"]),
                    prev_hash,
                    event_hash,
                )
            )
            
            conn.commit()
            
        finally:
            conn.close()