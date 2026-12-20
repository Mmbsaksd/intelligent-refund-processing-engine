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