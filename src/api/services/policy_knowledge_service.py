from pathlib import Path


class PolicyKnowledgeService:
    @staticmethod
    def query(query: str, top_k: int) -> dict:
        from src.retrieval.hybrid_retriever import HybridRetriever

        retriever = HybridRetriever()
        try:
            result = retriever.answer(query, top_k=top_k)
            return {
                "answer": result["answer"],
                "sources": [
                    {
                        key: value
                        for key, value in source.items()
                        if key != "source_path"
                    }
                    for source in result["sources"]
                ],
            }
        finally:
            retriever.close()

    @staticmethod
    def ingest_file(path: Path) -> dict:
        from src.ingestion.pipeline import IngestionPipeline

        pipeline = IngestionPipeline()
        try:
            return pipeline.ingest_file(path)
        finally:
            pipeline.close()
