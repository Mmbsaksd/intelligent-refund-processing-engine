from neo4j import Driver


INDEX_QUERIES = [
    "CREATE CONSTRAINT document_id IF NOT EXISTS FOR (d:Document) REQUIRE d.document_id IS UNIQUE",
    "CREATE CONSTRAINT chunk_id IF NOT EXISTS FOR (c:Chunk) REQUIRE c.chunk_id IS UNIQUE",
    "CREATE CONSTRAINT entity_key IF NOT EXISTS FOR (e:BankingEntity) REQUIRE e.entity_key IS UNIQUE",
    "CREATE CONSTRAINT fibo_class_iri IF NOT EXISTS FOR (f:FIBOClass) REQUIRE f.iri IS UNIQUE",
    "CREATE FULLTEXT INDEX chunk_text IF NOT EXISTS FOR (c:Chunk) ON EACH [c.text]",
]


def ensure_indexes(driver: Driver, database: str, dimensions: int) -> None:
    with driver.session(database=database) as session:
        for query in INDEX_QUERIES:
            session.run(query).consume()
        # DDL index dimensions are emitted as a validated integer literal.
        if dimensions <= 0:
            raise ValueError("embedding dimensions must be positive")
        session.run(
            f"CREATE VECTOR INDEX chunk_embedding IF NOT EXISTS FOR (c:Chunk) ON (c.embedding) "
            f"OPTIONS {{indexConfig: {{`vector.dimensions`: {int(dimensions)}, `vector.similarity_function`: 'cosine'}}}}"
        ).consume()
