from __future__ import annotations

from typing import Any

from src.retrieval.graph_retriever import GraphRetriever


class FakeRecord(dict):
    def data(self) -> dict[str, Any]:
        return dict(self)


class FakeSession:
    def __init__(self) -> None:
        self.query = ""

    def __enter__(self) -> "FakeSession":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def run(self, query: str, **parameters: Any) -> list[FakeRecord]:
        self.query = query
        return [
            FakeRecord(
                chunk_id="chunk-1",
                ontology_alignments=[
                    {
                        "entity": "Example Bank",
                        "entity_type": "Bank",
                        "fibo_iri": "https://spec.edmcouncil.org/fibo/ontology/"
                        "FBC/FunctionalEntities/FinancialServicesEntities/Bank",
                        "mapping_relation": "skos:exactMatch",
                    }
                ],
            )
        ]


class FakeDriver:
    def __init__(self) -> None:
        self.session_instance = FakeSession()

    def session(self, database: str) -> FakeSession:
        return self.session_instance


class FakeStore:
    database = "neo4j"

    def __init__(self) -> None:
        self.driver = FakeDriver()


def test_graph_retriever_returns_fibo_alignment_context() -> None:
    store = FakeStore()

    result = GraphRetriever(store).fetch_context(["chunk-1"])

    assert result["chunk-1"]["ontology_alignments"][0]["mapping_relation"] == (
        "skos:exactMatch"
    )
    assert "ALIGNS_WITH" in store.driver.session_instance.query
