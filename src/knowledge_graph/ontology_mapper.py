"""Placeholder boundary for future FIBO mappings.

Keep the bank's operational graph vocabulary stable. Map BankingEntity.entity_type
and selected concepts to versioned FIBO IRIs here; do not make raw LLM output
create arbitrary ontology classes or predicates.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class OntologyMapping:
    local_type: str
    fibo_iri: str
    mapping_version: str
    mapping_status: str = "PROPOSED"


# Populate only after reviewing the applicable FIBO module and version.
FIBO_MAPPINGS: dict[str, OntologyMapping] = {}


def map_local_type(local_type: str) -> OntologyMapping | None:
    return FIBO_MAPPINGS.get(local_type)
