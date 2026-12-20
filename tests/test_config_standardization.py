from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

_API_DIR = str(Path(__file__).resolve().parents[1] / "src" / "api")
if _API_DIR not in sys.path:
    sys.path.insert(0, _API_DIR)

from backend_config import Settings as BackendSettings
from services.evidence_service import EvidenceService
from src.graph_settings import Settings as GraphSettings
from src.retrieval.graph_retriever import GraphRetriever, build_graph_context_query


def test_graph_settings_defaults_and_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    defaults = GraphSettings(_env_file=None)
    assert defaults.embedding_provider == "huggingface"
    assert defaults.embedding_dimensions == 384
    assert defaults.embedding_batch_size == 32
    assert defaults.openai_timeout_seconds == 30.0
    assert defaults.openai_max_retries == 3
    assert defaults.openai_retry_base_delay_seconds == 0.5
    assert defaults.retrieval_rrf_constant == 60
    assert defaults.retrieval_fulltext_max_terms == 32
    assert defaults.graph_traversal_depth == 1
    assert defaults.graph_max_entities_per_chunk == 25
    assert defaults.graph_max_relations_per_chunk == 40
    assert defaults.graph_max_alignments_per_chunk == 15

    monkeypatch.setenv("EMBEDDING_BATCH_SIZE", "64")
    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", "45")
    monkeypatch.setenv("OPENAI_MAX_RETRIES", "5")
    monkeypatch.setenv("RETRIEVAL_VECTOR_TOP_K", "8")
    monkeypatch.setenv("RETRIEVAL_KEYWORD_TOP_K", "12")
    monkeypatch.setenv("GRAPH_TRAVERSAL_DEPTH", "2")
    monkeypatch.setenv("GRAPH_MAX_RELATIONS_PER_CHUNK", "60")
    overridden = GraphSettings(_env_file=None)
    assert overridden.embedding_batch_size == 64
    assert overridden.openai_timeout_seconds == 45.0
    assert overridden.openai_max_retries == 5
    assert overridden.retrieval_vector_top_k == 8
    assert overridden.retrieval_keyword_top_k == 12
    assert overridden.graph_traversal_depth == 2
    assert overridden.graph_max_relations_per_chunk == 60


def test_graph_settings_reject_invalid_values() -> None:
    with pytest.raises(ValidationError):
        GraphSettings(_env_file=None, chunk_size=500, chunk_overlap=500)
    with pytest.raises(ValidationError):
        GraphSettings(_env_file=None, embedding_batch_size=0)
    with pytest.raises(ValidationError):
        GraphSettings(_env_file=None, graph_traversal_depth=0)
    with pytest.raises(ValidationError):
        GraphSettings(_env_file=None, graph_traversal_depth=4)
    with pytest.raises(ValidationError):
        GraphSettings(_env_file=None, retrieval_vector_top_k=100, retrieval_max_top_k=50)
    with pytest.raises(ValidationError):
        GraphSettings(_env_file=None, retrieval_keyword_top_k=100, retrieval_max_top_k=50)


def test_embedding_dimension_mismatch_fails_safely() -> None:
    with pytest.raises(ValueError, match="dimension mismatch"):
        GraphSettings(
            _env_file=None,
            embedding_provider="openai",
            openai_api_key="test-key",
            embedding_dimensions=384,
            openai_embedding_dimensions=1536,
        ).validate_embedding_config()


def test_graph_retriever_respects_bounded_depth_and_caps() -> None:
    q1 = build_graph_context_query(1)
    assert "APPLIES_TO|HAS_CONDITION|HAS_TAT|REQUIRES_STATUS|GOVERNED_BY|RELATED_TO" in q1
    assert "[0..$max_relations]" in q1

    q2 = build_graph_context_query(2)
    assert "*1..2" in q2

    with pytest.raises(ValueError, match="between 1 and 3"):
        build_graph_context_query(4)

    class _FakeSession:
        def __init__(self):
            self.captured = {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def run(self, query, **params):
            self.captured = params
            return []

    class _FakeDriver:
        def __init__(self):
            self.session_obj = _FakeSession()

        def session(self, database=None):
            return self.session_obj

    class _FakeStore:
        database = "neo4j"
        driver = _FakeDriver()

    store = _FakeStore()
    retriever = GraphRetriever(
        store,
        max_entities=10,
        max_relations=15,
        max_alignments=5,
        traversal_depth=2,
    )
    retriever.fetch_context(["chk-1"])
    assert store.driver.session_obj.captured["max_entities"] == 10
    assert store.driver.session_obj.captured["max_relations"] == 15
    assert store.driver.session_obj.captured["max_alignments"] == 5


def test_backend_settings_defaults_overrides_and_prod_security(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    defaults = BackendSettings(_env_file=None)
    assert defaults.SQLITE_BUSY_TIMEOUT_MS == 5000
    assert defaults.MAX_POLICY_UPLOAD_MB == 25
    assert defaults.MAX_EVIDENCE_UPLOAD_MB == 10
    assert defaults.ACCESS_TOKEN_EXPIRE_MINUTES == 480
    assert defaults.FRAUD_RISK_THRESHOLD == 0.7

    monkeypatch.setenv("SQLITE_BUSY_TIMEOUT_MS", "8000")
    monkeypatch.setenv("MAX_POLICY_UPLOAD_MB", "40")
    monkeypatch.setenv("MAX_EVIDENCE_UPLOAD_MB", "5")
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "120")
    monkeypatch.setenv("FRAUD_RISK_THRESHOLD", "0.85")
    overridden = BackendSettings(_env_file=None)
    assert overridden.SQLITE_BUSY_TIMEOUT_MS == 8000
    assert overridden.MAX_POLICY_UPLOAD_MB == 40
    assert overridden.MAX_EVIDENCE_UPLOAD_MB == 5
    assert overridden.ACCESS_TOKEN_EXPIRE_MINUTES == 120
    assert overridden.FRAUD_RISK_THRESHOLD == 0.85

    with pytest.raises(ValidationError):
        BackendSettings(_env_file=None, SQLITE_BUSY_TIMEOUT_MS=10)
    with pytest.raises(ValidationError):
        BackendSettings(_env_file=None, MAX_POLICY_UPLOAD_MB=0)
    with pytest.raises(ValidationError):
        BackendSettings(_env_file=None, MAX_EVIDENCE_UPLOAD_MB=0)
    with pytest.raises(ValidationError):
        BackendSettings(_env_file=None, ACCESS_TOKEN_EXPIRE_MINUTES=0)

    with pytest.raises(RuntimeError, match="BACKEND_CORS_ORIGINS"):
        BackendSettings(
            _env_file=None,
            APP_ENV="production",
            JWT_SECRET="x" * 40,
            SEED_DEMO_DATA=False,
            BACKEND_CORS_ORIGINS="*",
        ).validate_runtime_security()


def test_evidence_upload_size_uses_configured_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    import services.evidence_service as ev_mod

    monkeypatch.setattr(ev_mod.settings, "MAX_EVIDENCE_UPLOAD_MB", 1)
    monkeypatch.setattr(
        ev_mod.PaymentService,
        "get_payment_details",
        staticmethod(lambda payment_id: object()),
    )
    oversized = b"%PDF-" + b"0" * (1024 * 1024 + 10)
    result = EvidenceService.store_and_verify("PAY-1", "big.pdf", oversized)
    assert result["verified"] is False
    assert "1 MB" in result["reason"]
