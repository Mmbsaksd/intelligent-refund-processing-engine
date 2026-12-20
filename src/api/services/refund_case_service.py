"""
Refund case service for idempotent case creation, duplicate linking, and state machine.
"""
import json
import secrets
from datetime import datetime
from typing import Dict, List, Optional, Tuple, Any
from db.connection import get_db_connection
from schemas.refund import (
    RefundCase, CaseCreateRequest, CaseStatus, 
    DecisionState, ReasonCode, CaseClassification
)
from schemas.auth import AuthContext
from services.payment_service import PaymentService
from services.guardrail_service import DeterministicGuardrailService

class RefundCaseService:
    """Service for refund case operations."""
    
    @staticmethod
    def create_refund_case(
        request: CaseCreateRequest,
        auth_context: AuthContext
    ) -> Tuple[Optional[RefundCase], str]:
        """
        Idempotently create a new refund case or return duplicate.
        
        Args:
            request: Case creation request
            auth_context: Authentication context
            
        Returns:
            Tuple of (created case, status message)
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            
            # Check for duplicate open case (Policy Section 8)
            cursor.execute(
                """
                SELECT case_id FROM refund_cases 
                WHERE payment_id = ? AND reason_code = ? AND status = 'OPEN'
                """,
                (request.payment_id, request.reason_code.value)
            )
            duplicate = cursor.fetchone()
            
            if duplicate:
                return None, f"DUPLICATE_LINKED: Case {duplicate['case_id']} already exists"
            
            # Get payment details
            payment = PaymentService.get_payment_details(request.payment_id)
            if not payment:
                return None, "Payment not found"
            
            # Generate case ID
            case_id = f"CASE-{secrets.token_hex(8).upper()}"
            
            # Determine case classification
            classification = RefundCaseService._determine_classification(
                request.reason_code
            )
            
            # Create case with initial state
            case = RefundCase(
                case_id=case_id,
                payment_id=request.payment_id,
                requester_id=request.requester_id,
                channel=request.channel,
                request_time=datetime.utcnow(),
                requested_amount_cents=request.requested_amount_cents,
                reason_code=request.reason_code,
                case_classification=classification,
                evidence_refs=request.evidence_refs,
                decision_state=DecisionState.PENDING_EVIDENCE,  # Initial state
                status=CaseStatus.OPEN,
            )
            
            # Insert into database
            cursor.execute(
                """
                INSERT INTO refund_cases 
                (case_id, payment_id, requester_id, channel, request_time,
                 requested_amount_cents, reason_code, case_classification,
                 evidence_refs, decision_state, status, version)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case.case_id,
                    case.payment_id,
                    case.requester_id,
                    case.channel,
                    case.request_time.isoformat(),
                    case.requested_amount_cents,
                    case.reason_code.value,
                    case.case_classification.value if case.case_classification else None,
                    json.dumps(case.evidence_refs) if case.evidence_refs else None,
                    case.decision_state.value,
                    case.status.value,
                    case.version
                )
            )
            
            conn.commit()
            
            # Log audit event
            RefundCaseService._log_audit_event(
                case_id=case.case_id,
                actor=auth_context.user_id,
                event_type="CASE_CREATED",
                payload={
                    "payment_id": case.payment_id,
                    "requester_id": case.requester_id,
                    "channel": case.channel,
                    "requested_amount_cents": case.requested_amount_cents,
                    "reason_code": case.reason_code.value,
                }
            )
            
            return case, "CREATED"
            
        finally:
            conn.close()
    
    @staticmethod
    def get_case_by_id(case_id: str) -> Optional[RefundCase]:
        """
        Get refund case by ID.
        
        Args:
            case_id: Case ID
            
        Returns:
            Refund case if found, None otherwise
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM refund_cases WHERE case_id = ?",
                (case_id,)
            )
            case = cursor.fetchone()
            
            if not case:
                return None
            
            return RefundCaseService._row_to_case(case)
        finally:
            conn.close()
    
    @staticmethod
    def get_cases_by_payment(payment_id: str) -> List[RefundCase]:
        """
        Get all refund cases for a payment.
        
        Args:
            payment_id: Payment ID
            
        Returns:
            List of refund cases
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM refund_cases WHERE payment_id = ? ORDER BY request_time DESC",
                (payment_id,)
            )
            cases = cursor.fetchall()
            
            return [
                RefundCaseService._row_to_case(row)
                for row in cases
            ]
        finally:
            conn.close()
    
    @staticmethod
    def update_decision_state(
        case_id: str,
        decision_state: DecisionState,
        guardrail_result: Dict[str, Any],
        auth_context: AuthContext
    ) -> bool:
        """
        Update case decision state with guardrail results.
        
        Args:
            case_id: Case ID
            decision_state: New decision state
            guardrail_result: Guardrail engine result
            auth_context: Authentication context
            
        Returns:
            True if successful, False otherwise
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            
            # Prepare update data
            update_data = {
                "decision_state": decision_state.value,
                "updated_at": datetime.utcnow().isoformat(),
            }
            
            # Add guardrail results if available
            if guardrail_result:
                if "eligibility" in guardrail_result:
                    update_data["eligibility"] = guardrail_result["eligibility"]
                
                if "matched_rule_ids" in guardrail_result:
                    update_data["matched_rule_ids"] = json.dumps(
                        guardrail_result["matched_rule_ids"]
                    )
                
                if "calculated_deadline" in guardrail_result:
                    update_data["calculated_deadline"] = (
                        guardrail_result["calculated_deadline"].isoformat()
                        if guardrail_result["calculated_deadline"]
                        else None
                    )
                
                if "permitted_amount_cents" in guardrail_result:
                    update_data["permitted_amount_cents"] = (
                        guardrail_result["permitted_amount_cents"]
                    )
                
                if "human_approval_required" in guardrail_result:
                    update_data["human_approval_required"] = (
                        1 if guardrail_result["human_approval_required"] else 0
                    )
                
                if "explanation" in guardrail_result:
                    update_data["explanation"] = guardrail_result["explanation"]
                
                if "next_action" in guardrail_result:
                    update_data["next_action"] = guardrail_result["next_action"]
            
            # Build update query
            set_clause = ", ".join([f"{k} = ?" for k in update_data.keys()])
            values = list(update_data.values())
            values.append(case_id)  # For WHERE clause
            
            cursor.execute(
                f"UPDATE refund_cases SET {set_clause} WHERE case_id = ?",
                values
            )
            
            conn.commit()
            
            # Log audit event
            RefundCaseService._log_audit_event(
                case_id=case_id,
                actor=auth_context.user_id,
                event_type="GUARDRAIL_RUN",
                payload={
                    "decision_state": decision_state.value,
                    "guardrail_result": guardrail_result,
                }
            )
            
            return cursor.rowcount > 0
            
        finally:
            conn.close()
    
    @staticmethod
    def propose_decision(
        case_id: str,
        decision_payload: Dict[str, Any],
        auth_context: AuthContext
    ) -> bool:
        """
        Propose a decision for a case.
        
        Args:
            case_id: Case ID
            decision_payload: Decision payload
            auth_context: Authentication context
            
        Returns:
            True if successful, False otherwise
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            
            # Update case with decision
            cursor.execute(
                """
                UPDATE refund_cases 
                SET eligibility = ?, decision_state = ?, matched_rule_ids = ?,
                    explanation = ?, next_action = ?, human_approval_required = ?,
                    updated_at = ?, version = version + 1
                WHERE case_id = ?
                """,
                (
                    decision_payload.get("eligibility"),
                    decision_payload.get("decision_state"),
                    json.dumps(decision_payload.get("rule_ids", [])),
                    decision_payload.get("explanation"),
                    decision_payload.get("next_action"),
                    1 if decision_payload.get("human_approval_required") else 0,
                    datetime.utcnow().isoformat(),
                    case_id
                )
            )
            
            conn.commit()
            
            # Log audit event
            RefundCaseService._log_audit_event(
                case_id=case_id,
                actor=auth_context.user_id,
                event_type="DECISION_PROPOSED",
                payload=decision_payload
            )
            
            return cursor.rowcount > 0
            
        finally:
            conn.close()
    
    @staticmethod
    def close_case(
        case_id: str,
        status: CaseStatus,
        auth_context: AuthContext,
        refund_posting_id: Optional[str] = None,
        external_recall_reference: Optional[str] = None
    ) -> bool:
        """
        Close a refund case.
        
        Args:
            case_id: Case ID
            status: New case status
            auth_context: Authentication context
            refund_posting_id: Refund posting ID (if executed)
            external_recall_reference: External recall reference (if applicable)
            
        Returns:
            True if successful, False otherwise
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            
            cursor.execute(
                """
                UPDATE refund_cases 
                SET status = ?, refund_posting_id = ?, 
                    external_recall_reference = ?, updated_at = ?,
                    version = version + 1
                WHERE case_id = ? AND status = 'OPEN'
                """,
                (
                    status.value,
                    refund_posting_id,
                    external_recall_reference,
                    datetime.utcnow().isoformat(),
                    case_id
                )
            )
            
            conn.commit()
            
            # Log audit event
            RefundCaseService._log_audit_event(
                case_id=case_id,
                actor=auth_context.user_id,
                event_type="CASE_CLOSED",
                payload={
                    "new_status": status.value,
                    "refund_posting_id": refund_posting_id,
                    "external_recall_reference": external_recall_reference,
                }
            )
            
            return cursor.rowcount > 0
            
        finally:
            conn.close()
    
    @staticmethod
    def _determine_classification(reason_code: ReasonCode) -> CaseClassification:
        """Determine case classification based on reason code."""
        if reason_code in {
            ReasonCode.BANK_ERROR,
            ReasonCode.DUPLICATE_DEBIT,
            ReasonCode.PROCESSING_ERROR
        }:
            return CaseClassification.ERROR
        elif reason_code in {
            ReasonCode.UNAUTHORIZED,
            ReasonCode.DISCRETIONARY
        }:
            return CaseClassification.DISPUTE
        elif reason_code in {
            ReasonCode.BENEFICIARY_RETURN,
            ReasonCode.MERCHANT_CANCEL
        }:
            return CaseClassification.AUTHORIZED_RETURN
        else:
            return CaseClassification.DISCRETIONARY
    
    @staticmethod
    def _row_to_case(row: Dict[str, Any]) -> RefundCase:
        """Convert database row to RefundCase object."""
        return RefundCase(
            case_id=row["case_id"],
            payment_id=row["payment_id"],
            requester_id=row["requester_id"],
            channel=row["channel"],
            request_time=datetime.fromisoformat(row["request_time"]),
            requested_amount_cents=row["requested_amount_cents"],
            reason_code=ReasonCode(row["reason_code"]),
            case_classification=(
                CaseClassification(row["case_classification"])
                if row["case_classification"]
                else None
            ),
            evidence_refs=(
                json.loads(row["evidence_refs"])
                if row["evidence_refs"]
                else None
            ),
            decision_state=DecisionState(row["decision_state"]),
            eligibility=(
                row["eligibility"]
                if row["eligibility"]
                else None
            ),
            matched_rule_ids=(
                json.loads(row["matched_rule_ids"])
                if row["matched_rule_ids"]
                else None
            ),
            calculated_deadline=(
                datetime.fromisoformat(row["calculated_deadline"])
                if row["calculated_deadline"]
                else None
            ),
            permitted_amount_cents=row["permitted_amount_cents"],
            compliance_status=row["compliance_status"],
            human_approval_required=bool(row["human_approval_required"]),
            explanation=row["explanation"],
            next_action=row["next_action"],
            external_recall_reference=row["external_recall_reference"],
            refund_posting_id=row["refund_posting_id"],
            status=CaseStatus(row["status"]),
            version=row["version"],
        )
    
    @staticmethod
    def _log_audit_event(
        case_id: str,
        actor: str,
        event_type: str,
        payload: Dict[str, Any]
    ):
        """Log audit event with hash chaining."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            
            # Get previous hash for this case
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
                "timestamp": datetime.utcnow().isoformat(),
                "actor": actor,
                "event_type": event_type,
                "payload": payload,
                "prev_hash": prev_hash,
            }
            
            # Calculate event hash
            event_json = json.dumps(event_data, sort_keys=True, default=str)
            event_hash = hashlib.sha256(event_json.encode()).hexdigest()
            event_data["event_hash"] = event_hash
            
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
                    event_type,
                    json.dumps(payload),
                    prev_hash,
                    event_hash,
                )
            )
            
            conn.commit()
            
        finally:
            conn.close()