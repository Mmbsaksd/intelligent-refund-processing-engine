from pathlib import Path
from typing import Any

from src.retrieval.pipeline import RetrievalPipeline
from src.retrieval.schemas import RetrievalRequest, RetrievalStatus


class PolicyKnowledgeService:
    @staticmethod
    def query(
        query: str,
        top_k: int,
        authorization_context: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        pipeline = RetrievalPipeline()
        try:
            response = pipeline.execute(
                RetrievalRequest(
                    query=query,
                    top_k=top_k,
                    authorization_context=authorization_context,
                )
            )
            if response.status in {
                RetrievalStatus.RETRIEVAL_FAILURE,
                RetrievalStatus.GENERATION_FAILURE,
                RetrievalStatus.OUTPUT_VALIDATION_FAILED,
            }:
                raise RuntimeError(
                    f"Policy retrieval failed with status {response.status.value}"
                )
            return {
                "status": response.status.value,
                "answer": response.answer,
                "sources": [
                    {
                        key: value
                        for key, value in source.items() if key != "source_path"
                    }
                    for source in response.sources
                ],
                "retrieval_mode": getattr(response, "retrieval_mode", "hybrid"),
                "partial_retrieval": bool(getattr(response, "partial_retrieval", False)),
                "diagnostics": dict(getattr(response, "diagnostics", {}) or {}),
            }
        finally:
            pipeline.close()

    @staticmethod
    def query_multimodal(
        query: str,
        image_bytes: bytes | None,
        image_mime_type: str | None,
        top_k: int,
        authorization_context: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        pipeline = RetrievalPipeline()
        try:
            if image_bytes is not None and image_mime_type:
                response = pipeline.execute_multimodal(
                    query=query,
                    image_bytes=image_bytes,
                    image_mime_type=image_mime_type,
                    top_k=top_k,
                    authorization_context=authorization_context,
                )
            else:
                response = pipeline.execute(
                    RetrievalRequest(
                        query=query,
                        top_k=top_k,
                        authorization_context=authorization_context,
                    )
                )
            if response.status in {
                RetrievalStatus.RETRIEVAL_FAILURE,
                RetrievalStatus.GENERATION_FAILURE,
                RetrievalStatus.OUTPUT_VALIDATION_FAILED,
            }:
                raise RuntimeError(
                    f"Policy retrieval failed with status {response.status.value}"
                )
            return {
                "status": response.status.value,
                "answer": response.answer,
                "sources": [
                    {
                        key: value
                        for key, value in source.items()
                        if key != "source_path"
                    }
                    for source in response.sources
                ],
                "retrieval_mode": getattr(response, "retrieval_mode", "hybrid"),
                "partial_retrieval": bool(getattr(response, "partial_retrieval", False)),
                "diagnostics": dict(getattr(response, "diagnostics", {}) or {}),
            }
        finally:
            pipeline.close()

    @staticmethod
    def ingest_file(path: Path) -> dict[str, Any]:
        from src.ingestion.pipeline import IngestionPipeline

        pipeline = IngestionPipeline()
        try:
            return pipeline.ingest_file(path)
        finally:
            pipeline.close()

    @staticmethod
    def inspect_graph_schema() -> dict[str, Any]:
        from src.knowledge_graph.store import Neo4jKnowledgeStore

        store = Neo4jKnowledgeStore()
        try:
            store.verify_connection()
            return store.inspect_schema()
        finally:
            store.close()
