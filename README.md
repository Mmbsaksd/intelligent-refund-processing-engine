# Intelligent Refund Processing Engine

A full-stack banking refund operations platform combining a React operations dashboard, a FastAPI backend with deterministic Policy v0.4 guardrails, SQLite operational storage, Neo4j knowledge/vector/full-text search, and centralized OpenAI LLM integration.

## What It Does

Customers and bank operations staff submit and review refund requests against executed payments. The engine:
1. Validates the request deterministically using Policy v0.4 rules (matrix support, jurisdiction/sanctions, fraud risk, purpose overrides, bank business-day windows, cumulative FX ceilings, settlement return confirmation, and evidence gating).
2. Retrieves cited, advisory banking policy guidance from Neo4j using hybrid vector + full-text Reciprocal Rank Fusion (RRF) and bounded knowledge-graph enrichment.
3. Enforces human approval tiers (Maker → Checker → Manager / Compliance Clearance) with strict segregation of duties (SoD).
4. Executes approved refunds **only** through a controlled local simulator and records every action in an append-only SHA-256 hash-chained audit trail.

> **Authority boundary:** The LLM is strictly advisory/explanatory. It can never approve, reject, confirm counterparty returns, or execute a refund.

## Main Features

- **11-Screen React Dashboard:** Login, Operations Dashboard, Payments, Create Refund, Refund Cases, Refund Case Details, Approval Queue, Policy Assistant, Policy Admin, Audit History, and Users & Roles.
- **Role-Based Access Control (6 roles):** `CUSTOMER`, `OPS_MAKER`, `OPS_CHECKER`, `OPS_MANAGER`, `COMPLIANCE_OFFICER`, `AI_AGENT_SERVICE` with JWT authentication and Anti-IDOR checks.
- **Deterministic Refund Guardrails:** Pure-Python Policy v0.4 engine using `Decimal` and integer cents.
- **Hybrid Policy RAG:** Local MiniLM (384-dim) vector search + Neo4j full-text keyword search + RRF fusion + bounded graph enrichment + FIBO alignment + prompt-injection isolation.
- **Resilient Partial Retrieval:** Automatically falls back to healthy channel if vector or keyword search fails.
- **Controlled Ingestion Admin:** Async background upload queue (PDF/DOCX/XLSX/XLSM) backed by SQLite `ingestion_jobs` tracking and read-only Neo4j schema inspection.
- **Centralized OpenAI Integration:** Single client factory (`src/llm/client.py`) with timeout, exponential-backoff retries, structured extraction validation, and refusal/truncation checks.

## Technology Stack

- **Frontend:** React 19, TypeScript, Vite 6, Tailwind CSS 4, React Router, Lucide Icons, Vitest
- **Backend:** Python 3.11+, FastAPI, Pydantic v2, SQLite (WAL mode), `python-jose` (JWT)
- **Knowledge & AI:** Neo4j Aura / 5.18+, `sentence-transformers/all-MiniLM-L6-v2` (384-dim CPU), OpenAI (`gpt-4o-mini` via `langchain-openai`), PyMuPDF, `python-docx`, `openpyxl`, `truststore`

## Architecture & Documentation

- [docs/architecture.md](docs/architecture.md) — Plain-language architecture and end-to-end flows.
- [docs/USER_GUIDE.md](docs/USER_GUIDE.md) — Step-by-step usage guide for every screen.
- [docs/CONFIGURATION.md](docs/CONFIGURATION.md) — Required vs optional `.env` variables and defaults.
- [docs/api-reference.md](docs/api-reference.md) — REST endpoint reference.
- [docs/backend_implementation.md](docs/backend_implementation.md) — Backend services, roles, and data model details.
- [docs/embedding_migration.md](docs/embedding_migration.md) — Safe MiniLM (384-dim) → OpenAI `text-embedding-3-small` (1536-dim) migration runbook.
- [docs/neo4j-graph-model.md](docs/neo4j-graph-model.md) — Neo4j node/relationship model.
- [docs/policy_alignment_gaps.md](docs/policy_alignment_gaps.md) — Historical Policy v0.4 gap review.

## Prerequisites

- **Python** 3.11+ and **`uv`**
- **Node.js** 20+ and **npm**
- **External services for live policy RAG & ingestion:**
  - Neo4j 5.18+ or Neo4j Aura instance
  - OpenAI API key (`OPENAI_API_KEY`)
  *(Core refund operations, guardrails, approvals, simulator, and audit work offline with SQLite only.)*

## Installation

### 1. Backend & Knowledge Dependencies (Windows PowerShell)

```powershell
cd F:\hackthon_working\intelligent-refund-processing-engine
uv sync --extra embeddings --extra api --extra dev --native-tls
```

### 2. Frontend Dependencies

```powershell
cd F:\hackthon_working\intelligent-refund-processing-engine\frontend
npm install
```

## Configuration

Copy `.env.example` to `.env` and fill in your credentials (never commit `.env`):

```powershell
Copy-Item .env.example .env
```

See [docs/CONFIGURATION.md](docs/CONFIGURATION.md) for the full required vs optional variable list.

## Starting the Application

**Terminal 1 — FastAPI Backend:**
```powershell
cd F:\hackthon_working\intelligent-refund-processing-engine
.\.venv\Scripts\python.exe -m uvicorn --app-dir src/api main:app --reload
```

**Terminal 2 — React Frontend:**
```powershell
cd F:\hackthon_working\intelligent-refund-processing-engine\frontend
npm run dev
```

### URLs
- **Frontend UI:** `http://localhost:5173`
- **Backend API:** `http://127.0.0.1:8000`
- **Swagger API Docs:** `http://127.0.0.1:8000/docs`
- **Liveness Probe:** `http://127.0.0.1:8000/health/live`
- **Readiness Probe:** `http://127.0.0.1:8000/health/ready`

Seeded demo accounts (`customer_demo`, `ops_maker`, `ops_checker`, `ops_manager`, `compliance_officer`, `ai_agent_service`) use your configured `DEMO_PASSWORD`.

## Running Tests

```powershell
# Backend, knowledge graph, retrieval, OpenAI client, and E2E refund workflow tests
cd F:\hackthon_working\intelligent-refund-processing-engine
.\.venv\Scripts\python.exe -m compileall -q config src tests
.\.venv\Scripts\python.exe -m pytest -q

# Frontend typecheck, production build, and Vitest
cd F:\hackthon_working\intelligent-refund-processing-engine\frontend
npm run typecheck
npm run build
npm test
```

## Troubleshooting

- **Neo4j Aura TLS error on Windows (`self-signed certificate in certificate chain`):** `src/llm/client.py` automatically injects the OS root CA store via `truststore`. Ensure `truststore` is installed (`--extra api`).
- **`/health/ready` shows `embeddings: not_installed`:** Run `uv sync --extra embeddings --extra api --extra dev --native-tls`.
- **First Policy Assistant query takes ~20–30 seconds:** Cold-start CPU loading of `all-MiniLM-L6-v2`. Subsequent Neo4j queries typically complete in under 400 ms.
- **CORS errors in browser:** Confirm your frontend origin is listed in `BACKEND_CORS_ORIGINS`.
- **Embedding dimension mismatch error:** Do not change `EMBEDDING_PROVIDER` or `EMBEDDING_DIMENSIONS` on a populated database without following [docs/embedding_migration.md](docs/embedding_migration.md).
- **Production startup failure:** When `APP_ENV=production`, `JWT_SECRET` must be at least 32 characters (not the dev default), `SEED_DEMO_DATA` must be `false`, and `BACKEND_CORS_ORIGINS` must not contain `*`.
