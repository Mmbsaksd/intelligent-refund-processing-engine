from src.ontology.fibo_alignment import (
    FIBO_MAPPINGS,
    OntologyMapping,
    align_knowledge,
)


def map_local_type(local_type: str) -> OntologyMapping | None:
    return FIBO_MAPPINGS.get(local_type)
