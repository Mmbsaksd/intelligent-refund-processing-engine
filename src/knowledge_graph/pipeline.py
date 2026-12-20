from typing import Protocol

from ..ingestion.embeddings import get_embeddings
from .ontology_mapper import align_knowledge
from .store import Neo4jKnowledgeStore
from .extractor import BankingKnowledgeExtractor


class DocumentEmbedder(Protocol):
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...


class KnowledgeGraphPipeline:
    def __init__(self, store: Neo4jKnowledgeStore | None = None) -> None:
        self.store = store or Neo4jKnowledgeStore()
        self.extractor: BankingKnowledgeExtractor | None = None
        self.embeddings: DocumentEmbedder | None = None

    def process_chunks(self, chunks: list[dict]) -> int:
        if not chunks:
            return 0
        if self.embeddings is None:
            self.embeddings = get_embeddings()
        if self.extractor is None:
            self.extractor = BankingKnowledgeExtractor()

        texts = [chunk["text"] for chunk in chunks]
        vectors = self.embeddings.embed_documents(texts)
        for chunk, vector in zip(chunks, vectors, strict=True):
            if len(vector) != self.store.embedding_dimensions:
                raise ValueError(
                    "Embedding dimension mismatch: expected "
                    f"{self.store.embedding_dimensions}, got {len(vector)}"
                )
            extracted = self.extractor.extract(chunk["text"])
            ontology_mappings = align_knowledge(extracted)
            self.store.upsert_chunk(
                chunk,
                vector,
                extracted,
                ontology_mappings,
            )
        return len(chunks)
