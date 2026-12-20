from __future__ import annotations

from dataclasses import dataclass

from src.knowledge_graph.schema import ChunkKnowledge

FIBO_BANK_IRI = (
    "https://spec.edmcouncil.org/fibo/ontology/"
    "FBC/FunctionalEntities/FinancialServicesEntities/Bank"
)
FIBO_FINANCIAL_SERVICES_ONTOLOGY_IRI = (
    "https://spec.edmcouncil.org/fibo/ontology/"
    "FBC/FunctionalEntities/FinancialServicesEntities/"
)
FIBO_FINANCIAL_SERVICES_VERSION_IRI = (
    "https://spec.edmcouncil.org/fibo/ontology/"
    "FBC/20260301/FunctionalEntities/FinancialServicesEntities/"
)
FIBO_FINANCIAL_SERVICES_SOURCE = (
    "https://github.com/edmcouncil/fibo/blob/master/"
    "FBC/FunctionalEntities/FinancialServicesEntities.rdf"
)


@dataclass(frozen=True)
class OntologyMapping:
    local_type: str
    fibo_iri: str
    fibo_label: str
    mapping_relation: str
    mapping_version: str
    mapping_status: str
    module_iri: str
    version_iri: str
    source_url: str


FIBO_MAPPINGS: dict[str, OntologyMapping] = {
    "Bank": OntologyMapping(
        local_type="Bank",
        fibo_iri=FIBO_BANK_IRI,
        fibo_label="bank",
        mapping_relation="skos:exactMatch",
        mapping_version="FBC-20260301",
        mapping_status="REVIEWED",
        module_iri=FIBO_FINANCIAL_SERVICES_ONTOLOGY_IRI,
        version_iri=FIBO_FINANCIAL_SERVICES_VERSION_IRI,
        source_url=FIBO_FINANCIAL_SERVICES_SOURCE,
    ),
}


def align_knowledge(
    knowledge: ChunkKnowledge,
) -> dict[str, OntologyMapping]:
    local_types = {
        entity.entity_type for entity in knowledge.entities
    }
    for relation in knowledge.relations:
        local_types.add(relation.source_type)
        local_types.add(relation.target_type)

    return {
        local_type: FIBO_MAPPINGS[local_type]
        for local_type in local_types
        if local_type in FIBO_MAPPINGS
    }
