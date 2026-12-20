from __future__ import annotations
import json

from neo4j import GraphDatabase, Driver
from neo4j.exceptions import ServiceUnavailable
from src.graph_settings import settings
from .ontology_mapper import OntologyMapping
from .schema import ChunkKnowledge


class Neo4jKnowledgeStore:
    def __init__(self) -> None:
        if not settings.neo4j_password:
            raise ValueError(
                "NEO4J_PASSWORD is required; set it in .env or the environment."
            )
        self.driver: Driver = GraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_username, settings.neo4j_password),
        )
        self.database = settings.neo4j_database
        self.embedding_dimensions = settings.embedding_dimensions

    def close(self) -> None:
        self.driver.close()

    def verify_connection(self) -> None:
        try:
            self.driver.verify_connectivity()
        except ServiceUnavailable as exc:
            raise ServiceUnavailable(
                "Unable to connect to Neo4j. Confirm the database is running and "
                "the configured Bolt endpoint is reachable. For a local standalone "
                "instance, set NEO4J_URI=bolt://localhost:7687 (adjust the port if needed)."
            ) from exc

    def ensure_schema(self) -> None:
        from .index_manager import ensure_indexes
        ensure_indexes(self.driver, self.database, settings.embedding_dimensions)

    def upsert_chunk(
        self,
        chunk: dict,
        embedding: list[float],
        knowledge: ChunkKnowledge,
        ontology_mappings: dict[str, OntologyMapping] | None = None,
    ) -> None:
        params = {**chunk, "embedding": embedding}
        with self.driver.session(database=self.database) as session:
            session.execute_write(
                self._write_chunk,
                params,
                knowledge.model_dump(),
                ontology_mappings or {},
            )

    @staticmethod
    def _write_chunk(
        tx,
        chunk: dict,
        knowledge: dict,
        ontology_mappings: dict[str, OntologyMapping] | None = None,
    ) -> None:
        ontology_mappings = ontology_mappings or {}
        tx.run("""
            MERGE (d:Document {document_id: $document_id})
            SET d.name = $source_name, d.path = $source_path,
                d.source_type = $source_type, d.content_hash = $content_hash,
                d.updated_at = datetime()
            MERGE (c:Chunk {chunk_id: $chunk_id})
            SET c.text = $text, c.embedding = $embedding,
                c.locator = $locator, c.chunk_index = $chunk_index,
                c.start_index = $start_index, c.content_hash = $content_hash
            MERGE (d)-[:HAS_CHUNK]->(c)
        """, **chunk).consume()

        for entity in knowledge.get("entities", []):
            entity_key = f"{entity['entity_type']}::{entity['name'].strip().lower()}"
            tx.run("""
                MATCH (c:Chunk {chunk_id: $chunk_id})
                MERGE (e:BankingEntity {entity_key: $entity_key})
                SET e.name = $name, e.entity_type = $entity_type,
                    e.description = $description, e.attributes_json = $attributes_json
                MERGE (c)-[m:MENTIONS]->(e)
                SET m.evidence = $evidence
            """, chunk_id=chunk["chunk_id"], entity_key=entity_key,
                 name=entity["name"], entity_type=entity["entity_type"],
                 description=entity.get("description", ""),
                 attributes_json=json.dumps(
                     entity.get("attributes", {}),
                     ensure_ascii=False,
                 ),
                 evidence=entity["evidence"]).consume()
            mapping = ontology_mappings.get(entity["entity_type"])
            if mapping is not None:
                Neo4jKnowledgeStore._write_ontology_alignment(
                    tx,
                    entity_key,
                    mapping,
                )

        for relation in knowledge.get("relations", []):
            source_key = f"{relation['source_type']}::{relation['source_name'].strip().lower()}"
            target_key = f"{relation['target_type']}::{relation['target_name'].strip().lower()}"
            # Relationship types cannot be parameterized. The type is validated by Pydantic.
            rel_type = relation["relation"]
            query = f"""
                MERGE (s:BankingEntity {{entity_key: $source_key}})
                ON CREATE SET s.name = $source_name, s.entity_type = $source_type
                MERGE (t:BankingEntity {{entity_key: $target_key}})
                ON CREATE SET t.name = $target_name, t.entity_type = $target_type
                MERGE (s)-[r:{rel_type}]->(t)
                SET r.evidence = $evidence
            """
            tx.run(
                query,
                source_key=source_key,
                source_name=relation["source_name"],
                source_type=relation["source_type"],
                target_key=target_key,
                target_name=relation["target_name"],
                target_type=relation["target_type"],
                evidence=relation["evidence"],
            ).consume()
            for entity_key, entity_type in (
                (source_key, relation["source_type"]),
                (target_key, relation["target_type"]),
            ):
                mapping = ontology_mappings.get(entity_type)
                if mapping is not None:
                    Neo4jKnowledgeStore._write_ontology_alignment(
                        tx,
                        entity_key,
                        mapping,
                    )

    @staticmethod
    def _write_ontology_alignment(
        tx,
        entity_key: str,
        mapping: OntologyMapping,
    ) -> None:
        tx.run("""
            MATCH (e:BankingEntity {entity_key: $entity_key})
            MERGE (f:FIBOClass {iri: $fibo_iri})
            SET f.label = $fibo_label, f.module_iri = $module_iri,
                f.version_iri = $version_iri, f.ontology = 'FIBO'
            MERGE (e)-[a:ALIGNS_WITH]->(f)
            SET a.mapping_relation = $mapping_relation,
                a.mapping_version = $mapping_version,
                a.mapping_status = $mapping_status,
                a.source_url = $source_url
        """,
            entity_key=entity_key,
            fibo_iri=mapping.fibo_iri,
            fibo_label=mapping.fibo_label,
            module_iri=mapping.module_iri,
            version_iri=mapping.version_iri,
            mapping_relation=mapping.mapping_relation,
            mapping_version=mapping.mapping_version,
            mapping_status=mapping.mapping_status,
            source_url=mapping.source_url,
        ).consume()
