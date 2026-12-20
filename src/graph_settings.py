from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_username: str = "neo4j"
    neo4j_password: str | None = None
    neo4j_database: str = "neo4j"

    # LLM configuration (OpenAI standardized default; Gemini kept as optional fallback)
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    openai_timeout_seconds: float = Field(default=30.0, gt=0)
    openai_max_retries: int = Field(default=3, ge=0, le=10)
    openai_retry_base_delay_seconds: float = Field(default=0.5, gt=0)
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    llm_provider: Literal["auto", "openai", "gemini"] = "auto"

    # Chunking
    chunk_size: int = Field(default=900, gt=0)
    chunk_overlap: int = Field(default=150, ge=0)

    # Embeddings configuration (preserves working MiniLM 384-dim default; supports future OpenAI migration)
    embedding_provider: Literal["huggingface", "openai"] = "huggingface"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_device: str = "cpu"
    embedding_dimensions: int = Field(default=384, gt=0)
    embedding_batch_size: int = Field(default=32, ge=1, le=512)
    openai_embedding_model: str = "text-embedding-3-small"
    openai_embedding_dimensions: int = Field(default=1536, gt=0)

    # Retrieval tuning
    retrieval_max_query_length: int = Field(default=2000, gt=0)
    retrieval_default_top_k: int = Field(default=5, gt=0)
    retrieval_max_top_k: int = Field(default=50, gt=0)
    retrieval_vector_top_k: int | None = Field(default=None, gt=0)
    retrieval_keyword_top_k: int | None = Field(default=None, gt=0)
    retrieval_fulltext_max_terms: int = Field(default=32, ge=1, le=128)
    retrieval_rrf_constant: int = Field(default=60, gt=0)
    retrieval_context_char_budget: int = Field(default=12000, gt=0)

    # Bounded graph traversal limits
    graph_traversal_depth: int = Field(default=1, ge=1, le=3)
    graph_max_entities_per_chunk: int = Field(default=25, ge=1, le=200)
    graph_max_relations_per_chunk: int = Field(default=40, ge=1, le=500)
    graph_max_alignments_per_chunk: int = Field(default=15, ge=1, le=100)

    @model_validator(mode="after")
    def validate_chunk_overlap(self) -> "Settings":
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        return self

    @model_validator(mode="after")
    def validate_retrieval_top_k(self) -> "Settings":
        if self.retrieval_default_top_k > self.retrieval_max_top_k:
            raise ValueError(
                "retrieval_default_top_k must not exceed retrieval_max_top_k"
            )
        if (
            self.retrieval_vector_top_k is not None
            and self.retrieval_vector_top_k > self.retrieval_max_top_k
        ):
            raise ValueError(
                "retrieval_vector_top_k must not exceed retrieval_max_top_k"
            )
        if (
            self.retrieval_keyword_top_k is not None
            and self.retrieval_keyword_top_k > self.retrieval_max_top_k
        ):
            raise ValueError(
                "retrieval_keyword_top_k must not exceed retrieval_max_top_k"
            )
        return self

    def validate_llm_credentials(self) -> str:
        if self.llm_provider == "auto":
            if self.openai_api_key:
                return "openai"
            if self.gemini_api_key:
                return "gemini"
            raise ValueError(
                "Set OPENAI_API_KEY or GEMINI_API_KEY for knowledge-graph extraction."
            )

        api_key = (
            self.openai_api_key
            if self.llm_provider == "openai"
            else self.gemini_api_key
        )
        if not api_key:
            raise ValueError(
                f"LLM_PROVIDER={self.llm_provider} requires "
                f"{self.llm_provider.upper()}_API_KEY."
            )
        return self.llm_provider

    def validate_embedding_config(self) -> dict[str, object]:
        """Validate active embedding provider/model/dimensions without mixing configs."""
        if self.embedding_provider == "openai":
            if not self.openai_api_key:
                raise ValueError(
                    "EMBEDDING_PROVIDER=openai requires OPENAI_API_KEY."
                )
            if self.embedding_dimensions != self.openai_embedding_dimensions:
                raise ValueError(
                    "Embedding dimension mismatch: EMBEDDING_DIMENSIONS="
                    f"{self.embedding_dimensions} does not match "
                    f"OPENAI_EMBEDDING_DIMENSIONS={self.openai_embedding_dimensions}. "
                    "Do not switch embedding models without running the full re-embed migration."
                )
            return {
                "provider": "openai",
                "model": self.openai_embedding_model,
                "dimensions": self.openai_embedding_dimensions,
            }
        return {
            "provider": "huggingface",
            "model": self.embedding_model,
            "dimensions": self.embedding_dimensions,
        }

    def llm_config_summary(self) -> dict[str, object]:
        """Redacted configuration summary safe for logs and readiness endpoints."""
        active_provider = None
        try:
            active_provider = self.validate_llm_credentials()
        except ValueError:
            active_provider = None
        return {
            "active_provider": active_provider,
            "llm_provider_setting": self.llm_provider,
            "openai_model": self.openai_model,
            "openai_timeout_seconds": self.openai_timeout_seconds,
            "openai_max_retries": self.openai_max_retries,
            "openai_key_configured": bool(self.openai_api_key),
            "gemini_key_configured": bool(self.gemini_api_key),
            "embedding_provider": self.embedding_provider,
            "embedding_model": (
                self.openai_embedding_model
                if self.embedding_provider == "openai"
                else self.embedding_model
            ),
            "embedding_dimensions": self.embedding_dimensions,
            "embedding_batch_size": self.embedding_batch_size,
            "graph_traversal_depth": self.graph_traversal_depth,
            "graph_max_entities_per_chunk": self.graph_max_entities_per_chunk,
            "graph_max_relations_per_chunk": self.graph_max_relations_per_chunk,
            "graph_max_alignments_per_chunk": self.graph_max_alignments_per_chunk,
        }


settings = Settings()
