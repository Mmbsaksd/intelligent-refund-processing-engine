from __future__ import annotations

from typing import Any

from src.retrieval.hybrid_retriever import HybridRetriever


class FakeRecord(dict):
    def data(self) -> dict:
        return dict(self)


class FakeSession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __enter__(self) -> "FakeSession":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def run(self, cypher: str, **parameters: Any) -> list[FakeRecord]:
        self.calls.append((cypher, parameters))
        if "db.index.vector.queryNodes" in cypher:
            return [
                FakeRecord(chunk_id="chunk-1", score=0.1),
                FakeRecord(chunk_id="chunk-2", score=0.99),
            ]
        if "db.index.fulltext.queryNodes" in cypher:
            return [FakeRecord(chunk_id="chunk-1", score=0.2)]
        return [
            FakeRecord(
                chunk_id=chunk_id,
                text=f"Refund policy evidence for {chunk_id}.",
                locator="page:2",
                chunk_index=1,
                source_name="refund-policy.pdf",
                source_path="data/policies/refund-policy.pdf",
                entities=[
                    {
                        "name": "Debit card",
                        "entity_type": "PaymentRail",
                        "description": "",
                        "attributes_json": "{}",
                        "evidence": "Debit card refunds",
                    }
                ],
                relations=[],
            )
            for chunk_id in parameters["chunk_ids"]
        ]


class FakeDriver:
    def __init__(self) -> None:
        self.session_instance = FakeSession()

    def session(self, database: str) -> FakeSession:
        return self.session_instance


class FakeStore:
    embedding_dimensions = 3
    database = "neo4j"

    def __init__(self) -> None:
        self.driver = FakeDriver()
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeEmbeddings:
    def embed_query(self, query: str) -> list[float]:
        return [0.0, 0.0, 0.0]


class FakeAnswerModel:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def invoke(self, messages: list[tuple[str, str]]) -> Any:
        self.messages = messages
        return type("Response", (), {"content": "Refund timing is stated in [S1]."})()


def test_answer_combines_neo4j_search_and_graph_context() -> None:
    store = FakeStore()
    answer_model = FakeAnswerModel()
    retriever = HybridRetriever(
        store=store,
        embeddings=FakeEmbeddings(),
        answer_model=answer_model,
    )

    result = retriever.answer("How long do debit card refunds take?", top_k=2)

    assert result["answer"] == "Refund timing is stated in [S1]."
    assert result["sources"][0]["chunk_id"] == "chunk-1"
    assert result["sources"][0]["entities"][0]["name"] == "Debit card"
    assert len(store.driver.session_instance.calls) == 3
    fulltext_call = store.driver.session_instance.calls[1]
    assert fulltext_call[1]["fulltext_query"] == (
        '"How" OR "long" OR "do" OR "debit" OR "card" OR "refunds" OR "take"'
    )
    assert "Refund policy evidence for chunk-1" in answer_model.messages[1][1]
    assert "location: page:2" in answer_model.messages[1][1]


def test_empty_query_is_rejected() -> None:
    retriever = HybridRetriever(
        store=FakeStore(),
        embeddings=FakeEmbeddings(),
        answer_model=FakeAnswerModel(),
    )

    try:
        retriever.retrieve("   ")
    except ValueError as error:
        assert "Query cannot be empty" in str(error)
    else:
        raise AssertionError("Expected empty query to be rejected")
