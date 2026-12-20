from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document

from src.ingestion import pipeline as ingestion_module
from src.knowledge_graph import pipeline as graph_module
from src.knowledge_graph.schema import ChunkKnowledge
from src.ontology import OntologyMapping


class FakeStore:
    embedding_dimensions = 384

    def __init__(self) -> None:
        self.verified = False
        self.schema_created = False
        self.writes: list[
            tuple[dict, list[float], ChunkKnowledge, dict[str, OntologyMapping]]
        ] = []
        self.closed = False

    def verify_connection(self) -> None:
        self.verified = True

    def ensure_schema(self) -> None:
        self.schema_created = True

    def upsert_chunk(
        self,
        chunk: dict,
        embedding: list[float],
        knowledge: ChunkKnowledge,
        ontology_mappings: dict[str, OntologyMapping],
    ) -> None:
        self.writes.append((chunk, embedding, knowledge, ontology_mappings))

    def close(self) -> None:
        self.closed = True


class FakeEmbeddings:
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[0.0] * 384 for _ in texts]


class FakeExtractor:
    def extract(self, text: str) -> ChunkKnowledge:
        return ChunkKnowledge()


def _write_policy(path: Path) -> None:
    document = Document()
    document.add_paragraph(
        "Refunds for debit card purchases are completed within five business days."
    )
    document.save(path)


def test_directory_ingestion_runs_through_graph_pipeline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy_path = tmp_path / "policy.docx"
    _write_policy(policy_path)
    store = FakeStore()

    monkeypatch.setattr(ingestion_module, "Neo4jKnowledgeStore", lambda: store)
    monkeypatch.setattr(ingestion_module.settings, "openai_api_key", "test-key")
    monkeypatch.setattr(graph_module, "get_embeddings", lambda: FakeEmbeddings())
    monkeypatch.setattr(graph_module, "BankingKnowledgeExtractor", FakeExtractor)

    pipeline = ingestion_module.IngestionPipeline()
    result = pipeline.ingest_directory(tmp_path)
    pipeline.close()

    assert result == {
        "directory": str(tmp_path),
        "records": 1,
        "chunks_indexed": 1,
    }
    assert store.verified
    assert store.schema_created
    assert store.closed
    assert len(store.writes) == 1
    assert store.writes[0][0]["source_name"] == "policy.docx"
    assert "Refunds for debit card purchases" in store.writes[0][0]["text"]


def test_empty_directory_fails_before_connecting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = FakeStore()
    monkeypatch.setattr(ingestion_module, "Neo4jKnowledgeStore", lambda: store)

    pipeline = ingestion_module.IngestionPipeline()
    with pytest.raises(ValueError, match="No supported, text-bearing documents"):
        pipeline.ingest_directory(tmp_path)

    assert not store.verified
    assert not store.schema_created


def test_missing_provider_keys_fails_before_connecting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_policy(tmp_path / "policy.docx")
    store = FakeStore()
    monkeypatch.setattr(ingestion_module, "Neo4jKnowledgeStore", lambda: store)
    monkeypatch.setattr(ingestion_module.settings, "llm_provider", "auto")
    monkeypatch.setattr(ingestion_module.settings, "openai_api_key", None)
    monkeypatch.setattr(ingestion_module.settings, "gemini_api_key", None)

    pipeline = ingestion_module.IngestionPipeline()
    with pytest.raises(ValueError, match="OPENAI_API_KEY or GEMINI_API_KEY"):
        pipeline.ingest_directory(tmp_path)

    assert not store.verified
    assert not store.schema_created


def test_chunk_ids_differ_for_identical_text_from_different_pages() -> None:
    from src.ingestion.chunkers import chunk_records
    from src.ingestion.loaders import SourceRecord

    records = [
        SourceRecord(
            text="Same policy text",
            source_path="policy.pdf",
            source_name="policy.pdf",
            source_type="pdf",
            locator=f"page:{page}",
            content_hash="same-content",
            document_id="same-document",
        )
        for page in (1, 2)
    ]

    chunks = chunk_records(records)

    assert len(chunks) == 2
    assert chunks[0]["chunk_id"] != chunks[1]["chunk_id"]
