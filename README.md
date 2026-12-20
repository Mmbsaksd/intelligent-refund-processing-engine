# Intelligent Refund Processing Engine

## Backend quick start

For architecture, roles, workflow, data loading, and operational limitations, see [the backend implementation guide](docs/backend_implementation.md).

For the policy comparison, verified behavior, and remediation priorities, see [the policy alignment gap assessment](docs/policy_alignment_gaps.md).

The backend lives in `src/api`. Install the graph, retrieval, and backend dependencies, set a local JWT secret and demo password, then start the app from the repository root:

```powershell
python -m pip install -e ".[embeddings,gemini]"
python -m pip install -r src/api/requirements.txt
$env:JWT_SECRET = "replace-with-a-long-random-secret"
$env:DEMO_PASSWORD = "choose-a-local-demo-password"
python -m uvicorn --app-dir src/api main:app --reload
```

Startup initializes SQLite in WAL mode, creates the schema, and seeds the six demo roles plus a demo customer/payment. Use the `DEMO_PASSWORD` value for all seeded accounts. For local Excel imports, run `python -m scripts.load_data --workbook <path>` from `src/api`; sheets named `customers` and `payments` must use the exact column names in the database schema.

To load the supplied synthetic dataset into the configured SQLite database, run from `src/api`:

```powershell
python -m scripts.load_data --sample-dir ..\..\sample
```

This imports payment and derived customer records and stores the companion decision examples in `synthetic_test_cases` (not as live refund cases). Missing purpose and beneficiary values remain explicitly missing; missing USD FX rates default to 1, while other missing rates are derived from the supplied USD equivalent. Because the source has no origin-country or KYC fields, origin is set to `US` and synthetic customer profiles use `PENDING` KYC. Conflicting customer segments use a deterministic majority; sanctions, fraud, and legal-freeze indicators are conservatively aggregated.

The AI agent can use `tools.backend_tools.backend_tools` for customer/payment lookup, evidence checks, policy retrieval with citations, case creation, guardrail validation, and decision proposals. The API also exposes `POST /api/v1/agent/policy/query` for the AI service and authorized operations/compliance staff. `POST /api/v1/policies/ingest` accepts one PDF, DOCX, XLSX, or XLSM file up to 25 MB, stores it under a generated name in `data/policies`, and is restricted to `OPS_MANAGER` and `COMPLIANCE_OFFICER`; agents cannot ingest policy documents. Policy answers are advisory and do not replace deterministic guardrails. Refund execution and human approvals remain restricted to authorized staff; the agent has no payout or approval tool.

For the concrete REST and LangChain wiring sequence, see [Connecting an AI agent](docs/backend_implementation.md#connecting-an-ai-agent).

Policy query and ingestion require reachable Neo4j, an LLM API key, and the local embedding dependencies installed above. These services load lazily; if they are not configured, the policy endpoints return HTTP 503 while the refund API remains available.

Run backend tests from the repository root with `python -m pytest -q`.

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
