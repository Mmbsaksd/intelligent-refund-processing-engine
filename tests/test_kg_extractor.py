from __future__ import annotations

import sys
from types import ModuleType

import pytest
from langchain_core.rate_limiters import InMemoryRateLimiter
from openai import OpenAIError

from config.settings import settings
from src.knowledge_graph.extractor import BankingKnowledgeExtractor
from src.knowledge_graph.schema import ChunkKnowledge


class FakeModel:
    def __init__(
        self,
        result: ChunkKnowledge | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result or ChunkKnowledge()
        self.error = error
        self.invocations = 0

    def invoke(self, messages: list[tuple[str, str]]) -> ChunkKnowledge:
        self.invocations += 1
        if self.error is not None:
            raise self.error
        return self.result


def test_gemini_model_is_paced_below_free_tier_request_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    class FakeGeminiModel:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

        def with_structured_output(self, schema: type[ChunkKnowledge]) -> FakeModel:
            return FakeModel()

    fake_module = ModuleType("langchain_google_genai")
    fake_module.ChatGoogleGenerativeAI = FakeGeminiModel
    monkeypatch.setitem(sys.modules, "langchain_google_genai", fake_module)

    BankingKnowledgeExtractor._build_llm("gemini")

    limiter = captured["rate_limiter"]
    assert isinstance(limiter, InMemoryRateLimiter)
    assert limiter.requests_per_second == pytest.approx(14 / 60)
    assert limiter.max_bucket_size == 1


def test_auto_selects_gemini_when_openai_key_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gemini_model = FakeModel()
    monkeypatch.setattr(settings, "llm_provider", "auto")
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "gemini_api_key", "test-gemini-key")
    monkeypatch.setattr(
        BankingKnowledgeExtractor,
        "_build_llm",
        staticmethod(lambda provider: gemini_model if provider == "gemini" else None),
    )

    extractor = BankingKnowledgeExtractor()

    assert extractor.primary_provider == "gemini"
    assert extractor.extract("policy") == ChunkKnowledge()
    assert gemini_model.invocations == 1


def test_openai_api_error_falls_back_to_gemini(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    openai_model = FakeModel(error=OpenAIError("provider unavailable"))
    gemini_model = FakeModel()
    models = {"openai": openai_model, "gemini": gemini_model}
    monkeypatch.setattr(settings, "llm_provider", "auto")
    monkeypatch.setattr(settings, "openai_api_key", "test-openai-key")
    monkeypatch.setattr(settings, "gemini_api_key", "test-gemini-key")
    monkeypatch.setattr(
        BankingKnowledgeExtractor,
        "_build_llm",
        staticmethod(lambda provider: models[provider]),
    )

    extractor = BankingKnowledgeExtractor()

    assert extractor.primary_provider == "openai"
    assert extractor.extract("policy") == ChunkKnowledge()
    assert openai_model.invocations == 1
    assert gemini_model.invocations == 1
    assert "retrying this chunk with Gemini" in caplog.text


def test_auto_requires_at_least_one_provider_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "llm_provider", "auto")
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "gemini_api_key", None)

    with pytest.raises(ValueError, match="OPENAI_API_KEY or GEMINI_API_KEY"):
        BankingKnowledgeExtractor()


def test_normalize_drops_currency_amounts_misclassified_as_time_limit() -> None:
    from src.knowledge_graph.schema import ExtractedEntity, ExtractedRelation

    raw = ChunkKnowledge(
        entities=[
            ExtractedEntity(name="USD 20,000", entity_type="TimeLimit", evidence="ceiling of USD 20,000"),
            ExtractedEntity(name="$10,000", entity_type="TimeLimit", evidence="up to $10,000"),
            ExtractedEntity(name="EUR 60,000.00", entity_type="TimeLimit", evidence="EUR 60,000.00"),
            ExtractedEntity(name="15 calendar days", entity_type="TimeLimit", evidence="within 15 calendar days"),
            ExtractedEntity(name="2 hours", entity_type="TimeLimit", evidence="within 2 hours"),
            ExtractedEntity(name="P06 Medical Remittance", entity_type="BankingProduct", evidence="P06 medical"),
        ],
        relations=[
            ExtractedRelation(
                source_name="P06 Medical Remittance",
                source_type="BankingProduct",
                target_name="USD 20,000",
                target_type="TimeLimit",
                relation="HAS_TAT",
                evidence="ceiling of USD 20,000",
            ),
            ExtractedRelation(
                source_name="15 calendar days",
                source_type="TimeLimit",
                target_name="P06 Medical Remittance",
                target_type="BankingProduct",
                relation="HAS_TAT",
                evidence="within 15 calendar days",
            ),
        ],
    )
    cleaned = BankingKnowledgeExtractor._normalize_knowledge(raw)
    time_limits = [e.name for e in cleaned.entities if e.entity_type == "TimeLimit"]
    assert time_limits == ["15 calendar days", "2 hours"]
    assert len(cleaned.relations) == 1
    assert cleaned.relations[0].source_name == "P06 Medical Remittance"
    assert cleaned.relations[0].target_name == "15 calendar days"


def test_normalize_fixes_reversed_governed_by_and_applies_to_and_endpoint_types() -> None:
    from src.knowledge_graph.schema import ExtractedEntity, ExtractedRelation

    raw = ChunkKnowledge(
        entities=[
            ExtractedEntity(name="Meridian Demo Bank", entity_type="Bank", evidence="Meridian Demo Bank"),
            ExtractedEntity(
                name="Payments Oversight Authority",
                entity_type="RegulatoryBody",
                evidence="Payments Oversight Authority",
            ),
            ExtractedEntity(
                name="P04 Bill and Merchant Payments",
                entity_type="RefundRule",
                evidence="P04 bill and merchant payments",
            ),
        ],
        relations=[
            # Reversed GOVERNED_BY
            ExtractedRelation(
                source_name="Payments Oversight Authority",
                source_type="RegulatoryBody",
                target_name="Meridian Demo Bank",
                target_type="Bank",
                relation="GOVERNED_BY",
                evidence="Governed by: Payments Oversight Authority",
            ),
            # Reversed APPLIES_TO
            ExtractedRelation(
                source_name="Meridian Demo Bank",
                source_type="Bank",
                target_name="P04 Bill and Merchant Payments",
                target_type="RefundRule",
                relation="APPLIES_TO",
                evidence="Meridian Demo Bank permits P04",
            ),
            # Invalid GOVERNED_BY target (not RegulatoryBody) -> must be dropped
            ExtractedRelation(
                source_name="P04 Bill and Merchant Payments",
                source_type="RefundRule",
                target_name="Meridian Demo Bank",
                target_type="Bank",
                relation="GOVERNED_BY",
                evidence="bad relation",
            ),
            # Invalid REQUIRES_STATUS target (not TransactionStatus) -> must be dropped
            ExtractedRelation(
                source_name="P04 Bill and Merchant Payments",
                source_type="RefundRule",
                target_name="Meridian Demo Bank",
                target_type="Bank",
                relation="REQUIRES_STATUS",
                evidence="bad status",
            ),
        ],
    )
    cleaned = BankingKnowledgeExtractor._normalize_knowledge(raw)
    rels = {(r.source_name, r.relation, r.target_name) for r in cleaned.relations}
    assert rels == {
        ("Meridian Demo Bank", "GOVERNED_BY", "Payments Oversight Authority"),
        ("P04 Bill and Merchant Payments", "APPLIES_TO", "Meridian Demo Bank"),
    }