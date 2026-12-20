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
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    llm_provider: Literal["auto", "openai", "gemini"] = "auto"
    chunk_size: int = Field(default=900, gt=0)
    chunk_overlap: int = Field(default=150, ge=0)
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_device: str = "cpu"
    embedding_dimensions: int = Field(default=384, gt=0)
    retrieval_max_query_length: int = Field(default=2000, gt=0)
    retrieval_default_top_k: int = Field(default=5, gt=0)
    retrieval_max_top_k: int = Field(default=50, gt=0)
    retrieval_rrf_constant: int = Field(default=60, gt=0)
    retrieval_context_char_budget: int = Field(default=12000, gt=0)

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


settings = Settings()