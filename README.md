# Intelligent Refund Processing Engine

## Ingest policy documents into the knowledge graph

The ingestion pipeline accepts PDF, DOCX, XLSX, and XLSM files. Put one or more
documents in `data/policies` (subdirectories are searched too), or pass a
specific file or directory path to the command.

### Configure and install

Requirements: Python 3.11+ and Neo4j 5.18+. Configure an OpenAI or Gemini API
key for extraction. With `LLM_PROVIDER=auto`, OpenAI is preferred when its key
is present; Gemini is used if OpenAI has no key, and is the fallback for OpenAI
API errors when both keys are configured. The default embedding model runs
locally on CPU; its first use downloads the model.

```powershell
uv sync --system-certs --extra embeddings --extra gemini --extra dev
Copy-Item .env.example .env
```

Edit `.env` and set `NEO4J_PASSWORD` and at least one of `OPENAI_API_KEY` or
`GEMINI_API_KEY`. To force a provider, set `LLM_PROVIDER=openai` or
`LLM_PROVIDER=gemini`; the default `auto` prefers OpenAI when both keys exist.
Start Neo4j and make sure the configured Bolt address is reachable.

### Run ingestion

```powershell
# Ingest all supported files under data/policies
uv run ingest-policies

# Or pass a particular file or directory
uv run ingest-policies "data/policies/refund-policy.pdf"
uv run ingest-policies "C:\path\to\policy-folder"

# Equivalent module invocation
uv run python -m src.ingestion "data/policies"
```

The command reports how many source records and chunks were indexed. PDF
ingestion extracts selectable text; scanned/image-only PDFs need OCR before
ingestion. The configured chat model makes one extraction request per chunk.
Gemini requests are paced below the free-tier limit of 15 requests per minute,
so large ingestions can take several seconds per chunk.
Before Neo4j writes, the ingestion pipeline aligns reviewed entity types to
versioned FIBO classes. Currently `Bank` is aligned; refund-specific concepts
remain in the local graph vocabulary until their mappings are reviewed.

### Ask a refund question

After ingestion, query the indexed chunks and their linked graph entities:

```powershell
uv run query-refund "How long do debit card refunds take?"
uv run query-refund "What conditions apply to a refund?" --top-k 8
```

The retriever combines Neo4j vector and full-text results, adds mentioned
entities and their relationships, then asks the configured chat model to answer
with source labels. `answer` and the supporting source chunks are returned as
JSON.

### Check the resulting graph

In Neo4j Browser, try:

```cypher
MATCH (d:Document)-[:HAS_CHUNK]->(c:Chunk)
OPTIONAL MATCH (c)-[:MENTIONS]->(e:BankingEntity)
RETURN d.name, c.locator, c.chunk_index, e.name, e.entity_type
LIMIT 50
```

To run the offline tests (they mock Neo4j and OpenAI and do not require live
services):

```powershell
uv run pytest
```
