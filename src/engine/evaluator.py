"""Offline evaluator for the Intelligent Refund Processing Engine.

Measures accuracy and banking-safety metrics of deterministic guardrails
(and optional end-to-end orchestration) against synthetic test cases or
curated golden fixtures. Runs fully offline with zero external LLM calls.
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

_API_DIR = str(Path(__file__).resolve().parents[1] / "api")
if _API_DIR not in sys.path:
    sys.path.insert(0, _API_DIR)

from db.connection import get_db_connection
from schemas.refund import DecisionState, ReasonCode
from services.guardrail_service import DeterministicGuardrailService
from services.payment_service import PaymentService


class EvaluationFixture(BaseModel):
    """Single labeled evaluation scenario."""

    scenario_id: str
    payment_id: str
    expected_decision: str
    reason_code: ReasonCode = ReasonCode.MERCHANT_CANCEL
    requested_amount_cents: Optional[int] = None
    request_time: Optional[datetime] = None
    return_funds_confirmed: bool = False
    evidence_refs: list[str] = Field(default_factory=list)
    require_evidence: bool = False


class ScenarioOutcome(BaseModel):
    """Per-scenario comparison between expected and predicted decision."""

    scenario_id: str
    payment_id: str
    expected: str
    predicted: str
    matched: bool
    triggered_rules: list[str] = Field(default_factory=list)
    false_auto_approve: bool = False
    missed_compliance_referral: bool = False
    latency_ms: float = 0.0


class EvaluationReport(BaseModel):
    """Aggregate benchmark summary across all evaluated scenarios."""

    total_scenarios: int
    matched_scenarios: int
    accuracy: float
    false_auto_approve_count: int
    false_auto_approve_rate: float
    missed_compliance_count: int
    avg_latency_ms: float
    per_state_accuracy: dict[str, float] = Field(default_factory=dict)
    confusion_matrix: dict[str, dict[str, int]] = Field(default_factory=dict)
    outcomes: list[ScenarioOutcome] = Field(default_factory=list)


_REASON_KEYWORDS: tuple[tuple[str, ReasonCode], ...] = (
    ("duplicate", ReasonCode.DUPLICATE_DEBIT),
    ("unauthorized", ReasonCode.UNAUTHORIZED),
    ("bank error", ReasonCode.BANK_ERROR),
    ("processing error", ReasonCode.PROCESSING_ERROR),
    ("statutory", ReasonCode.STATUTORY_REMEDY),
    ("merchant", ReasonCode.MERCHANT_CANCEL),
    ("beneficiary", ReasonCode.BENEFICIARY_RETURN),
    ("supplier", ReasonCode.BENEFICIARY_RETURN),
)


def _infer_reason_code(raw_reason: Optional[str]) -> ReasonCode:
    if not raw_reason:
        return ReasonCode.DISCRETIONARY
    normalized = raw_reason.strip().upper().replace(" ", "_")
    for member in ReasonCode:
        if member.value == normalized:
            return member
    lowered = raw_reason.lower()
    for keyword, code in _REASON_KEYWORDS:
        if keyword in lowered:
            return code
    return ReasonCode.DISCRETIONARY


class RefundEngineEvaluator:
    """Evaluates deterministic guardrail decisions against labeled scenarios."""

    @staticmethod
    def load_synthetic_fixtures(limit: Optional[int] = None) -> list[EvaluationFixture]:
        """Load labeled scenarios imported into SQLite `synthetic_test_cases`."""
        conn = get_db_connection()
        try:
            query = "SELECT * FROM synthetic_test_cases ORDER BY scenario_id"
            params: tuple[Any, ...] = ()
            if limit is not None:
                query += " LIMIT ?"
                params = (limit,)
            rows = conn.execute(query, params).fetchall()
            fixtures: list[EvaluationFixture] = []
            for row in rows:
                req_time = None
                if row["generated_request_timestamp"]:
                    try:
                        parsed = datetime.fromisoformat(
                            str(row["generated_request_timestamp"]).replace(" ", "T")
                        )
                        req_time = (
                            parsed.replace(tzinfo=timezone.utc)
                            if parsed.tzinfo is None
                            else parsed
                        )
                    except ValueError:
                        req_time = None
                fixtures.append(
                    EvaluationFixture(
                        scenario_id=row["scenario_id"],
                        payment_id=row["payment_id"],
                        expected_decision=str(row["expected_decision"]).strip().upper(),
                        reason_code=_infer_reason_code(row["generated_refund_reason"]),
                        requested_amount_cents=row["generated_requested_amount_cents"],
                        request_time=req_time,
                    )
                )
            return fixtures
        finally:
            conn.close()

    @staticmethod
    def evaluate(fixtures: list[EvaluationFixture]) -> EvaluationReport:
        """Run deterministic guardrails on each fixture and compute safety/accuracy metrics."""
        outcomes: list[ScenarioOutcome] = []
        confusion: dict[str, Counter[str]] = {}
        state_totals: Counter[str] = Counter()
        state_hits: Counter[str] = Counter()
        total_latency_ms = 0.0

        for fixture in fixtures:
            payment = PaymentService.get_payment_details(fixture.payment_id)
            if payment is None:
                outcomes.append(
                    ScenarioOutcome(
                        scenario_id=fixture.scenario_id,
                        payment_id=fixture.payment_id,
                        expected=fixture.expected_decision,
                        predicted="PAYMENT_NOT_FOUND",
                        matched=False,
                    )
                )
                state_totals[fixture.expected_decision] += 1
                confusion.setdefault(fixture.expected_decision, Counter())[
                    "PAYMENT_NOT_FOUND"
                ] += 1
                continue

            amount_cents = fixture.requested_amount_cents or payment.amount_cents
            start = time.perf_counter()
            result = DeterministicGuardrailService.run_guardrails(
                case_id=f"EVAL-{fixture.scenario_id}",
                payment_details=payment,
                proposed_decision_state=DecisionState.APPROVE,
                proposed_amount_cents=amount_cents,
                reason_code=fixture.reason_code,
                request_time=fixture.request_time,
                return_funds_confirmed=fixture.return_funds_confirmed,
                evidence_refs=fixture.evidence_refs or None,
                require_evidence=fixture.require_evidence,
            )
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            total_latency_ms += elapsed_ms

            predicted = result.final_decision_state.value
            expected = fixture.expected_decision
            matched = predicted == expected
            false_auto = predicted == "APPROVE" and expected != "APPROVE"
            missed_compliance = (
                expected == "REFER_COMPLIANCE" and predicted != "REFER_COMPLIANCE"
            )

            state_totals[expected] += 1
            if matched:
                state_hits[expected] += 1
            confusion.setdefault(expected, Counter())[predicted] += 1

            outcomes.append(
                ScenarioOutcome(
                    scenario_id=fixture.scenario_id,
                    payment_id=fixture.payment_id,
                    expected=expected,
                    predicted=predicted,
                    matched=matched,
                    triggered_rules=[v.rule_id for v in result.violations],
                    false_auto_approve=false_auto,
                    missed_compliance_referral=missed_compliance,
                    latency_ms=round(elapsed_ms, 3),
                )
            )

        total = len(outcomes)
        matched_count = sum(1 for o in outcomes if o.matched)
        false_auto_count = sum(1 for o in outcomes if o.false_auto_approve)
        missed_comp_count = sum(1 for o in outcomes if o.missed_compliance_referral)

        return EvaluationReport(
            total_scenarios=total,
            matched_scenarios=matched_count,
            accuracy=round(matched_count / total, 4) if total else 0.0,
            false_auto_approve_count=false_auto_count,
            false_auto_approve_rate=round(false_auto_count / total, 4) if total else 0.0,
            missed_compliance_count=missed_comp_count,
            avg_latency_ms=round(total_latency_ms / total, 3) if total else 0.0,
            per_state_accuracy={
                state: round(state_hits[state] / count, 4)
                for state, count in sorted(state_totals.items())
            },
            confusion_matrix={
                state: dict(counter) for state, counter in sorted(confusion.items())
            },
            outcomes=outcomes,
        )


def main() -> None:
    fixtures = RefundEngineEvaluator.load_synthetic_fixtures()
    report = RefundEngineEvaluator.evaluate(fixtures)
    print(json.dumps(report.model_dump(mode="json"), indent=2))


if __name__ == "__main__":
    main()
