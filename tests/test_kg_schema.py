import pytest
from pydantic import ValidationError

from src.knowledge_graph.schema import (
    ChunkKnowledge,
    ExtractedEntity,
    ExtractedRelation,
)


def test_chunk_knowledge_accepts_valid_entities_and_relations():
    knowledge = ChunkKnowledge(
        entities=[
            ExtractedEntity(
                name="Acme Bank",
                entity_type="Bank",
                description="Issuing bank",
                attributes={"tier": 1},
                evidence="Acme Bank processes refunds within 15 days.",
            ),
            ExtractedEntity(
                name="15 calendar days",
                entity_type="TimeLimit",
                evidence="within 15 calendar days",
            ),
        ],
        relations=[
            ExtractedRelation(
                source_name="Acme Bank",
                source_type="Bank",
                target_name="15 calendar days",
                target_type="TimeLimit",
                relation="HAS_TAT",
                evidence="Acme Bank processes refunds within 15 calendar days.",
            )
        ],
    )
    assert len(knowledge.entities) == 2
    assert knowledge.relations[0].relation == "HAS_TAT"


def test_extracted_entity_rejects_unknown_type_and_empty_evidence():
    with pytest.raises(ValidationError):
        ExtractedEntity(
            name="Unknown",
            entity_type="UnlistedType",  # type: ignore[arg-type]
            evidence="excerpt",
        )
    with pytest.raises(ValidationError):
        ExtractedEntity(
            name="Bank",
            entity_type="Bank",
            evidence="",
        )
