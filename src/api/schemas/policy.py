from typing import Any

from pydantic import BaseModel, Field, field_validator


class PolicyQueryRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=4000)
    top_k: int = Field(default=5, ge=1, le=50)

    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Query cannot be empty.")
        return value.strip()


class PolicyQueryResponse(BaseModel):
    answer: str
    sources: list[dict[str, Any]]
    advisory: bool = True


class PolicyIngestionResponse(BaseModel):
    filename: str
    records: int
    chunks_indexed: int
