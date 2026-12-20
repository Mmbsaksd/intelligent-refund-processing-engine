from __future__ import annotations

import pytest
from neo4j.exceptions import ServiceUnavailable

from src.knowledge_graph.schema import ChunkKnowledge, ExtractedRelation
from src.knowledge_graph.store import Neo4jKnowledgeStore
from src.ontology import FIBO_MAPPINGS


def test_verify_connection_explains_unavailable_local_neo4j() -> None:
    original_error = ServiceUnavailable("Unable to retrieve routing information")

    class UnavailableDriver:
        def verify_connectivity(self) -> None:
            raise original_error

    store = Neo4jKnowledgeStore.__new__(Neo4jKnowledgeStore)
    store.driver = UnavailableDriver()

    with pytest.raises(ServiceUnavailable, match="database is running") as error:
        store.verify_connection()

    assert error.value.__cause__ is original_error


class FakeResult:
    def consume(self) -> None:
        pass


class FakeTransaction:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def run(self, query: str, **parameters: object) -> FakeResult:
        self.calls.append((query, parameters))
        return FakeResult()


def test_relation_endpoints_are_created_even_if_not_separately_extracted() -> None:
    transaction = FakeTransaction()
    knowledge = ChunkKnowledge(
        relations=[
            ExtractedRelation(
                source_name="Debit card",
                source_type="PaymentRail",
                target_name="Refund rule",
                target_type="RefundRule",
                relation="APPLIES_TO",
                evidence="Debit card purchases follow this refund rule.",
            )
        ]
    )

    Neo4jKnowledgeStore._write_chunk(
        transaction,
        {
            "chunk_id": "chunk-1",
            "document_id": "document-1",
            "source_name": "policy.pdf",
            "source_path": "policy.pdf",
            "source_type": "pdf",
            "content_hash": "hash",
            "text": "policy text",
            "embedding": [0.0],
            "locator": "page:1",
            "chunk_index": 0,
            "start_index": 0,
        },
        knowledge.model_dump(),
    )

    relation_query, parameters = transaction.calls[-1]
    assert "MERGE (s:BankingEntity" in relation_query
    assert "MERGE (t:BankingEntity" in relation_query
    assert parameters["source_name"] == "Debit card"
    assert parameters["target_name"] == "Refund rule"


def test_entity_attributes_are_encoded_as_a_neo4j_property_string() -> None:
    transaction = FakeTransaction()
    knowledge = ChunkKnowledge(
        entities=[
            {
                "name": "Debit card",
                "entity_type": "PaymentRail",
                "attributes": {"refund_days": 5},
                "evidence": "Refunds for debit cards take five days.",
            }
        ]
    )

    Neo4jKnowledgeStore._write_chunk(
        transaction,
        {
            "chunk_id": "chunk-1",
            "document_id": "document-1",
            "source_name": "policy.pdf",
            "source_path": "policy.pdf",
            "source_type": "pdf",
            "content_hash": "hash",
            "text": "policy text",
            "embedding": [0.0],
            "locator": "page:1",
            "chunk_index": 0,
            "start_index": 0,
        },
        knowledge.model_dump(),
    )

    entity_query, parameters = transaction.calls[1]
    assert "e.attributes_json = $attributes_json" in entity_query
    assert parameters["attributes_json"] == '{"refund_days": 5}'


def test_fibo_mapping_is_written_as_an_alignment_edge() -> None:
    transaction = FakeTransaction()
    knowledge = ChunkKnowledge(
        entities=[
            {
                "name": "Example Bank",
                "entity_type": "Bank",
                "evidence": "Example Bank policy.",
            }
        ]
    )

    Neo4jKnowledgeStore._write_chunk(
        transaction,
        {
            "chunk_id": "chunk-1",
            "document_id": "document-1",
            "source_name": "policy.pdf",
            "source_path": "policy.pdf",
            "source_type": "pdf",
            "content_hash": "hash",
            "text": "policy text",
            "embedding": [0.0],
            "locator": "page:1",
            "chunk_index": 0,
            "start_index": 0,
        },
        knowledge.model_dump(),
        {"Bank": FIBO_MAPPINGS["Bank"]},
    )

    alignment_query, parameters = transaction.calls[-1]
    assert "MERGE (f:FIBOClass {iri: $fibo_iri})" in alignment_query
    assert "ALIGNS_WITH" in alignment_query
    assert parameters["fibo_iri"] == FIBO_MAPPINGS["Bank"].fibo_iri
    assert parameters["mapping_relation"] == "skos:exactMatch"