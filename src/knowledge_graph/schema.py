"""Structured extraction schema. Keep labels/relationship types allow-listed."""
from typing import Literal
from pydantic import BaseModel, Field

EntityType = Literal[
    "Bank", "PaymentRail", "RefundRule", "TransactionStatus", "TimeLimit",
    "PaymentNetwork", "DisputeType", "BankingProduct", "RegulatoryBody",
]


class ExtractedEntity(BaseModel):
    name: str = Field(min_length=1, max_length=250)
    entity_type: EntityType
    description: str = ""
    attributes: dict[str, str | int | float | bool] = Field(default_factory=dict)
    evidence: str = Field(min_length=1, description="Verbatim supporting excerpt from the chunk")


class ExtractedRelation(BaseModel):
    source_name: str
    source_type: EntityType
    target_name: str
    target_type: EntityType
    relation: Literal["APPLIES_TO", "HAS_CONDITION", "HAS_TAT", "REQUIRES_STATUS", "GOVERNED_BY", "RELATED_TO"]
    evidence: str


class ChunkKnowledge(BaseModel):
    entities: list[ExtractedEntity] = Field(default_factory=list)
    relations: list[ExtractedRelation] = Field(default_factory=list)
