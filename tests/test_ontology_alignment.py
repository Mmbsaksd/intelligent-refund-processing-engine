from src.knowledge_graph.schema import (
    ChunkKnowledge,
    ExtractedEntity,
    ExtractedRelation,
)
from src.ontology import FIBO_MAPPINGS, align_knowledge


def test_alignment_maps_only_reviewed_fibo_concepts() -> None:
    knowledge = ChunkKnowledge(
        entities=[
            ExtractedEntity(
                name="Example Bank",
                entity_type="Bank",
                evidence="Example Bank is the issuing bank.",
            ),
            ExtractedEntity(
                name="Refund rule",
                entity_type="RefundRule",
                evidence="Refunds are allowed within thirty days.",
            ),
        ]
    )

    mappings = align_knowledge(knowledge)

    assert mappings == {"Bank": FIBO_MAPPINGS["Bank"]}
    assert mappings["Bank"].mapping_status == "REVIEWED"
    assert mappings["Bank"].version_iri.endswith(
        "/FBC/20260301/FunctionalEntities/FinancialServicesEntities/"
    )


def test_alignment_includes_relation_endpoints_not_listed_as_entities() -> None:
    knowledge = ChunkKnowledge(
        relations=[
            ExtractedRelation(
                source_name="Example Bank",
                source_type="Bank",
                target_name="Refund rule",
                target_type="RefundRule",
                relation="APPLIES_TO",
                evidence="Example Bank applies this refund rule.",
            )
        ]
    )

    mappings = align_knowledge(knowledge)

    assert mappings["Bank"] == FIBO_MAPPINGS["Bank"]
