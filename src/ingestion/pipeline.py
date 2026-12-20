from pathlib import Path
from src.graph_settings import settings
from .loaders import SourceRecord, load_file, load_directory
from .chunkers import chunk_records
from ..knowledge_graph.store import Neo4jKnowledgeStore
from ..knowledge_graph.pipeline import KnowledgeGraphPipeline


class IngestionPipeline:
    """End-to-end: file -> normalized records -> chunks -> embeddings/extraction -> Neo4j."""
    def __init__(self) -> None:
        self.store = Neo4jKnowledgeStore()
        self.graph_pipeline = KnowledgeGraphPipeline(self.store)

    def ingest_file(self, path: str | Path) -> dict:
        records = load_file(path)
        count = self._ingest_records(records, str(path))
        return {"file": str(path), "records": len(records), "chunks_indexed": count}

    def ingest_directory(self, path: str | Path) -> dict:
        records = load_directory(path)
        count = self._ingest_records(records, str(path))
        return {"directory": str(path), "records": len(records), "chunks_indexed": count}

    def _ingest_records(self, records: list[SourceRecord], source: str) -> int:
        if not records:
            raise ValueError(f"No supported, text-bearing documents found in {source}")
        settings.validate_llm_credentials()
        settings.validate_embedding_config()
        chunks = chunk_records(records, settings.chunk_size, settings.chunk_overlap)
        if not chunks:
            raise ValueError(f"No text chunks were produced from {source}")
        self.store.verify_connection()
        self.store.ensure_schema()
        return self.graph_pipeline.process_chunks(chunks)

    def close(self) -> None:
        self.store.close()
