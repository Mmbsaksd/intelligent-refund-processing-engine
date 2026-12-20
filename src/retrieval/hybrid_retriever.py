from __future__ import annotations

import re
from typing import Any

from ..ingestion.embeddings import get_embeddings
from ..knowledge_graph.store import Neo4jKnowledgeStore
from .answerer import RefundAnswerModel
from .context_builder import format_source
from .graph_retriever import GraphRetriever

VECTOR_SEARCH_QUERY = """
CALL db.index.vector.queryNodes('chunk_embedding', $limit, $embedding)
YIELD node, score
RETURN node.chunk_id AS chunk_id, score
"""

FULLTEXT_SEARCH_QUERY = """
CALL db.index.fulltext.queryNodes(
    'chunk_text',
    $fulltext_query,
    {limit: $limit}
)
YIELD node, score
RETURN node.chunk_id AS chunk_id, score
"""

RRF_CONSTANT = 60
MAX_TOP_K = 50

ANSWER_SYSTEM_PROMPT = """You answer refund questions using only the supplied policy
evidence. Do not invent refund eligibility, amounts, timelines, or rules. If the
evidence does not answer the question, say so. Cite every material claim using
the source labels such as [S1]."""


class HybridRetriever:
    def __init__(
        self,
        store: Neo4jKnowledgeStore | None = None,
        embeddings: Any | None = None,
        answer_model: Any | None = None,
        rrf_constant: int = RRF_CONSTANT,
    ) -> None:
        self._owns_store = store is None
        self.store = store or Neo4jKnowledgeStore()
        self.embeddings = embeddings or get_embeddings()
        self.graph_retriever = GraphRetriever(self.store)
        self.answer_model = answer_model
        self.rrf_constant = rrf_constant

    def retrieve(self, query: str, top_k: int = 5) -> list[dict]:
        if not query.strip():
            raise ValueError("Query cannot be empty.")
        if not 1 <= top_k <= MAX_TOP_K:
            raise ValueError(f"top_k must be between 1 and {MAX_TOP_K}.")

        embedding = self.embeddings.embed_query(query)
        if len(embedding) != self.store.embedding_dimensions:
            raise ValueError(
                "Embedding dimension mismatch: expected "
                f"{self.store.embedding_dimensions}, got {len(embedding)}"
            )

        vector_rows = self._run_query(
            VECTOR_SEARCH_QUERY,
            limit=top_k,
            embedding=embedding,
        )
        terms = re.findall(r"[\w]+", query, flags=re.UNICODE)
        fulltext_rows = []
        if terms:
            fulltext_query = " OR ".join(f'"{term}"' for term in terms)
            fulltext_rows = self._run_query(
                FULLTEXT_SEARCH_QUERY,
                limit=top_k,
                fulltext_query=fulltext_query,
            )

        fused: dict[str, dict] = {}
        self._add_ranked_results(
            fused,
            vector_rows,
            "vector_score",
            self.rrf_constant,
        )
        self._add_ranked_results(
            fused,
            fulltext_rows,
            "fulltext_score",
            self.rrf_constant,
        )
        ranked = sorted(
            fused.values(),
            key=lambda result: result["score"],
            reverse=True,
        )[:top_k]

        graph_context = self.graph_retriever.fetch_context(
            [result["chunk_id"] for result in ranked]
        )
        return [
            {**graph_context[result["chunk_id"]], **result}
            for result in ranked
            if result["chunk_id"] in graph_context
        ]

    def answer(self, query: str, top_k: int = 5) -> dict:
        sources = self.retrieve(query, top_k)
        if not sources:
            return {
                "answer": "I couldn't find relevant refund policy evidence in the indexed documents.",
                "sources": [],
            }

        if self.answer_model is None:
            self.answer_model = RefundAnswerModel()

        context = "\n\n".join(
            self._format_source(index, source)
            for index, source in enumerate(sources, start=1)
        )
        response = self.answer_model.invoke([
            ("system", ANSWER_SYSTEM_PROMPT),
            (
                "human",
                f"Question: {query}\n\nPolicy evidence:\n{context}",
            ),
        ])
        content = getattr(response, "content", response)
        if not isinstance(content, str):
            content = "\n".join(
                part.get("text", str(part)) if isinstance(part, dict) else str(part)
                for part in content
            )
        return {"answer": content, "sources": sources}

    def close(self) -> None:
        if self._owns_store:
            self.store.close()

    def _run_query(self, query: str, **parameters: Any) -> list[dict]:
        with self.store.driver.session(database=self.store.database) as session:
            return [record.data() for record in session.run(query, **parameters)]

    @staticmethod
    def _add_ranked_results(
        fused: dict[str, dict],
        rows: list[dict],
        score_name: str,
        rrf_constant: int = RRF_CONSTANT,
    ) -> None:
        for rank, row in enumerate(rows, start=1):
            chunk_id = row["chunk_id"]
            result = fused.setdefault(
                chunk_id,
                {"chunk_id": chunk_id, "score": 0.0},
            )
            result["score"] += 1 / (rrf_constant + rank)
            result[score_name] = row["score"]

    @staticmethod
    def _format_source(index: int, source: dict) -> str:
        entities = ", ".join(
            f"{entity['name']} ({entity['entity_type']})"
            for entity in source.get("entities", [])
        )
        relations = "; ".join(
            f"{relation['source']} {relation['relation']} {relation['target']}"
            for relation in source.get("relations", [])
        )
        return format_source(index, source)