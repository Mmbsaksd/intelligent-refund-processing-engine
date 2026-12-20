import logging
import re

from langchain_core.rate_limiters import InMemoryRateLimiter
from openai import OpenAIError

from src.graph_settings import settings
from src.llm import build_openai_chat_model, ensure_os_trust_store, invoke_with_retry
from .schema import ChunkKnowledge, ExtractedEntity, ExtractedRelation

logger = logging.getLogger(__name__)

_TIME_UNIT_RE = re.compile(
    r"\b(?:second|sec|minute|min|hour|hr|day|business\s+day|calendar\s+day|week|month|year|bd)s?\b",
    flags=re.IGNORECASE,
)
_CURRENCY_AMOUNT_RE = re.compile(
    r"^\s*(?:(?:USD|EUR|GBP|INR|JPY|CAD|AUD|SGD|CHF|AED|CNY)\s*[\d,]+(?:\.\d+)?|"
    r"[\$€£¥₹]\s*[\d,]+(?:\.\d+)?|"
    r"[\d,]+(?:\.\d+)?\s*(?:USD|EUR|GBP|INR|JPY|CAD|AUD|SGD|CHF|AED|CNY|dollars?|euros?|pounds?))"
    r"(?:\s+equivalent|\s+ceiling|\s+limit)?\s*$",
    flags=re.IGNORECASE,
)

SYSTEM_PROMPT = """You extract auditable banking refund knowledge from bank policy text.
Return only facts explicitly supported by the supplied text. Do not invent policy,
regulatory requirements, timelines, amounts, or relationships. Every entity and
relationship must include a short verbatim evidence excerpt from the text. Use the
provided entity and relationship types only. If a fact is ambiguous, omit it.

Classification rules:
- TimeLimit MUST represent a duration/window only (e.g., "15 calendar days", "2 hours",
  "5 business days"). NEVER label monetary amounts or ceilings (e.g., "USD 10,000",
  "USD 20,000", "$25,000", "EUR 60,000") as TimeLimit; record monetary ceilings inside
  attributes on RefundRule or BankingProduct instead.
- RegulatoryBody is a governing authority/regulator (e.g., "Payments Oversight Authority"),
  NOT a Bank.

Relationship direction rules (STRICT):
- GOVERNED_BY: source is the governed entity (Bank, RefundRule, BankingProduct, PaymentRail,
  PaymentNetwork, DisputeType); target MUST be RegulatoryBody.
- APPLIES_TO: source MUST be RefundRule; target is the product, rail, bank, or dispute it covers.
- HAS_TAT: source is RefundRule/BankingProduct/DisputeType; target MUST be TimeLimit (duration only).
- REQUIRES_STATUS: source is RefundRule/BankingProduct/DisputeType/Bank; target MUST be TransactionStatus."""

GEMINI_REQUESTS_PER_SECOND = 14 / 60


class BankingKnowledgeExtractor:
    def __init__(self) -> None:
        self.primary_provider = settings.validate_llm_credentials()
        self.fallback_provider = (
            "gemini"
            if self.primary_provider == "openai" and settings.gemini_api_key
            else None
        )
        self.llm = self._build_llm(self.primary_provider)
        self.fallback_llm = None

    def extract(self, text: str) -> ChunkKnowledge:
        messages = [
            ("system", SYSTEM_PROMPT),
            ("human", f"Extract entities and relationships from this policy excerpt:\n\n{text}"),
        ]
        try:
            raw = invoke_with_retry(
                lambda: self.llm.invoke(messages),
                operation=f"kg_extract:{self.primary_provider}",
                max_retries=settings.openai_max_retries if self.primary_provider == "openai" else 0,
            )
        except OpenAIError as error:
            if self.fallback_provider is None:
                raise
            logger.warning(
                "OpenAI extraction failed (%s); retrying this chunk with Gemini.",
                type(error).__name__,
            )
            if self.fallback_llm is None:
                self.fallback_llm = self._build_llm(self.fallback_provider)
            raw = self.fallback_llm.invoke(messages)
        if not isinstance(raw, ChunkKnowledge):
            raw = ChunkKnowledge.model_validate(raw)
        return self._normalize_knowledge(raw)

    @staticmethod
    def _is_currency_amount(name: str) -> bool:
        return bool(_CURRENCY_AMOUNT_RE.match(name)) and not _TIME_UNIT_RE.search(name)

    @classmethod
    def _normalize_knowledge(cls, knowledge: ChunkKnowledge) -> ChunkKnowledge:
        """Deterministically fix common LLM entity/direction errors without altering the schema."""
        entities: list[ExtractedEntity] = []
        seen_entities: set[tuple[str, str]] = set()
        for entity in knowledge.entities:
            if cls._is_currency_amount(entity.name):
                logger.info(
                    "Dropping standalone monetary amount misclassified as %s: %r",
                    entity.entity_type,
                    entity.name,
                )
                continue
            key = (entity.entity_type, entity.name.strip().lower())
            if key in seen_entities:
                continue
            seen_entities.add(key)
            entities.append(entity)

        relations: list[ExtractedRelation] = []
        seen_relations: set[tuple[str, str, str, str, str]] = set()
        for rel in knowledge.relations:
            s_name, s_type = rel.source_name, rel.source_type
            t_name, t_type = rel.target_name, rel.target_type
            r_type = rel.relation

            # Fix reversed relation directions cleanly
            should_swap = (
                (r_type == "GOVERNED_BY" and s_type == "RegulatoryBody" and t_type != "RegulatoryBody")
                or (r_type == "APPLIES_TO" and t_type == "RefundRule" and s_type != "RefundRule")
                or (r_type == "HAS_TAT" and s_type == "TimeLimit" and t_type != "TimeLimit")
                or (r_type == "REQUIRES_STATUS" and s_type == "TransactionStatus" and t_type != "TransactionStatus")
            )
            if should_swap:
                s_name, s_type, t_name, t_type = t_name, t_type, s_name, s_type

            # Drop standalone currency amounts mistakenly emitted as entity endpoints
            if cls._is_currency_amount(s_name) or cls._is_currency_amount(t_name):
                continue

            # Enforce strict endpoint types for directional relations
            if r_type == "GOVERNED_BY" and t_type != "RegulatoryBody":
                continue
            if r_type == "APPLIES_TO" and s_type != "RefundRule":
                continue
            if r_type == "HAS_TAT" and t_type != "TimeLimit":
                continue
            if r_type == "REQUIRES_STATUS" and t_type != "TransactionStatus":
                continue
            if (s_type, s_name.strip().lower()) == (t_type, t_name.strip().lower()):
                continue

            r_key = (
                s_type,
                s_name.strip().lower(),
                r_type,
                t_type,
                t_name.strip().lower(),
            )
            if r_key in seen_relations:
                continue
            seen_relations.add(r_key)
            relations.append(
                ExtractedRelation(
                    source_name=s_name,
                    source_type=s_type,
                    target_name=t_name,
                    target_type=t_type,
                    relation=r_type,
                    evidence=rel.evidence,
                )
            )

        return ChunkKnowledge(entities=entities, relations=relations)

    @staticmethod
    def _build_llm(provider: str):
        ensure_os_trust_store()
        if provider == "openai":
            model = build_openai_chat_model(temperature=0.0)
            return model.with_structured_output(ChunkKnowledge, method="function_calling")
        else:
            try:
                from langchain_google_genai import ChatGoogleGenerativeAI
            except ImportError as error:
                raise RuntimeError(
                    "Install Gemini support with `uv sync --extra gemini`."
                ) from error

            model = ChatGoogleGenerativeAI(
                model=settings.gemini_model,
                temperature=0,
                google_api_key=settings.gemini_api_key,
                rate_limiter=InMemoryRateLimiter(
                    requests_per_second=GEMINI_REQUESTS_PER_SECOND,
                    check_every_n_seconds=0.1,
                    max_bucket_size=1,
                ),
            )
            return model.with_structured_output(ChunkKnowledge)
