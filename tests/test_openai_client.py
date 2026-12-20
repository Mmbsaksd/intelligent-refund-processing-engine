from __future__ import annotations

import types
import httpx
import pytest
from openai import APITimeoutError, RateLimitError

from src.graph_settings import Settings, settings
from src.llm import (
    IncompleteResponseError,
    ModelRefusalError,
    build_openai_chat_model,
    build_openai_embeddings,
    extract_text_response,
    invoke_with_retry,
)
from src.retrieval.pipeline import RetrievalPipeline
from src.retrieval.schemas import RetrievalRequest, RetrievalStatus


def test_build_openai_clients_require_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "openai_api_key", None)
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        build_openai_chat_model()
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        build_openai_embeddings()


def test_invoke_with_retry_handles_transient_rate_limit_and_timeout() -> None:
    req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    resp = httpx.Response(429, request=req)
    attempts = {"count": 0}
    waits: list[float] = []

    def flaky():
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RateLimitError("rate limited", response=resp, body=None)
        if attempts["count"] == 2:
            raise APITimeoutError(request=req)
        return "ok"

    result = invoke_with_retry(
        flaky,
        operation="test_op",
        max_retries=3,
        base_delay=0.1,
        sleep_fn=waits.append,
    )
    assert result == "ok"
    assert attempts["count"] == 3
    assert len(waits) == 2
    assert waits[1] >= waits[0]


def test_invoke_with_retry_does_not_retry_non_transient_errors() -> None:
    attempts = {"count": 0}

    def bad():
        attempts["count"] += 1
        raise ValueError("bad request schema")

    with pytest.raises(ValueError, match="bad request"):
        invoke_with_retry(bad, operation="test_op", max_retries=3, sleep_fn=lambda _: None)
    assert attempts["count"] == 1


def test_extract_text_response_catches_refusal_and_truncation() -> None:
    refused = types.SimpleNamespace(
        content="",
        additional_kwargs={"refusal": "cannot comply"},
        response_metadata={"finish_reason": "stop"},
    )
    with pytest.raises(ModelRefusalError):
        extract_text_response(refused)

    filtered = types.SimpleNamespace(
        content="partial",
        additional_kwargs={},
        response_metadata={"finish_reason": "content_filter"},
    )
    with pytest.raises(ModelRefusalError):
        extract_text_response(filtered)

    truncated = types.SimpleNamespace(
        content="cut off",
        additional_kwargs={},
        response_metadata={"finish_reason": "length"},
    )
    with pytest.raises(IncompleteResponseError):
        extract_text_response(truncated)

    ok = types.SimpleNamespace(
        content="Valid policy answer [S1].",
        additional_kwargs={},
        response_metadata={"finish_reason": "stop"},
    )
    assert extract_text_response(ok) == "Valid policy answer [S1]."


def test_embedding_config_guards_against_silent_dimension_mismatch() -> None:
    with pytest.raises(ValueError, match="dimension mismatch"):
        Settings(
            embedding_provider="openai",
            openai_api_key="test-key",
            embedding_dimensions=384,
            openai_embedding_dimensions=1536,
        ).validate_embedding_config()

    ok_openai = Settings(
        embedding_provider="openai",
        openai_api_key="test-key",
        embedding_dimensions=1536,
        openai_embedding_dimensions=1536,
    ).validate_embedding_config()
    assert ok_openai == {
        "provider": "openai",
        "model": "text-embedding-3-small",
        "dimensions": 1536,
    }


def test_llm_config_summary_never_exposes_keys() -> None:
    s = Settings(openai_api_key="sk-secret-value-123", gemini_api_key="gem-secret-456")
    summary = s.llm_config_summary()
    raw = str(summary)
    assert "sk-secret" not in raw
    assert "gem-secret" not in raw
    assert summary["openai_key_configured"] is True


def test_pipeline_returns_generation_failure_on_model_refusal() -> None:
    class _FakeRetriever:
        def retrieve_with_diagnostics(self, query, top_k=5):
            return {
                "sources": [
                    {
                        "chunk_id": "c-1",
                        "text": "Policy text about refunds.",
                        "source_name": "policy.pdf",
                        "locator": "page:1",
                    }
                ],
                "diagnostics": {"mode": "hybrid", "partial_retrieval": False},
            }

        def close(self):
            pass

    class _RefusingModel:
        def invoke(self, messages):
            return types.SimpleNamespace(
                content="",
                additional_kwargs={"refusal": "Policy blocked"},
                response_metadata={"finish_reason": "stop"},
            )

    pipeline = RetrievalPipeline(retriever=_FakeRetriever(), answer_model=_RefusingModel())
    resp = pipeline.execute(RetrievalRequest(query="What does the policy say about refunds?"))
    assert resp.status == RetrievalStatus.GENERATION_FAILURE
    assert resp.error is not None
