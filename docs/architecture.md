# Architecture Overview

The Intelligent Refund Processing Engine keeps **operational banking data** and **policy knowledge retrieval** cleanly separated, connected through a single FastAPI backend and a React operations dashboard.

```text
                       ┌──────────────────────────┐
                       │   React + TS Frontend    │
                       │   (frontend/, Vite:5173) │
                       └────────────┬─────────────┘
                                    │ HTTP / JSON (JWT Bearer)
                       ┌────────────▼─────────────┐
                       │   FastAPI Backend        │
                       │   (src/api/, :8000)      │
                       └─────┬──────────────┬─────┘
                             │              │
              ┌──────────────▼─┐          ┌─▼────────────────────┐
              │ Refund Ops &   │          │ Policy Knowledge &   │
              │ Guardrails     │          │ Decision Engine      │
              │                │          │ (src/engine/,        │
              │ • Auth / RBAC  │          │  src/retrieval/,     │
              │ • Policy v0.4  │          │  src/ingestion/)     │
              │ • Approvals    │          │                      │
              │ • Simulator    │          │ • Centralized OpenAI │
              │ • SHA-256 Audit│          │   (src/llm/)         │
              └──────┬─────────┘          └─┬─────────────┬──────┘
                     │                      │             │
              ┌──────▼──────┐        ┌──────▼──────┐ ┌────▼──────┐
              │   SQLite    │        │ Neo4j Aura  │ │  OpenAI   │
              │  (WAL mode) │        │ (Graph +    │ │  API      │
              │  8 tables   │        │  Vector +   │ │(gpt-4o-   │
              │             │        │  Full-text) │ │ mini)     │
              └─────────────┘        └─────────────┘ └───────────┘
```

## 1. How the Four Core Systems Interact

- **React Frontend (`frontend/`):** Talks *only* to FastAPI over `/api/v1/*` and `/health/*`. Never connects directly to SQLite or Neo4j, and never holds LLM or database credentials.
- **FastAPI Backend (`src/api/`):** Enforces JWT auth, 6-role RBAC, Anti-IDOR ownership checks, segregation of duties (SoD), input validation, and file upload safety on every request.
- **SQLite (`hackathon.db`, WAL mode):** Authoritative store for operational records — `users`, `customers`, `payments`, `refund_cases`, `approval_requests`, `audit_events` (append-only SHA-256 chain), `idempotency_keys`, `synthetic_test_cases`, and `ingestion_jobs`.
- **Neo4j Aura (`src/knowledge_graph/`, `src/retrieval/`):** Stores policy `Document`s, `Chunk`s (with 384-dim MiniLM embeddings), extracted `BankingEntity` nodes, bounded relationships (`APPLIES_TO`, `HAS_CONDITION`, `HAS_TAT`, `REQUIRES_STATUS`, `GOVERNED_BY`, `RELATED_TO`), and `FIBOClass` ontology alignments. Never stores customer or payment master records.

## 2. Document Ingestion Flow

1. An `OPS_MANAGER` or `COMPLIANCE_OFFICER` uploads a PDF, DOCX, XLSX, or XLSM via `POST /api/v1/policies/ingest/async` (or runs `ingest-policies` CLI).
2. FastAPI validates file type, magic-byte signature, and size (`MAX_POLICY_UPLOAD_MB`), saves it with a safe generated filename in `data/policies/`, and creates an `ingestion_jobs` row in SQLite.
3. `IngestionPipeline` loads text, splits into overlapping chunks (`CHUNK_SIZE`, `CHUNK_OVERLAP`), generates embeddings (`sentence-transformers/all-MiniLM-L6-v2`, 384-dim), and validates the active embedding configuration.
4. `BankingKnowledgeExtractor` calls the centralized OpenAI client (`src/llm/client.py`) with structured `ChunkKnowledge` output, applies deterministic normalization (`_normalize_knowledge()` to reject misclassified currency amounts and fix reversed `GOVERNED_BY`/`APPLIES_TO` directions), and aligns reviewed concepts (`Bank`) to FIBO.
5. `Neo4jKnowledgeStore` idempotently ensures constraints/indexes (`chunk_embedding`, `chunk_text`) and writes `Document`, `Chunk` (including `embedding_provider`/`embedding_model`), `BankingEntity`, relationships, and `FIBOClass` nodes.

## 3. Policy Retrieval Flow (Hybrid RAG)

1. A staff member or `AI_AGENT_SERVICE` asks a question via `POST /api/v1/agent/policy/query`.
2. `InputGuardrail` blocks empty, oversized, prompt-injection, or unauthorized cross-customer queries.
3. `QueryProcessor` (deterministic regex/patterns) extracts intent and searchable terms.
4. `HybridRetriever` executes **both**:
   - **Vector search** on `chunk_embedding` (cosine similarity)
   - **Keyword search** on `chunk_text` (Lucene full-text)
   Each channel fails independently so the pipeline returns `partial_retrieval: true` (`vector_only` or `keyword_only`) instead of crashing if one channel degrades.
5. Candidates are merged with **Reciprocal Rank Fusion (RRF)** (`RETRIEVAL_RRF_CONSTANT`), then enriched via bounded `GraphRetriever` traversal (`GRAPH_TRAVERSAL_DEPTH`, `GRAPH_MAX_*_PER_CHUNK`). Candidate chunks are preserved even if graph context is empty or unavailable.
6. `ContextBuilder` deduplicates chunks inside `RETRIEVAL_CONTEXT_CHAR_BUDGET` and wraps text inside `<untrusted_policy_evidence>` tags.
7. `RefundAnswerModel` calls centralized OpenAI (`src/llm/client.py`) with retry/backoff, refusal/truncation checks, and `OutputGuardrail` citation verification. Honest abstentions map cleanly to `insufficient_evidence`.

## 4. End-to-End Refund Decision Flow

1. Request submitted via **Create Refund** (`POST /api/v1/agent/refunds/orchestrate` or `POST /api/v1/refunds/cases`).
2. `RefundDecisionOrchestrator` looks up payment/customer (PII-masked for AI), checks duplicate open cases, verifies attached evidence PDFs, queries advisory policy RAG (gracefully degrades if offline), and opens/loads the refund case.
3. `DeterministicGuardrailService` runs authoritative Policy v0.4 rules in strict precedence: duplicates → sanctions/corridor/KYC/account/fraud risk → matrix support → purpose overrides → processing windows (with exception overrides) → principal & cumulative FX ceiling → external settlement gate → evidence gate → approval tier assignment.
4. Standardized proposal is saved and approval requests are auto-created for `MAKER_CHECKER`, `OPS_MANAGER`, or `COMPLIANCE_CLEARANCE` tiers.
5. Authorized human reviewers approve/reject with strict segregation of duties (`maker ≠ checker ≠ manager`).
6. For `SETTLED` payments, authorized staff confirm counterparty fund return (`POST /api/v1/refunds/{case_id}/confirm-return`).
7. Authorized staff execute eligible approved cases through the **local refund simulator** (`POST /api/v1/refunds/{case_id}/execute` with `Idempotency-Key`), atomically updating `cumulative_refunded_cents`, closing the case, and appending to the SHA-256 hash-chained `audit_events` log.
