from __future__ import annotations

from src.graph_settings import settings
from ..knowledge_graph.store import Neo4jKnowledgeStore

ALLOWED_RELATION_TYPES = (
    "APPLIES_TO",
    "HAS_CONDITION",
    "HAS_TAT",
    "REQUIRES_STATUS",
    "GOVERNED_BY",
    "RELATED_TO",
)

_REL_PATTERN = "|".join(ALLOWED_RELATION_TYPES)


def build_graph_context_query(depth: int = 1) -> str:
    """Build parameterized Cypher traversal bounded by allow-listed relations and depth (1..3)."""
    if not isinstance(depth, int) or not 1 <= depth <= 3:
        raise ValueError("graph_traversal_depth must be an integer between 1 and 3")
    if depth == 1:
        rel_clause = f"OPTIONAL MATCH (e)-[r:{_REL_PATTERN}]-(related:BankingEntity)"
        rel_collect = """collect(DISTINCT CASE WHEN r IS NULL THEN null ELSE {
         source: startNode(r).name,
         relation: type(r),
         target: endNode(r).name,
         evidence: r.evidence
     } END)[0..$max_relations]"""
    else:
        rel_clause = (
            f"OPTIONAL MATCH (e)-[rels:{_REL_PATTERN}*1..{depth}]-(related:BankingEntity)"
        )
        rel_collect = """reduce(acc = [], path_rels IN collect(DISTINCT rels) | acc + [r IN path_rels | {
         source: startNode(r).name,
         relation: type(r),
         target: endNode(r).name,
         evidence: r.evidence
     }])[0..$max_relations]"""
    return f"""
UNWIND $chunk_ids AS chunk_id
MATCH (c:Chunk {{chunk_id: chunk_id}})
OPTIONAL MATCH (d:Document)-[:HAS_CHUNK]->(c)
OPTIONAL MATCH (c)-[m:MENTIONS]->(e:BankingEntity)
{rel_clause}
OPTIONAL MATCH (e)-[a:ALIGNS_WITH]->(f:FIBOClass)
WITH c, d,
     collect(DISTINCT CASE WHEN e IS NULL THEN null ELSE {{
         name: e.name,
         entity_type: e.entity_type,
         description: e.description,
         attributes_json: e.attributes_json,
         evidence: m.evidence
     }} END)[0..$max_entities] AS entities,
     {rel_collect} AS relations,
     collect(DISTINCT CASE WHEN a IS NULL THEN null ELSE {{
         entity: e.name,
         entity_type: e.entity_type,
         fibo_iri: f.iri,
         fibo_label: f.label,
         mapping_relation: a.mapping_relation,
         mapping_status: a.mapping_status,
         version_iri: f.version_iri
     }} END)[0..$max_alignments] AS ontology_alignments
RETURN c.chunk_id AS chunk_id,
       c.text AS text,
       c.locator AS locator,
       c.chunk_index AS chunk_index,
       d.name AS source_name,
       d.path AS source_path,
       entities,
       relations,
       ontology_alignments
"""


MAX_ENTITIES_PER_CHUNK = settings.graph_max_entities_per_chunk
MAX_RELATIONS_PER_CHUNK = settings.graph_max_relations_per_chunk
MAX_ALIGNMENTS_PER_CHUNK = settings.graph_max_alignments_per_chunk
GRAPH_CONTEXT_QUERY = build_graph_context_query(settings.graph_traversal_depth)


class GraphRetriever:
    def __init__(
        self,
        store: Neo4jKnowledgeStore,
        max_entities: int | None = None,
        max_relations: int | None = None,
        max_alignments: int | None = None,
        traversal_depth: int | None = None,
    ) -> None:
        self.store = store
        self.max_entities = (
            max_entities
            if max_entities is not None
            else settings.graph_max_entities_per_chunk
        )
        self.max_relations = (
            max_relations
            if max_relations is not None
            else settings.graph_max_relations_per_chunk
        )
        self.max_alignments = (
            max_alignments
            if max_alignments is not None
            else settings.graph_max_alignments_per_chunk
        )
        self.traversal_depth = (
            traversal_depth
            if traversal_depth is not None
            else settings.graph_traversal_depth
        )
        self.query = build_graph_context_query(self.traversal_depth)

    def fetch_context(self, chunk_ids: list[str]) -> dict[str, dict]:
        if not chunk_ids:
            return {}

        with self.store.driver.session(database=self.store.database) as session:
            records = session.run(
                self.query,
                chunk_ids=chunk_ids,
                max_entities=self.max_entities,
                max_relations=self.max_relations,
                max_alignments=self.max_alignments,
            )
            return {
                record["chunk_id"]: record.data()
                for record in records
            }
