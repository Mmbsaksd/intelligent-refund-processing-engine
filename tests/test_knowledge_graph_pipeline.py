from __future__ import annotations

import pytest

from src.knowledge_graph import pipeline as graph_module
from src.knowledge_graph.schema import ChunkKnowledge, ExtractedEntity
from src.ontology import OntologyMapping


class FakeStore:
    embedding_dimensions = 2

    def __init__(self) -> None:
        self.writes: list[
            tuple[dict, list[float], ChunkKnowledge, dict[str, OntologyMapping]]
        ] = []

    def upsert_chunk(
        self,
        chunk: dict,
        embedding: list[float],
        knowledge: ChunkKnowledge,
        ontology_mappings: dict[str, OntologyMapping],
    ) -> None:
        self.writes.append((chunk, embedding, knowledge, ontology_mappings))


class FakeEmbeddings:
    def __init__(self, vectors: list[list[float]]) -> None:
        self.vectors = vectors

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.vectors


class FakeExtractor:
    def extract(self, text: str) -> ChunkKnowledge:
        return ChunkKnowledge()


def test_graph_pipeline_rejects_wrong_embedding_dimensions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        graph_module,
        "get_embeddings",
        lambda: FakeEmbeddings([[0.0, 0.0, 0.0]]),
    )
    monkeypatch.setattr(graph_module, "BankingKnowledgeExtractor", FakeExtractor)
    pipeline = graph_module.KnowledgeGraphPipeline(FakeStore())

    with pytest.raises(ValueError, match="Embedding dimension mismatch"):
        pipeline.process_chunks([{"text": "policy"}])


def test_graph_pipeline_aligns_extracted_types_before_store_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = FakeStore()

    class BankExtractor:
        def extract(self, text: str) -> ChunkKnowledge:
            return ChunkKnowledge(
                entities=[
                    ExtractedEntity(
                        name="Example Bank",
                        entity_type="Bank",
                        evidence=text,
                    )
                ]
            )

    monkeypatch.setattr(
        graph_module,
        "get_embeddings",
        lambda: FakeEmbeddings([[0.0, 0.0]]),
    )
    monkeypatch.setattr(graph_module, "BankingKnowledgeExtractor", BankExtractor)
    pipeline = graph_module.KnowledgeGraphPipeline(store)

    assert pipeline.process_chunks([{"text": "Example Bank policy"}]) == 1

    assert store.writes[0][3]["Bank"].fibo_iri.endswith(
        "/FinancialServicesEntities/Bank"
    )
