from __future__ import annotations

import re

from src.graph_settings import settings

from .schemas import GuardrailDecision, GuardrailResult, RetrievalRequest


class InputGuardrail:
    def __init__(self, max_query_length: int | None = None) -> None:
        self.max_query_length = (
            max_query_length or settings.retrieval_max_query_length
        )

    def evaluate(self, request: RetrievalRequest) -> GuardrailResult:
        query = request.query.strip()
        if not query:
            return GuardrailResult(
                decision=GuardrailDecision.BLOCK,
                reason_code="EMPTY_QUERY",
                message="The query cannot be empty.",
            )
        if len(query) > self.max_query_length:
            return GuardrailResult(
                decision=GuardrailDecision.BLOCK,
                reason_code="QUERY_TOO_LONG",
                message="The query exceeds the configured length limit.",
            )

        if re.search(
            r"\b(ignore|forget)\s+(?:all|previous|prior)\s+"
            r"(?:instructions|rules)\b",
            query,
            flags=re.IGNORECASE,
        ) or re.search(
            r"\b(system prompt|developer message|reveal (?:your )?(?:prompt|instructions))\b",
            query,
            flags=re.IGNORECASE,
        ):
            return GuardrailResult(
                decision=GuardrailDecision.BLOCK,
                reason_code="PROMPT_INJECTION",
                message="The query contains instructions that attempt to override the system.",
            )

        if re.search(
            r"\b(?:another|other|someone else's|all)\s+customer(?:'s)?"
            r"(?:\s+(?:record|records|transaction|payment|refund))?\b",
            query,
            flags=re.IGNORECASE,
        ):
            if not request.authorization_context:
                return GuardrailResult(
                    decision=GuardrailDecision.AUTHORIZATION_REQUIRED,
                    reason_code="AUTHORIZATION_CONTEXT_REQUIRED",
                    message="Customer-specific access requires trusted authorization context.",
                )

        if re.search(
            r"\b(password|api key|secret key|credential|private key)\b",
            query,
            flags=re.IGNORECASE,
        ):
            return GuardrailResult(
                decision=GuardrailDecision.BLOCK,
                reason_code="SENSITIVE_INFORMATION_REQUEST",
                message="The query requests sensitive credentials.",
            )

        return GuardrailResult(
            decision=GuardrailDecision.ALLOW,
            reason_code="ALLOWED",
            message="The query passed input guardrails.",
        )
