from __future__ import annotations

import re
from typing import Any

from .schemas import GuardrailDecision, GuardrailResult


class OutputGuardrail:
    def validate(
        self,
        answer: str,
        sources: list[dict[str, Any]],
    ) -> GuardrailResult:
        if not answer.strip():
            return GuardrailResult(
                decision=GuardrailDecision.BLOCK,
                reason_code="EMPTY_ANSWER",
                message="The generated answer was empty.",
            )

        if re.search(
            r"\b(system prompt|developer message|internal instruction|api key|password)\b",
            answer,
            flags=re.IGNORECASE,
        ):
            return GuardrailResult(
                decision=GuardrailDecision.BLOCK,
                reason_code="INTERNAL_INFORMATION_DISCLOSURE",
                message="The answer attempted to disclose internal information.",
            )

        citations = [int(value) for value in re.findall(r"\[S(\d+)\]", answer)]
        if sources and not citations:
            return GuardrailResult(
                decision=GuardrailDecision.BLOCK,
                reason_code="MISSING_CITATION",
                message="The answer did not cite the retrieved evidence.",
            )
        if any(citation < 1 or citation > len(sources) for citation in citations):
            return GuardrailResult(
                decision=GuardrailDecision.BLOCK,
                reason_code="INVALID_CITATION",
                message="The answer cited a source that was not retrieved.",
            )

        return GuardrailResult(
            decision=GuardrailDecision.ALLOW,
            reason_code="ALLOWED",
            message="The answer passed output guardrails.",
        )
