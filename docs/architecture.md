# Architecture Overview

The Intelligent Refund Processing Engine is split into two independent subsystems that share a common policy domain.

**Subsystem 1 — Knowledge Pipeline** ingests bank policy documents, embeds them, and stores them as a vector + graph index in Neo4j. It answers natural-language questions about refund policy using hybrid retrieval and an LLM.

**Subsystem 2 — Refund API** is a FastAPI backend that processes actual refund requests. It enforces Policy v0.4 rules deterministically (no LLM involved) and exposes a REST API for human operators and an AI agent service account.

```
┌─────────────────────────────────────────────────────────────────┐
│                    Policy Documents (PDF/DOCX/XLSX)             │
└──────────────────────────────┬──────────────────────────────────┘
                               │
                    ┌──────────▼──────────┐
                    │  Ingestion Pipeline  │
                    │  src/ingestion/      │
                    │  - Load & parse      │
                    │  - Chunk text        │
                    │  - Embed (HuggingFace│
                    │  - LLM extract KG    │
                    └──────────┬──────────┘
                               │
                    ┌──────────▼──────────┐
                    │      Neo4j           │
                    │  - Chunk nodes       │
                    │  - Vector index      │
                    │  - BankingEntity KG  │
                    └──────────┬──────────┘
                               │
                    ┌──────────▼──────────┐
                    │  Retrieval Pipeline  │
                    │  src/retrieval/      │
                    │  - Hybrid search     │
                    │  - Graph context     │
                    │  - LLM answer        │
                    └─────────────────────┘

┌─────────────────────────────────────────────────────────────────┐
│                       Refund API (FastAPI)                      │
│  src/api/                                                       │
│                                                                 │
│  ┌────────────┐  ┌──────────────┐  ┌────────────────────────┐  │
│  │  Auth/RBAC │  │  Guardrail   │  │  Approval Workflow      │  │
│  │  JWT + 6   │  │  Engine      │  │  Maker → Checker →     │  │
│  │  roles     │  │  Pure Python │  │  Manager → Compliance  │  │
│  └────────────┘  └──────────────┘  └────────────────────────┘  │
│                                                                 │
│  ┌────────────────────────────────────────────────────────────┐ │
│  │             SQLite (WAL mode) — 7 tables                   │ │
│  │  users · customers · payments · refund_cases               │ │
│  │  approval_requests · audit_events · idempotency_keys       │ │
│  └────────────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────┘
```

The two subsystems are intentionally decoupled. The Knowledge Pipeline answers "what does the policy say?" questions. The Refund API enforces those policy rules mechanically when processing a live refund case.
