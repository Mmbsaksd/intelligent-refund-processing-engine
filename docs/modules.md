# Module Reference

## 1. Ingestion Pipeline (`src/ingestion/`)

Turns policy documents into indexed, searchable knowledge in Neo4j.

### `loaders.py` — Document parsing

Reads PDF, DOCX, XLSX, and XLSM files and normalizes them into `SourceRecord` objects. Each record carries the extracted text, the file path and name, a `locator` describing where in the file the text came from (e.g. `page:3`, `sheet:Summary`, `document`), a SHA-256 hash of the content, and a SHA-256 hash of the entire file (the `document_id`).

| File type | How text is extracted |
|---|---|
| PDF | PyMuPDF extracts selectable text page by page. Scanned/image PDFs produce empty pages and need OCR pre-processing. |
| DOCX | python-docx reads all paragraphs then all tables, joining table cells with ` \| `. The whole document becomes one record. |
| XLSX / XLSM | openpyxl iterates every worksheet. Each sheet becomes one record with its name as the locator. |

`load_file(path)` dispatches to the right loader by extension. `load_directory(path)` recursively finds all supported files and calls `load_file` on each.

---

### `chunkers.py` — Text splitting

Takes a list of `SourceRecord` objects and splits each one's text into overlapping chunks using LangChain's `RecursiveCharacterTextSplitter`. The splitter tries to break on double newlines, then single newlines, then sentences, then words, to avoid cutting mid-sentence.

Default settings (overridable via `.env`):
- `CHUNK_SIZE=900` characters
- `CHUNK_OVERLAP=150` characters

Each chunk gets a stable `chunk_id` — a SHA-256 hash of `document_id + locator + content_hash + chunk_index`. The same document re-ingested produces the same chunk IDs, so Neo4j `MERGE` statements are idempotent.

---

### `embeddings.py` — Vector embeddings

Wraps LangChain's `HuggingFaceEmbeddings` around the `sentence-transformers/all-MiniLM-L6-v2` model. This model runs locally on CPU, produces 384-dimensional vectors, and normalizes them to unit length. The first run downloads the model weights (~80 MB); subsequent runs load from cache.

The embedding model is configurable via `EMBEDDING_MODEL` and `EMBEDDING_DEVICE` in `.env`.

---

### `pipeline.py` — End-to-end orchestration

`IngestionPipeline` is the entry point for the full ingest flow:

```
load_file / load_directory
        ↓
   chunk_records
        ↓
  embed_documents   ← HuggingFace model
        ↓
  extractor.extract ← LLM (OpenAI or Gemini) per chunk
        ↓
   store.upsert_chunk → Neo4j
```

It validates that an LLM API key is configured before starting, verifies the Neo4j connection, and ensures the graph schema (indexes and constraints) exists before writing any data.

---

### `cli.py` — `ingest-policies` command

Entry point registered in `pyproject.toml` as the `ingest-policies` script. Accepts an optional path argument (defaults to `data/policies`). Runs `IngestionPipeline.ingest_directory` or `ingest_file` and prints a JSON summary:

```json
{
  "directory": "data/policies",
  "records": 1,
  "chunks_indexed": 26
}
```

---

## 2. Knowledge Graph (`src/knowledge_graph/`)

Manages the Neo4j graph schema and writes the structured knowledge extracted from each chunk.

### `schema.py` — Pydantic extraction types

Defines the structured output schema that the LLM must return for each chunk:

- **`ExtractedEntity`** — a named banking concept with an `entity_type` from a fixed allow-list: `PaymentRail`, `RefundRule`, `TransactionStatus`, `TimeLimit`, `PaymentNetwork`, `DisputeType`, `BankingProduct`, `RegulatoryBody`. Every entity must include a verbatim `evidence` excerpt from the chunk.
- **`ExtractedRelation`** — a directed relationship between two entities, with a `relation` type from a fixed allow-list: `APPLIES_TO`, `HAS_CONDITION`, `HAS_TAT`, `REQUIRES_STATUS`, `GOVERNED_BY`, `RELATED_TO`. Also requires a verbatim evidence excerpt.
- **`ChunkKnowledge`** — the top-level output containing a list of entities and a list of relations.

Using a Pydantic model with Literal types for entity and relationship labels prevents the LLM from inventing arbitrary graph vocabulary.

---

### `extractor.py` — LLM-powered knowledge extraction

`BankingKnowledgeExtractor` calls the configured LLM (OpenAI or Gemini) with a system prompt that instructs it to extract only facts explicitly stated in the text, using the allowed entity and relation types. The LLM response is parsed directly into a `ChunkKnowledge` object via LangChain's `with_structured_output`.

The Gemini client is rate-limited to 14 requests per minute to stay within the free-tier limit. If the primary provider is OpenAI and fails with an `OpenAIError`, the extractor automatically retries the same chunk with Gemini as a fallback.

---

### `index_manager.py` — Neo4j schema setup

Creates all required indexes and constraints if they don't already exist:

| Type | Name | Purpose |
|---|---|---|
| Uniqueness constraint | `document_id` | One `Document` node per file |
| Uniqueness constraint | `chunk_id` | One `Chunk` node per chunk |
| Uniqueness constraint | `entity_key` | One `BankingEntity` per `type::name` pair |
| Full-text index | `chunk_text` | Keyword search over chunk text |
| Vector index | `chunk_embedding` | Cosine similarity search over 384-dim embeddings |

---

### `store.py` — Neo4j write operations

`Neo4jKnowledgeStore` holds the Neo4j driver and performs all graph writes. The `upsert_chunk` method runs a single write transaction that:

1. `MERGE`s a `Document` node by `document_id` and sets its metadata.
2. `MERGE`s a `Chunk` node by `chunk_id`, sets its text and embedding, and links it to the document with `HAS_CHUNK`.
3. For each extracted entity, `MERGE`s a `BankingEntity` node by `entity_key` (`type::lowercased_name`) and links it to the chunk with `MENTIONS`, storing the evidence on the relationship.
4. For each extracted relation, `MERGE`s both endpoint entities and creates the typed relationship between them, storing the evidence.

Using `MERGE` throughout means re-ingesting the same document updates existing nodes rather than creating duplicates.

---

### `pipeline.py` — Batch processing

`KnowledgeGraphPipeline` processes a list of chunks in a single batch:
1. Calls `embed_documents` on all chunk texts at once (batch size 32).
2. Calls `extractor.extract` on each chunk sequentially (the LLM API rate limits this in practice).
3. Calls `store.upsert_chunk` for each chunk with its vector and extracted knowledge.

---

### `ontology_mapper.py` — FIBO mapping placeholder

A placeholder for future alignment of the internal `entity_type` vocabulary with [FIBO](https://spec.edmcouncil.org/fibo/) (Financial Industry Business Ontology) IRIs. The `FIBO_MAPPINGS` dictionary is intentionally empty; populate it after reviewing the applicable FIBO module version. This boundary prevents raw LLM-generated labels from propagating into any formal ontology.

---

## 3. Retrieval Pipeline (`src/retrieval/`)

Answers natural-language policy questions using the indexed Neo4j data.

### `hybrid_retriever.py` — Search and ranking

`HybridRetriever.retrieve(query, top_k)` runs two searches in parallel against Neo4j and fuses the results:

**Vector search** — embeds the query with the same HuggingFace model used at ingestion time, then calls Neo4j's `db.index.vector.queryNodes` to find the `top_k` most cosine-similar chunks.

**Full-text search** — extracts word tokens from the query and builds a Lucene OR query (`"word1" OR "word2" OR ...`), then calls `db.index.fulltext.queryNodes` against the `chunk_text` index.

**Reciprocal Rank Fusion (RRF)** combines the two result lists. For each result, its RRF score is `1 / (60 + rank)` from each list, summed. This constant `60` is standard RRF and prevents top results in one list from dominating completely. The fused list is sorted by RRF score and truncated to `top_k`.

The ranked `chunk_id` list is then passed to `GraphRetriever.fetch_context` to load the full chunk data plus its graph neighborhood.

---

### `graph_retriever.py` — Graph context enrichment

Given a list of `chunk_id` values, `GraphRetriever.fetch_context` runs a single Cypher query that:
- Matches each `Chunk` node and its parent `Document`.
- Follows `MENTIONS` edges to find all `BankingEntity` nodes the chunk references.
- Follows all edges from each entity to find neighboring entities and their relationships.

The returned context for each chunk includes the chunk text and locator, the source document name and path, a list of entities with their type and description, and a list of graph relationships connecting those entities.

This graph context gives the LLM more signal than the raw text alone — it surfaces named rules, time limits, and their connections even if the exact keywords weren't in the top-scoring chunks.

---

### `answerer.py` — LLM answer generation

`RefundAnswerModel` calls the configured LLM with a system prompt that instructs it to answer only from the supplied evidence and to cite every claim with source labels like `[S1]`. It has the same OpenAI → Gemini fallback logic as the extractor.

---

### `cli.py` — `query-refund` command

Entry point registered as the `query-refund` script. Takes a question as a positional argument and an optional `--top-k` flag (default 5, maximum 50).

```
uv run query-refund "What is the refund window for P02 payments?" --top-k 8
```

Output is a JSON object with two keys:
- `answer` — the LLM-generated response with citation labels.
- `sources` — a list of the retrieved chunks, each with its text, document name, entities, and graph relations.

---

## 4. Refund API (`src/api/`)

A FastAPI application that processes live refund cases against Policy v0.4. All business logic runs deterministically — no LLM is involved in any decision.

### `main.py` — FastAPI application

Registers five routers (`auth`, `payments`, `evidence`, `refunds`, `approvals`) under `/api/v1`. On startup, enables SQLite WAL mode on the database connection. Exposes a `/health` endpoint that checks the DB connection and verifies all 7 required tables exist.

CORS is configured with `allow_origins=["*"]` for hackathon development. Replace with specific origins before production use.

---

### `config.py` — API settings

Hardcodes Policy v0.4 constants as `ClassVar` fields (excluded from environment parsing):

- **`FINANCIAL_CEILINGS`** — maximum refundable USD equivalent per payment type and channel (e.g. P01 via mobile: $20,000; P07 via API: $100,000).
- **`PROCESSING_WINDOWS`** — per-type, per-channel processing windows with explicit units (`hours`, `calendar_days`, `business_days`).
- **`ALLOWED_DESTINATIONS`** — approved destination countries and their ISO codes.
- **Approval thresholds** — `STANDARD_TIER_MAX = $50,000`, `MAKER_CHECKER_TIER_MAX = $200,000`.

Mutable settings (JWT secret, DB path, timezone) are loaded from environment variables.

---

### `db/schema.sql` — SQLite schema

Seven tables with foreign key constraints, check constraints on all enum columns, and two auto-update triggers:

| Table | Purpose |
|---|---|
| `users` | Six seeded RBAC demo accounts |
| `customers` | Customer profiles (seeded from Excel) |
| `payments` | Original payment records with FX rates and running refund totals |
| `refund_cases` | Refund case state machine (OPEN → APPROVE/REJECT/PENDING/CANCELLED) |
| `approval_requests` | Multi-tier approval queue (STANDARD → MAKER_CHECKER → OPS_MANAGER → COMPLIANCE_CLEARANCE) |
| `audit_events` | Append-only SHA-256 hash-chained event log |
| `idempotency_keys` | Cached responses for idempotent POST endpoints, expire after 24 hours |

---

### `schemas/` — Pydantic models

**`auth.py`** defines `UserRole` (six roles: `CUSTOMER`, `OPS_MAKER`, `OPS_CHECKER`, `OPS_MANAGER`, `COMPLIANCE_OFFICER`, `AI_AGENT_SERVICE`), `Token`, `TokenData`, and `AuthContext`. `AuthContext` has convenience methods like `can_approve()`, `can_execute()`, and `requires_step_up(channel)`.

**`payment.py`** defines enums for `Channel` (MOB/WEB/BR/API/RM), `PaymentType` (P01–P07), `PurposeCode` (GOODS/SERVICES/FAMILY/SUPPLIER/EDUCATION/MEDICAL/TAX/OTHER), and `SettlementStatus`. `PaymentDetails` has `@computed_field` properties for `usd_equivalent`, `remaining_amount_cents`, and `remaining_amount_decimal`. It also has a `mask_for_ai_agent()` method that redacts the beneficiary ID to `XXXX-{last4}`.

**`refund.py`** defines `DecisionState` (APPROVE/REJECT/PENDING_EVIDENCE/PENDING_COUNTERPARTY/REFER_COMPLIANCE/REFER_SCHEME/CANCELLED), `ReasonCode` (eight codes), `GuardrailViolation`, and `GuardrailResult`. Also defines request/response models for case creation, validation, and decision proposal.

**`approval.py`** defines `ApprovalTier` (STANDARD/MAKER_CHECKER/OPS_MANAGER/COMPLIANCE_CLEARANCE), `ApprovalStatus`, `ApprovalRequest`, and `ExecutionResult`.

---

### `services/guardrail_service.py` — Deterministic guardrail engine

The core of the refund API. `DeterministicGuardrailService.run_guardrails` enforces Policy v0.4 rules in strict precedence order using pure Python — no LLM, no floating-point arithmetic (all amounts in integer cents or `decimal.Decimal`).

The seven checks run in this order:

**1. Duplicate case gate** — queries the DB for any `OPEN` case with the same `payment_id` and `reason_code`. If one exists, adds a `BLOCKING` violation and sets `decision_state = CANCELLED`.

**2. Sanctions and corridor check** — if `customer.sanctions_flag` is set or `destination_country` is not in the approved list, sets `decision_state = REFER_COMPLIANCE` and `human_approval_required = True`.

**3. Purpose overrides** — applies restrictions based on `purpose_code`:
- `EDUCATION` or `MEDICAL` + `DISCRETIONARY` reason → `REJECT` (non-overridable).
- `EDUCATION` or `MEDICAL` + an error/unauthorized reason → `REFER_SCHEME` for specialist review.
- `FAMILY` or `TAX` + `DISCRETIONARY` → `REJECT`.
- `OTHER` → `WARNING` violation, requires evidence or compliance review.

**4. Processing window and deadline** — converts `execution_time` to `America/New_York`, looks up the window rule for the `type_code`/`channel` combination, and calculates the deadline. For `BANK_ERROR`, `DUPLICATE_DEBIT`, or `UNAUTHORIZED` reason codes, the window is extended to 30 days. If the current time is past the deadline (inclusive through 23:59:59), sets `decision_state = PENDING_COUNTERPARTY`. Business day calculations skip weekends and US federal holidays.

**5. Financial limits** — validates three things with `Decimal` arithmetic:
- Requested amount does not exceed remaining principal (`original_amount - cumulative_refunded`).
- Partial refunds for payment types other than P04 and P07 require operations approval.
- USD equivalent (computed as `requested_amount * fx_reference_rate`) does not exceed the ceiling for the payment type/channel combination.

**6. External settlement gate** — if the payment is `SETTLED` and the reason code is not `BENEFICIARY_RETURN` or `MERCHANT_CANCEL`, the funds are sitting with an external counterparty and the case moves to `PENDING_COUNTERPARTY`.

**7. Approval tier assignment** — only runs when `decision_state == APPROVE`. Assigns `OPS_MANAGER` for amounts over $200,000, `MAKER_CHECKER` for amounts over $50,000, and `STANDARD` otherwise.

---

### `services/payment_service.py` — Payment and customer lookups

`PaymentService` handles all reads and writes against the `customers` and `payments` tables. Key behaviors:
- `get_payment_details` accepts an optional `AuthContext`; if the caller is `AI_AGENT_SERVICE`, it calls `mask_for_ai_agent()` on the result before returning.
- `update_cumulative_refund` uses an atomic SQL `UPDATE ... WHERE amount_cents >= cumulative_refunded_cents + ?` to prevent over-refund without a separate read.
- All connections are opened and closed within each method (no shared connection state).

---

### `services/auth_service.py` — JWT authentication and RBAC

`AuthService` manages user authentication, JWT lifecycle, and banking-specific authorization checks.

- **Password hashing** uses SHA-256 for the demo. Replace with bcrypt or Argon2 before production.
- **`authenticate_user`** looks up the user by username, verifies the password hash, and requires `is_active = 1`.
- **`create_access_token`** encodes `username`, `user_id`, `role`, and `linked_customer_id` into a JWT with an 8-hour expiry (configurable via `ACCESS_TOKEN_EXPIRE_MINUTES`).
- **`validate_customer_entitlement`** (Anti-IDOR) checks that a `CUSTOMER` role user's `linked_customer_id` matches the `customer_id` being accessed. All other roles pass this check.
- **`check_segregation_of_duties`** verifies that the approver is not the same person as the case maker.
- **`validate_step_up_verification`** implements Policy 11.4: contact center requests from customers require the `X-StepUp-Verified: true` header.

---

## 5. Configuration (`config/settings.py`)

Shared settings for the Knowledge Pipeline subsystem, loaded via `pydantic-settings` from environment variables and `.env`.

| Setting | Default | Description |
|---|---|---|
| `NEO4J_URI` | `bolt://localhost:7687` | Neo4j Bolt connection string |
| `NEO4J_USERNAME` | `neo4j` | Neo4j username |
| `NEO4J_PASSWORD` | *(required)* | Neo4j password |
| `NEO4J_DATABASE` | `neo4j` | Neo4j database name |
| `OPENAI_API_KEY` | — | OpenAI key; takes priority over Gemini when both set |
| `OPENAI_MODEL` | `gpt-4o-mini` | OpenAI model for extraction and answering |
| `GEMINI_API_KEY` | — | Gemini key; used if no OpenAI key |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Gemini model |
| `LLM_PROVIDER` | `auto` | Force `openai` or `gemini`; `auto` prefers OpenAI |
| `CHUNK_SIZE` | `900` | Characters per chunk |
| `CHUNK_OVERLAP` | `150` | Characters of overlap between adjacent chunks |
| `EMBEDDING_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | HuggingFace model name |
| `EMBEDDING_DEVICE` | `cpu` | `cpu` or `cuda` |
| `EMBEDDING_DIMENSIONS` | `384` | Must match the embedding model's output size |

`validate_llm_credentials()` resolves which provider to use and raises `ValueError` if no API key is configured.

---

## 6. Data flow summary

### Ingestion (`uv run ingest-policies`)

```
data/policies/*.docx
      ↓ load_docx (loaders.py)
  SourceRecord (text, path, locator, hashes)
      ↓ chunk_records (chunkers.py)
  [chunk_dict, ...] (chunk_id, text, metadata)
      ↓ embed_documents (embeddings.py)
  [384-dim vector, ...]
      ↓ extractor.extract per chunk (extractor.py + LLM)
  ChunkKnowledge (entities, relations)
      ↓ store.upsert_chunk (store.py)
  Neo4j: Document → Chunk → BankingEntity graph
```

### Retrieval (`uv run query-refund "..."`)

```
"Under what conditions is a refund eligible?"
      ↓ embed_query (embeddings.py)
  384-dim query vector
      ↓ vector search + fulltext search (hybrid_retriever.py)
  [chunk_id, vector_score], [chunk_id, fulltext_score]
      ↓ Reciprocal Rank Fusion
  [chunk_id ranked by RRF score]
      ↓ fetch_context (graph_retriever.py)
  [{text, entities, relations, source_name}, ...]
      ↓ answer_model.invoke (answerer.py + LLM)
  {answer: "...[S1]...", sources: [...]}
```

### Refund processing (FastAPI)

```
POST /api/v1/refunds/cases
      ↓ JWT decode → AuthContext
      ↓ Anti-IDOR check (auth_service.py)
      ↓ Idempotency key check
  RefundCase created (OPEN, PENDING_EVIDENCE)
      ↓
POST /api/v1/refunds/{case_id}/validate
      ↓ DeterministicGuardrailService.run_guardrails
        1. Duplicate gate
        2. Sanctions/corridor
        3. Purpose overrides
        4. Processing window + deadline
        5. Financial limits + FX ceiling
        6. External settlement gate
        7. Approval tier assignment
  GuardrailResult {passed, decision_state, violations, tier}
      ↓
POST /api/v1/refunds/{case_id}/propose-decision
      ↓ Persist DecisionPayload + create ApprovalRequest if needed
  audit_events row appended (hash-chained)
      ↓
POST /api/v1/approvals/{approval_id}/decide  [human only, 403 for AI_AGENT]
      ↓ SoD check (maker ≠ approver)
      ↓ Update approval_requests status
  audit_events row appended
      ↓
POST /api/v1/refunds/{case_id}/execute  [human only, 403 for AI_AGENT]
      ↓ Verify decision_state == APPROVE + all tiers satisfied
      ↓ BEGIN IMMEDIATE transaction
      ↓ update payments.cumulative_refunded_cents (optimistic lock)
      ↓ close refund_cases
  REFUND_POSTED audit event appended
```
