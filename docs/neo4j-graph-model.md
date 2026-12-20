# Neo4j Graph Model

## Node types

### `Document`
Represents one ingested source file.

| Property | Type | Description |
|---|---|---|
| `document_id` | string (unique) | SHA-256 of the file bytes |
| `name` | string | File name |
| `path` | string | Absolute path on disk |
| `source_type` | string | `pdf`, `docx`, `xlsx`, or `xlsm` |
| `content_hash` | string | SHA-256 of the extracted text |
| `updated_at` | datetime | Last ingestion timestamp |

---

### `Chunk`
Represents one text window from a document.

| Property | Type | Description |
|---|---|---|
| `chunk_id` | string (unique) | SHA-256 of `document_id + locator + content_hash + chunk_index` |
| `text` | string | The raw chunk text |
| `embedding` | float[] | 384-dimensional sentence embedding (cosine normalized) |
| `locator` | string | Where in the source file: `page:N`, `sheet:Name`, or `document` |
| `chunk_index` | integer | Position of this chunk within the source record (0-based) |
| `start_index` | integer | Character offset of this chunk within the source record text |
| `content_hash` | string | SHA-256 of the source record text this chunk came from |

---

### `BankingEntity`
A named banking concept extracted from a chunk by the LLM.

| Property | Type | Description |
|---|---|---|
| `entity_key` | string (unique) | `entity_type::lowercased_name` — deduplicates the same concept across chunks |
| `name` | string | Display name |
| `entity_type` | string | One of the allowed types (see below) |
| `description` | string | Brief description from the extraction |
| `attributes_json` | string | JSON-serialized extra attributes |

Allowed `entity_type` values:

| Type | Represents |
|---|---|
| `PaymentRail` | A payment mechanism or rail (wire transfer, ACH, card) |
| `RefundRule` | A specific rule, condition, or policy statement about refunds |
| `TransactionStatus` | A status a transaction or case can be in |
| `TimeLimit` | A deadline or processing window |
| `PaymentNetwork` | A network or scheme (Visa, Mastercard, SWIFT) |
| `DisputeType` | A category of dispute or error (fraud, unauthorized debit) |
| `BankingProduct` | A product type offered by the bank |
| `RegulatoryBody` | A regulator or compliance authority |

---

## Relationship types

### `(Document)-[:HAS_CHUNK]->(Chunk)`
Links a document to each of its text chunks. No properties.

---

### `(Chunk)-[:MENTIONS {evidence}]->(BankingEntity)`
Indicates that a chunk directly references an entity. The `evidence` property contains a verbatim excerpt from the chunk text that supports the mention.

---

### `(BankingEntity)-[:{RELATION_TYPE} {evidence}]->(BankingEntity)`
A typed relationship between two entities, extracted by the LLM. The `evidence` property is a verbatim excerpt.

Allowed relationship types:

| Type | Meaning |
|---|---|
| `APPLIES_TO` | A rule applies to an entity |
| `HAS_CONDITION` | An entity has a condition or requirement |
| `HAS_TAT` | An entity has a turnaround time |
| `REQUIRES_STATUS` | An entity requires a specific status |
| `GOVERNED_BY` | An entity is governed by a regulatory body or rule |
| `RELATED_TO` | A general association |

---

## Indexes and constraints

| Name | Type | Property | Purpose |
|---|---|---|---|
| `document_id` | Uniqueness constraint | `Document.document_id` | Prevents duplicate documents |
| `chunk_id` | Uniqueness constraint | `Chunk.chunk_id` | Prevents duplicate chunks |
| `entity_key` | Uniqueness constraint | `BankingEntity.entity_key` | Merges same entity across chunks |
| `chunk_text` | Full-text index | `Chunk.text` | Keyword search |
| `chunk_embedding` | Vector index (cosine, 384 dims) | `Chunk.embedding` | Semantic similarity search |

---

## Example queries

List all documents and their chunk count:
```cypher
MATCH (d:Document)-[:HAS_CHUNK]->(c:Chunk)
RETURN d.name, count(c) AS chunks
ORDER BY chunks DESC
```

Inspect a chunk and its extracted entities:
```cypher
MATCH (d:Document)-[:HAS_CHUNK]->(c:Chunk)
OPTIONAL MATCH (c)-[:MENTIONS]->(e:BankingEntity)
RETURN d.name, c.locator, c.chunk_index, e.name, e.entity_type
LIMIT 50
```

Find all relationships between entities:
```cypher
MATCH (a:BankingEntity)-[r]->(b:BankingEntity)
RETURN a.name, type(r), b.name, r.evidence
LIMIT 50
```

Find chunks that mention a specific entity type:
```cypher
MATCH (c:Chunk)-[:MENTIONS]->(e:BankingEntity {entity_type: "TimeLimit"})
RETURN c.text, e.name, e.description
```

Traverse from a chunk to related entity neighbors:
```cypher
MATCH (c:Chunk {chunk_id: $chunk_id})
MATCH (c)-[:MENTIONS]->(e:BankingEntity)
OPTIONAL MATCH (e)-[r]-(related:BankingEntity)
RETURN e.name, type(r), related.name
```
