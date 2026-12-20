from pathlib import Path

from src.retrieval.pipeline import RetrievalPipeline
from src.retrieval.schemas import RetrievalRequest, RetrievalStatus


class PolicyKnowledgeService:
    @staticmethod
    def query(
        query: str,
        top_k: int,
        authorization_context: dict[str, str] | None = None,
    ) -> dict:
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
            }
        finally:
            pipeline.close()

    @staticmethod
    def ingest_file(path: Path) -> dict:
        from src.ingestion.pipeline import IngestionPipeline

        pipeline = IngestionPipeline()
        try:
            return pipeline.ingest_file(path)
        finally:
            pipeline.close()
