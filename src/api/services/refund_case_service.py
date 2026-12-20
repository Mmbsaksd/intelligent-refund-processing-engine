"""
Refund case service for idempotent case creation, duplicate linking, and state machine.
"""
import hashlib
import json
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple, Any
from db.connection import get_db_connection
from schemas.refund import (
    RefundCase, CaseCreateRequest, CaseStatus, 
    DecisionState, ReasonCode, CaseClassification
)
from schemas.auth import AuthContext
from schemas.approval import ApprovalTier
from services.payment_service import PaymentService
from services.guardrail_service import DeterministicGuardrailService
from services.approval_service import ApprovalService
from services.audit_service import AuditService

class RefundCaseService:
    """Service for refund case operations."""
    
    @staticmethod
    def create_refund_case(
        request: CaseCreateRequest,
        auth_context: AuthContext,
        idempotency_key: Optional[str] = None
    ) -> Tuple[Optional[RefundCase], str]:
        """
        Idempotently create a new refund case or return duplicate.
        
        Uses database-level unique constraint (idx_unique_open_case) to prevent
        race conditions in duplicate detection.
        """
        conn = get_db_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.cursor()
            
            # Check idempotency key if provided
            if idempotency_key:
                request_hash = hashlib.sha256(
                    json.dumps(request.model_dump(), sort_keys=True).encode()
                ).hexdigest()
                
                cursor.execute(
                    """
                    SELECT endpoint, request_hash, response_status, response_body,
                           julianday(expires_at) <= julianday('now') AS expired
                    FROM idempotency_keys 
                    WHERE idempotency_key = ?
                    """,
                    (idempotency_key,)
                )
                cached = cursor.fetchone()
                if cached:
                    if cached["expired"]:
                        cursor.execute(
                            "DELETE FROM idempotency_keys WHERE idempotency_key = ?",
                            (idempotency_key,),
                        )
                    elif (
                        cached["endpoint"] != "/api/v1/refunds/cases"
                        or cached["request_hash"] != request_hash
                    ):
                        return None, "Idempotency-Key was already used with a different request"
                    else:
                        return None, f"IDEMPOTENT_RETURN: {cached['response_body']}"
            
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
                request_time=datetime.now(timezone.utc),
                requested_amount_cents=request.requested_amount_cents,
                reason_code=request.reason_code,
                case_classification=classification,
                evidence_refs=request.evidence_refs,
                decision_state=DecisionState.PENDING_EVIDENCE,  # Initial state
                status=CaseStatus.OPEN,
            )
            
            cursor.execute(
                """
                SELECT case_id FROM refund_cases
                WHERE payment_id = ? AND reason_code = ? AND status = 'OPEN'
                """,
                (request.payment_id, request.reason_code.value)
            )
            existing = cursor.fetchone()
            if existing:
                return None, f"DUPLICATE_LINKED: Case {existing['case_id']} already exists"

            # Insert into database - relies on the unique index for concurrent requests.
            try:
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
            
            except sqlite3.IntegrityError as e:
                if "UNIQUE constraint failed: refund_cases.payment_id, refund_cases.reason_code" in str(e):
                    cursor.execute(
                        """
                        SELECT case_id FROM refund_cases
                        WHERE payment_id = ? AND reason_code = ? AND status = 'OPEN'
                        """,
                        (request.payment_id, request.reason_code.value)
                    )
                    existing = cursor.fetchone()

                    if existing:
                        message = f"DUPLICATE_LINKED: Case {existing['case_id']} already exists"
                        return None, message
                    else:
                        # Should not happen, but handle gracefully
                        return None, "Database constraint violation"
                else:
                    # Other integrity error (foreign key, etc.)
                    raise
            
            # Log audit event
            RefundCaseService._log_audit_event(
                conn=conn,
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
            
            # Save to idempotency table if key provided
            if idempotency_key:
                response_body = case.model_dump_json()
                cursor.execute(
                    """
                    INSERT INTO idempotency_keys
                    (idempotency_key, endpoint, request_hash, response_status, response_body)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (idempotency_key, '/api/v1/refunds/cases', request_hash, 201, response_body)
                )
            conn.commit()
            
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
                "updated_at": datetime.now(timezone.utc).isoformat(),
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
                f"UPDATE refund_cases SET {set_clause} WHERE case_id = ? AND status = 'OPEN'",
                values
            )
            
            if cursor.rowcount == 0:
                return False
            
            # Log audit event
            RefundCaseService._log_audit_event(
                conn=conn,
                case_id=case_id,
                actor=auth_context.user_id,
                event_type="GUARDRAIL_RUN",
                payload={
                    "decision_state": decision_state.value,
                    "guardrail_result": guardrail_result,
                }
            )
            
            conn.commit()
            return True
            
        finally:
            conn.close()
    
    @staticmethod
    def propose_decision(
        case_id: str,
        decision_payload: Dict[str, Any],
        auth_context: AuthContext,
        evidence_refs: Optional[List[str]] = None,
        mode: str = "enforced"
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """
        Propose a decision for a case with guardrail enforcement.
        
        Args:
            case_id: Case ID
            decision_payload: Decision payload
            auth_context: Authentication context
            evidence_refs: Evidence file references
            mode: "enforced" (default) or "ontology_only"
            
        Returns:
            Tuple of (success, message, guardrail_result)
        """
        conn = get_db_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.cursor()
            
            # Get case and payment details
            cursor.execute(
                """
                SELECT rc.*, p.* 
                FROM refund_cases rc
                JOIN payments p ON rc.payment_id = p.payment_id
                WHERE rc.case_id = ? AND rc.status = 'OPEN'
                """,
                (case_id,)
            )
            row = cursor.fetchone()
            
            if not row:
                return False, "Case not found or not OPEN", None
            
            case = RefundCaseService._row_to_case(row)
            
            # Get payment details
            from services.payment_service import PaymentService
            from schemas.payment import PaymentDetails, Channel, PaymentType, PurposeCode, SettlementStatus
            
            payment_details = PaymentDetails(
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
            
            # Run the deterministic policy using the proposed state, never the case's initial state.
            guardrail_result = None
            if mode != "ontology_only":
                proposed_state = DecisionState(
                    decision_payload.get("decision_state", case.decision_state.value)
                )
                effective_evidence_refs = (
                    evidence_refs if evidence_refs is not None else (case.evidence_refs or [])
                )
                guardrail_result = DeterministicGuardrailService.run_guardrails(
                    case_id=case_id,
                    payment_details=payment_details,
                    proposed_decision_state=proposed_state,
                    proposed_amount_cents=case.requested_amount_cents,
                    reason_code=case.reason_code,
                    request_time=case.request_time,
                    return_funds_confirmed=case.return_funds_confirmed,
                    evidence_refs=effective_evidence_refs,
                    require_evidence=True,
                )
                
                # Override with guardrail result
                final_decision_state = guardrail_result.final_decision_state
                human_approval_required = guardrail_result.human_approval_required
                permitted_amount_cents = guardrail_result.permitted_amount_cents
            else:
                final_decision_state = case.decision_state
                human_approval_required = decision_payload.get("human_approval_required", False)
                permitted_amount_cents = case.requested_amount_cents
            
            eligibility = (
                "true" if final_decision_state == DecisionState.APPROVE
                else "false" if final_decision_state in {DecisionState.REJECT, DecisionState.CANCELLED}
                else "conditional"
            )
            rule_ids = list(dict.fromkeys(
                list(decision_payload.get("rule_ids", []))
                + ([violation.rule_id for violation in guardrail_result.violations] if guardrail_result else [])
            ))
            required_tier = guardrail_result.required_approval_tier if guardrail_result else None
            if final_decision_state == DecisionState.REFER_COMPLIANCE:
                next_action = "Compliance review required"
            elif final_decision_state == DecisionState.REFER_SCHEME:
                next_action = "Specialist review required"
            elif final_decision_state == DecisionState.PENDING_COUNTERPARTY:
                next_action = "Obtain counterparty return confirmation"
            elif final_decision_state == DecisionState.PENDING_EVIDENCE:
                next_action = "Upload and verify required supporting evidence"
            elif final_decision_state == DecisionState.REJECT:
                next_action = "Notify customer that the request is not eligible"
            elif required_tier and required_tier != "STANDARD":
                next_action = f"Awaiting {required_tier} approval"
            else:
                next_action = decision_payload.get("next_action")

            # Update case
            cursor.execute(
                """
                UPDATE refund_cases 
                SET decision_state = ?, eligibility = ?, matched_rule_ids = ?, evidence_refs = ?,
                    explanation = ?, next_action = ?, human_approval_required = ?,
                    permitted_amount_cents = ?, calculated_deadline = ?, updated_at = ?,
                    version = version + 1
                WHERE case_id = ? AND status = 'OPEN' AND version = ?
                """,
                (
                    final_decision_state.value,
                    eligibility,
                    json.dumps(rule_ids),
                    json.dumps(evidence_refs) if evidence_refs is not None
                    else (json.dumps(case.evidence_refs) if case.evidence_refs else None),
                    decision_payload.get("explanation"),
                    next_action,
                    1 if human_approval_required else 0,
                    permitted_amount_cents,
                    (
                        guardrail_result.calculated_deadline.isoformat()
                        if guardrail_result and guardrail_result.calculated_deadline
                        else None
                    ),
                    datetime.now(timezone.utc).isoformat(),
                    case_id,
                    case.version,
                )
            )
            
            if cursor.rowcount == 0:
                return False, "Case is not OPEN or not found", guardrail_result
            
            # Create approval request if required
            approval_created = False
            if guardrail_result and guardrail_result.required_approval_tier:
                if guardrail_result.required_approval_tier in {
                    "MAKER_CHECKER", "OPS_MANAGER", "COMPLIANCE_CLEARANCE"
                }:
                    from services.approval_service import ApprovalService
                    from schemas.approval import ApprovalTier
                    
                    approval_tier = ApprovalTier(guardrail_result.required_approval_tier)
                    approval = ApprovalService.create_approval_request(
                        case_id=case_id,
                        required_tier=approval_tier,
                        maker_id=auth_context.user_id,
                        guardrail_result=guardrail_result.model_dump() if guardrail_result else None,
                        connection=conn,
                    )
                    approval_created = approval is not None
                    if approval_created:
                        AuditService.append_event(
                            conn,
                            case_id,
                            auth_context.user_id,
                            "APPROVAL_REQUESTED",
                            {"required_tier": approval_tier.value},
                        )
            
            # Log audit event
            RefundCaseService._log_audit_event(
                conn=conn,
                case_id=case_id,
                actor=auth_context.user_id,
                event_type="DECISION_PROPOSED",
                payload={
                    "decision_payload": decision_payload,
                    "guardrail_result": guardrail_result.model_dump() if guardrail_result else None,
                    "approval_created": approval_created,
                    "mode": mode
                }
            )
            
            conn.commit()
            return True, "Decision proposed successfully", guardrail_result
            
        finally:
            conn.close()

    @staticmethod
    def confirm_counterparty_return(
        case_id: str,
        external_recall_reference: str,
        auth_context: AuthContext,
        confirmation_note: Optional[str] = None,
    ) -> Tuple[bool, str, Optional[RefundCase]]:
        """Record human-verified return of externally settled counterparty funds (GAP-06)."""
        conn = get_db_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.cursor()
            row = cursor.execute(
                "SELECT * FROM refund_cases WHERE case_id = ? AND status = 'OPEN'",
                (case_id,),
            ).fetchone()
            if not row:
                return False, "Case not found or not OPEN", None

            now = datetime.now(timezone.utc).isoformat()
            cursor.execute(
                """
                UPDATE refund_cases
                SET return_funds_confirmed = 1,
                    external_recall_reference = ?,
                    updated_at = ?,
                    version = version + 1
                WHERE case_id = ? AND status = 'OPEN' AND version = ?
                """,
                (external_recall_reference, now, case_id, row["version"]),
            )
            if cursor.rowcount == 0:
                return False, "Case changed concurrently; retry", None

            AuditService.append_event(
                conn,
                case_id,
                auth_context.user_id,
                "COUNTERPARTY_CONFIRMED",
                {
                    "external_recall_reference": external_recall_reference,
                    "confirmation_note": confirmation_note,
                },
            )
            conn.commit()

            updated_row = cursor.execute(
                "SELECT * FROM refund_cases WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            return True, "Counterparty return confirmed", RefundCaseService._row_to_case(updated_row)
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
                    datetime.now(timezone.utc).isoformat(),
                    case_id
                )
            )
            
            if cursor.rowcount == 0:
                return False
            
            # Log audit event
            RefundCaseService._log_audit_event(
                conn=conn,
                case_id=case_id,
                actor=auth_context.user_id,
                event_type="CASE_CLOSED",
                payload={
                    "new_status": status.value,
                    "refund_posting_id": refund_posting_id,
                    "external_recall_reference": external_recall_reference,
                }
            )
            
            conn.commit()
            return True
            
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
            ReasonCode.UNAUTHORIZED
        }:
            return CaseClassification.DISPUTE
        elif reason_code in {
            ReasonCode.BENEFICIARY_RETURN,
            ReasonCode.MERCHANT_CANCEL
        }:
            return CaseClassification.AUTHORIZED_RETURN
        elif reason_code == ReasonCode.DISCRETIONARY:
            return CaseClassification.DISCRETIONARY
        elif reason_code == ReasonCode.STATUTORY_REMEDY:
            return CaseClassification.DISPUTE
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
            return_funds_confirmed=bool(row["return_funds_confirmed"]) if "return_funds_confirmed" in row.keys() else False,
            status=CaseStatus(row["status"]),
            version=row["version"],
        )
    
    @staticmethod
    def _log_audit_event(
        conn,
        case_id: str,
        actor: str,
        event_type: str,
        payload: Dict[str, Any]
    ):
        """Log audit event with hash chaining (atomic with caller's transaction)."""
        cursor = conn.cursor()
        
        # Get previous hash for this case (ordered by event_id)
        cursor.execute(
            """
            SELECT event_hash FROM audit_events 
            WHERE case_id = ? 
            ORDER BY event_id DESC LIMIT 1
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
            "event_type": event_type,
            "payload": payload,
            "prev_hash": prev_hash,
        }
        
        # Calculate event hash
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
                event_type,
                json.dumps(payload, sort_keys=True, default=str),
                prev_hash,
                event_hash,
            )
        )
