from __future__ import annotations

from ..knowledge_graph.store import Neo4jKnowledgeStore

GRAPH_CONTEXT_QUERY = """
UNWIND $chunk_ids AS chunk_id
MATCH (c:Chunk {chunk_id: chunk_id})
OPTIONAL MATCH (d:Document)-[:HAS_CHUNK]->(c)
OPTIONAL MATCH (c)-[m:MENTIONS]->(e:BankingEntity)
OPTIONAL MATCH (e)-[r]-(related:BankingEntity)
OPTIONAL MATCH (e)-[a:ALIGNS_WITH]->(f:FIBOClass)
WITH c, d,
     collect(DISTINCT CASE WHEN e IS NULL THEN null ELSE {
         name: e.name,
         entity_type: e.entity_type,
         description: e.description,
         attributes_json: e.attributes_json,
         evidence: m.evidence
     } END) AS entities,
     collect(DISTINCT CASE WHEN r IS NULL THEN null ELSE {
         source: startNode(r).name,
         relation: type(r),
         target: endNode(r).name,
         evidence: r.evidence
     } END) AS relations,
     collect(DISTINCT CASE WHEN a IS NULL THEN null ELSE {
         entity: e.name,
         entity_type: e.entity_type,
         fibo_iri: f.iri,
         fibo_label: f.label,
         mapping_relation: a.mapping_relation,
         mapping_status: a.mapping_status,
         version_iri: f.version_iri
     } END) AS ontology_alignments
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


class GraphRetriever:
    def __init__(self, store: Neo4jKnowledgeStore) -> None:
        self.store = store

    def fetch_context(self, chunk_ids: list[str]) -> dict[str, dict]:
        if not chunk_ids:
            return {}

        with self.store.driver.session(database=self.store.database) as session:
            records = session.run(GRAPH_CONTEXT_QUERY, chunk_ids=chunk_ids)
            return {
                record["chunk_id"]: record.data()
                for record in records
            }