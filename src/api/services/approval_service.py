"""
Approval service for Maker-Checker, Manager, and Compliance approval workflows.
"""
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
from services.audit_service import AuditService

class ApprovalService:
    """Service for approval workflow operations."""
    
    @staticmethod
    def create_approval_request(
        case_id: str,
        required_tier: ApprovalTier,
        maker_id: str,
        guardrail_result: Optional[Dict[str, Any]] = None,
        connection=None,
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
        conn = connection or get_db_connection()
        try:
            cursor = conn.cursor()

            existing = cursor.execute(
                """
                SELECT 1 FROM approval_requests
                WHERE case_id = ? AND required_tier = ?
                """,
                (case_id, required_tier.value),
            ).fetchone()
            if existing:
                return None
            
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
            
            if connection is None:
                conn.commit()
            return approval
            
        finally:
            if connection is None:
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
                tier_condition = "((ar.required_tier = 'MAKER_CHECKER' AND ar.status = 'PENDING') OR (ar.required_tier = 'OPS_MANAGER' AND ar.status = 'PENDING'))"
            elif auth_context.role == UserRole.OPS_MANAGER:
                tier_condition = "ar.required_tier = 'OPS_MANAGER' AND ar.status = 'CHECKER_APPROVED'"
            elif auth_context.role == UserRole.COMPLIANCE_OFFICER:
                tier_condition = "ar.required_tier = 'COMPLIANCE_CLEARANCE' AND ar.status = 'PENDING'"
            else:
                return [], 0
            
            # Count total
            cursor.execute(
                f"""
                SELECT COUNT(*) as count FROM approval_requests ar
                JOIN refund_cases rc ON ar.case_id = rc.case_id
                WHERE {tier_condition}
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
                WHERE {tier_condition}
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
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.cursor()
            row = cursor.execute(
                "SELECT * FROM approval_requests WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
            if not row:
                return False, "Approval not found"
            approval = ApprovalService._row_to_approval(row)
            tier = ApprovalTier(approval.required_tier)
            current_status = ApprovalStatus(approval.status)
            
            if not AuthService.check_segregation_of_duties(
                approval.maker_id, auth_context.user_id, tier.value
            ):
                return False, "Segregation of duties violation: cannot approve own case"
            
            if tier == ApprovalTier.MAKER_CHECKER:
                allowed = auth_context.role == UserRole.OPS_CHECKER and current_status == ApprovalStatus.PENDING
                checker_id = auth_context.user_id
                manager_id = None
                compliance_id = None
                new_status = ApprovalStatus.REJECTED if decision == ApprovalDecision.REJECT else ApprovalStatus.APPROVED
            elif tier == ApprovalTier.OPS_MANAGER and current_status == ApprovalStatus.PENDING:
                allowed = auth_context.role == UserRole.OPS_CHECKER
                checker_id = auth_context.user_id
                manager_id = None
                compliance_id = None
                new_status = ApprovalStatus.REJECTED if decision == ApprovalDecision.REJECT else ApprovalStatus.CHECKER_APPROVED
            elif tier == ApprovalTier.OPS_MANAGER and current_status == ApprovalStatus.CHECKER_APPROVED:
                allowed = (
                    auth_context.role == UserRole.OPS_MANAGER
                    and auth_context.user_id != approval.checker_id
                )
                checker_id = approval.checker_id
                manager_id = auth_context.user_id
                compliance_id = None
                new_status = ApprovalStatus.REJECTED if decision == ApprovalDecision.REJECT else ApprovalStatus.APPROVED
            elif tier == ApprovalTier.COMPLIANCE_CLEARANCE:
                allowed = auth_context.role == UserRole.COMPLIANCE_OFFICER and current_status == ApprovalStatus.PENDING
                checker_id = None
                manager_id = None
                compliance_id = auth_context.user_id
                new_status = ApprovalStatus.REJECTED if decision == ApprovalDecision.REJECT else ApprovalStatus.APPROVED
            else:
                allowed = False
                checker_id = manager_id = compliance_id = None
                new_status = current_status
            if not allowed:
                return False, "User role or approval stage is not authorized"
            
            cursor.execute(
                """
                UPDATE approval_requests 
                SET status = ?, checker_id = ?, manager_id = ?, 
                    compliance_officer_id = ?, comments = ?, updated_at = ?
                WHERE approval_id = ? AND status = ?
                """,
                (
                    new_status.value,
                    checker_id,
                    manager_id,
                    compliance_id,
                    comments,
                    datetime.now(timezone.utc).isoformat(),
                    approval_id,
                    current_status.value,
                )
            )
            
            if cursor.rowcount == 0:
                return False, "Approval is not pending or already decided"
            
            AuditService.append_event(
                conn,
                approval.case_id,
                auth_context.user_id,
                "APPROVAL_DECIDED",
                {
                    "decision": decision.value,
                    "comments": comments,
                    "approval_tier": tier.value,
                    "status": new_status.value,
                },
            )
            conn.commit()
            return True, "Decision recorded successfully"
        except Exception:
            conn.rollback()
            raise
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
                if row["status"] in {
                    ApprovalStatus.PENDING.value,
                    ApprovalStatus.CHECKER_APPROVED.value,
                }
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
        
        if required_tier == ApprovalTier.OPS_MANAGER and current_status == ApprovalStatus.PENDING:
            return ApprovalStatus.CHECKER_APPROVED
        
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
