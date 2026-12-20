from __future__ import annotations

import re
from typing import Any

from .schemas import CustomerInformation, QueryUnderstanding


class QueryProcessor:
    """Deterministic query understanding without changing the customer's values."""

    _TRANSACTION_ID = re.compile(
        r"\b(?:txn|transaction(?:\s+(?:id|reference))?|payment\s+reference)"
        r"\s*(?:is|:|#|-)?\s*([A-Za-z0-9][A-Za-z0-9_-]{2,})",
        flags=re.IGNORECASE,
    )
    _CUSTOMER_ID = re.compile(
        r"\bcustomer(?:\s+(?:id|number))?\s*(?:is|:|#|-)?\s*"
        r"([A-Za-z0-9][A-Za-z0-9_-]{2,})",
        flags=re.IGNORECASE,
    )
    _PAYMENT_REFERENCE = re.compile(
        r"\b(?:payment(?:\s+reference)?|reference)\s*(?:is|:|#|-)?\s*"
        r"([A-Za-z0-9][A-Za-z0-9_-]{2,})",
        flags=re.IGNORECASE,
    )
    _AMOUNT = re.compile(
        r"(?:₹|rs\.?|inr|usd|\$|€|£|gbp)\s*"
        r"([0-9][0-9,]*(?:\.[0-9]+)?)",
        flags=re.IGNORECASE,
    )
    _AMOUNT_WITH_CURRENCY = re.compile(
        r"\b([0-9][0-9,]*(?:\.[0-9]+)?)\s*(inr|usd|eur|gbp)\b",
        flags=re.IGNORECASE,
    )
    _DATE = re.compile(
        r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}|"
        r"today|yesterday|tomorrow)\b",
        flags=re.IGNORECASE,
    )

    _INTENT_PATTERNS = (
        ("refund_deadline", r"\b(how long|how many days|deadline|time limit|when)\b"),
        ("partial_refund", r"\b(partial refund|partially refund)\b"),
        ("refund_rejection", r"\b(why (?:was|is).*rejected|rejection|declined)\b"),
        ("refund_process", r"\b(how (?:do|can) i|process|steps|procedure)\b"),
        ("refund_eligibility", r"\b(can i|get a refund|eligible|eligibility|qualify)\b"),
        ("refund_policy", r"\b(policy|rule|condition|exception)\b"),
    )

    _ENTITY_PATTERNS = (
        ("Payment", r"\b(payment|transaction|purchase)\b"),
        ("Refund", r"\b(refund|reimbursement)\b"),
        ("Merchant", r"\b(merchant|seller|vendor)\b"),
        ("Bank", r"\b(bank|issuing bank)\b"),
        ("Debit card", r"\b(debit card)\b"),
        ("Credit card", r"\b(credit card)\b"),
        ("UPI", r"\bupi\b"),
        ("Time limit", r"\b(deadline|time limit|how many days|how long)\b"),
        ("Policy", r"\b(policy|rule|condition|exception)\b"),
    )

    _PAYMENT_METHODS = (
        ("debit card", r"\bdebit card\b"),
        ("credit card", r"\bcredit card\b"),
        ("bank transfer", r"\bbank transfer\b"),
        ("UPI", r"\bupi\b"),
        ("ACH", r"\bach\b"),
    )

    _REFUND_REASONS = (
        ("duplicate payment", r"\bduplicate (?:payment|debit|transaction)\b"),
        ("merchant cancellation", r"\bmerchant (?:cancelled|canceled|cancelled)\b"),
        ("unauthorized transaction", r"\bunauthorized\b"),
        ("bank error", r"\bbank error\b"),
        ("failed transaction", r"\bfailed transaction\b"),
    )

    def process(
        self,
        query: str,
        application_context: dict[str, Any] | None = None,
    ) -> QueryUnderstanding:
        normalized = re.sub(r"\s+", " ", query).strip()
        context = application_context or {}

        customer_information = self._extract_customer_information(
            normalized,
            context,
        )
        intent = self._extract_intent(normalized)
        entities = self._extract_entities(normalized)
        searchable_terms = self._searchable_terms(normalized)
        retrieval_queries = self._decompose(normalized, intent)

        missing = list(customer_information.missing_fields)
        requires_clarification = (
            intent == "ambiguous"
            or (
                intent in {"refund_eligibility", "transaction_refund"}
                and customer_information.transaction_id is None
                and customer_information.payment_reference is None
            )
        )
        if requires_clarification and "transaction identifier" not in missing:
            missing.append("transaction identifier")

        return QueryUnderstanding(
            original_query=query,
            normalized_query=normalized,
            intent=intent,
            entities=entities,
            customer_information=customer_information,
            missing_information=missing,
            retrieval_queries=retrieval_queries,
            searchable_terms=searchable_terms,
            requires_clarification=requires_clarification,
        )

    def _extract_customer_information(
        self,
        query: str,
        context: dict[str, Any],
    ) -> CustomerInformation:
        values: dict[str, str | None] = {}
        provenance: dict[str, str] = {}

        for field in (
            "customer_id",
            "transaction_id",
            "payment_reference",
            "merchant",
            "amount",
            "currency",
            "transaction_date",
            "payment_method",
            "refund_amount",
            "refund_reason",
            "order_status",
        ):
            if field in context and context[field] is not None:
                values[field] = str(context[field])
                provenance[field] = "authorized_application_context"

        transaction_match = self._TRANSACTION_ID.search(query)
        if transaction_match and values.get("transaction_id") is None:
            values["transaction_id"] = transaction_match.group(1)
            provenance["transaction_id"] = "customer_query"

        customer_match = self._CUSTOMER_ID.search(query)
        if customer_match and values.get("customer_id") is None:
            values["customer_id"] = customer_match.group(1)
            provenance["customer_id"] = "customer_query"

        reference_match = self._PAYMENT_REFERENCE.search(query)
        if reference_match and values.get("payment_reference") is None:
            values["payment_reference"] = reference_match.group(1)
            provenance["payment_reference"] = "customer_query"

        amount_match = self._AMOUNT.search(query)
        amount_currency_match = self._AMOUNT_WITH_CURRENCY.search(query)
        if amount_match and values.get("amount") is None:
            values["amount"] = amount_match.group(1)
            provenance["amount"] = "customer_query"
        elif amount_currency_match and values.get("amount") is None:
            values["amount"] = amount_currency_match.group(1)
            provenance["amount"] = "customer_query"

        if amount_match and values.get("currency") is None:
            values["currency"] = self._currency_from_symbol(amount_match.group(0))
            provenance["currency"] = "customer_query"
        elif amount_currency_match and values.get("currency") is None:
            values["currency"] = amount_currency_match.group(2).upper()
            provenance["currency"] = "customer_query"

        date_match = self._DATE.search(query)
        if date_match and values.get("transaction_date") is None:
            values["transaction_date"] = date_match.group(0)
            provenance["transaction_date"] = "customer_query"

        for method, pattern in self._PAYMENT_METHODS:
            if re.search(pattern, query, flags=re.IGNORECASE):
                values.setdefault("payment_method", method)
                provenance.setdefault("payment_method", "customer_query")
                break

        for reason, pattern in self._REFUND_REASONS:
            if re.search(pattern, query, flags=re.IGNORECASE):
                values.setdefault("refund_reason", reason)
                provenance.setdefault("refund_reason", "customer_query")
                break

        missing = [
            field
            for field in (
                "transaction_id",
                "payment_reference",
                "amount",
                "currency",
                "transaction_date",
                "payment_method",
                "refund_reason",
            )
            if values.get(field) is None
        ]
        return CustomerInformation(
            **values,
            provenance=provenance,
            missing_fields=missing,
        )

    def _extract_intent(self, query: str) -> str:
        lowered = query.lower()
        if not re.search(r"\b(refund|policy|payment|transaction|merchant)\b", lowered):
            return "ambiguous"
        for intent, pattern in self._INTENT_PATTERNS:
            if re.search(pattern, lowered):
                return intent
        if "transaction" in lowered or "payment" in lowered:
            return "transaction_refund"
        return "general_policy"

    def _extract_entities(self, query: str) -> list[str]:
        entities: list[str] = []
        for entity, pattern in self._ENTITY_PATTERNS:
            if re.search(pattern, query, flags=re.IGNORECASE) and entity not in entities:
                entities.append(entity)
        return entities

    @staticmethod
    def _searchable_terms(query: str) -> list[str]:
        terms = re.findall(r"[A-Za-z0-9]+", query)
        stopwords = {
            "a",
            "an",
            "and",
            "can",
            "do",
            "for",
            "how",
            "i",
            "is",
            "long",
            "my",
            "of",
            "the",
            "to",
            "what",
            "when",
        }
        return [
            term
            for term in terms
            if term.lower() not in stopwords
        ]

    def _decompose(self, query: str, intent: str) -> list[str]:
        if intent not in {
            "refund_eligibility",
            "refund_deadline",
            "refund_process",
        }:
            return [query]
        parts = re.split(r"\s+and\s+", query, flags=re.IGNORECASE)
        if len(parts) < 2:
            return [query]
        unique: list[str] = []
        for part in parts:
            cleaned = part.strip()
            if cleaned and cleaned not in unique:
                unique.append(cleaned)
        return unique or [query]

    @staticmethod
    def _currency_from_symbol(text: str) -> str:
        normalized = text.lower()
        if "₹" in normalized or "inr" in normalized or "rs" in normalized:
            return "INR"
        if "$" in normalized or "usd" in normalized:
            return "USD"
        if "£" in normalized or "gbp" in normalized:
            return "GBP"
        if "€" in normalized:
            return "EUR"
        return "UNKNOWN"
