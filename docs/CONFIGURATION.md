# Configuration Guide

All operational settings are loaded from the repository-root `.env` file via Pydantic Settings (`src/graph_settings.py` and `src/api/backend_config.py`). See `.env.example` for a ready-to-copy template with safe placeholder values.

> **Security:** Never commit `.env` or paste real API keys/passwords into source files or documentation.

## Required Variables

| Variable | Purpose | Default / Example |
|---|---|---|
| `NEO4J_URI` | Neo4j Bolt or Aura URI (`neo4j+s://...`) | `bolt://localhost:7687` |
| `NEO4J_USERNAME` | Neo4j username | `neo4j` |
| `NEO4J_PASSWORD` | Neo4j password *(required for policy RAG & ingestion)* | — |
| `NEO4J_DATABASE` | Target Neo4j database name | `neo4j` |
| `OPENAI_API_KEY` | OpenAI API key *(required for entity extraction & Policy Assistant)* | — |
| `JWT_SECRET` | Signing secret for JWT tokens *(must be >= 32 random chars in production)* | Dev-only placeholder |

## Optional Variables (Sensible Defaults Provided)

### LLM & Reliability

| Variable | Purpose | Default |
|---|---|---|
| `LLM_PROVIDER` | `openai`, `gemini`, or `auto` | `auto` (`.env.example`: `openai`) |
| `OPENAI_MODEL` | Chat model used for extraction & answers | `gpt-4o-mini` |
| `OPENAI_TIMEOUT_SECONDS` | Per-request OpenAI timeout (`> 0`) | `30` |
| `OPENAI_MAX_RETRIES` | Retries on transient errors (`0–10`) | `3` |
| `OPENAI_RETRY_BASE_DELAY_SECONDS` | Exponential backoff base delay (`> 0`) | `0.5` |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | Optional fallback provider | Unset / `gemini-3.5-flash-lite` |

### Embeddings & Chunking

> **Warning:** Do not change `EMBEDDING_PROVIDER` or `EMBEDDING_DIMENSIONS` on a populated database without following [embedding_migration.md](embedding_migration.md).

| Variable | Purpose | Default |
|---|---|---|
| `EMBEDDING_PROVIDER` | `huggingface` or `openai` | `huggingface` |
| `EMBEDDING_MODEL` | Local sentence-transformers model | `sentence-transformers/all-MiniLM-L6-v2` |
| `EMBEDDING_DEVICE` | Torch device (`cpu` or `cuda`) | `cpu` |
| `EMBEDDING_DIMENSIONS` | Vector dimension stored in Neo4j | `384` |
| `EMBEDDING_BATCH_SIZE` | Embedding batch size (`1–512`) | `32` |
| `OPENAI_EMBEDDING_MODEL` | Model used when `EMBEDDING_PROVIDER=openai` | `text-embedding-3-small` |
| `OPENAI_EMBEDDING_DIMENSIONS` | Required dimension for OpenAI embeddings | `1536` |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | Chunk characters (`overlap < size`) | `900` / `150` |

### Retrieval & Graph Bounds

| Variable | Purpose | Default |
|---|---|---|
| `RETRIEVAL_MAX_QUERY_LENGTH` | Max query length accepted | `2000` |
| `RETRIEVAL_DEFAULT_TOP_K` | Default result count | `5` |
| `RETRIEVAL_MAX_TOP_K` | Hard upper limit on `top_k` | `50` |
| `RETRIEVAL_VECTOR_TOP_K` | Optional vector-channel limit override | Unset (uses query `top_k`) |
| `RETRIEVAL_KEYWORD_TOP_K` | Optional keyword-channel limit override | Unset (uses query `top_k`) |
| `RETRIEVAL_FULLTEXT_MAX_TERMS` | Max quoted terms in full-text query (`1–128`) | `32` |
| `RETRIEVAL_RRF_CONSTANT` | Reciprocal Rank Fusion constant (`k`) | `60` |
| `RETRIEVAL_CONTEXT_CHAR_BUDGET` | Max context characters passed to LLM | `12000` |
| `GRAPH_TRAVERSAL_DEPTH` | Relationship hop depth (`1–3`) | `1` |
| `GRAPH_MAX_ENTITIES_PER_CHUNK` | Max entities per chunk (`1–200`) | `25` |
| `GRAPH_MAX_RELATIONS_PER_CHUNK` | Max relationships per chunk (`1–500`) | `40` |
| `GRAPH_MAX_ALIGNMENTS_PER_CHUNK` | Max FIBO alignments per chunk (`1–100`) | `15` |

### Backend API, Database & Frontend

| Variable | Purpose | Default |
|---|---|---|
| `APP_ENV` | `development`, `test`, or `production` | `development` |
| `SEED_DEMO_DATA` | Seed demo RBAC accounts on startup (blocked in `production`) | `true` |
| `DEMO_PASSWORD` | Password for seeded local demo accounts | `demo-password` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | JWT lifetime (`1–10080`) | `480` |
| `DB_PATH` | SQLite operational database file path | `src/api/hackathon.db` |
| `SQLITE_BUSY_TIMEOUT_MS` | SQLite lock wait timeout (`100–60000`) | `5000` |
| `EVIDENCE_DIR` | Safe directory for uploaded evidence | `src/api/evidence` |
| `MAX_POLICY_UPLOAD_MB` | Max policy document size (`1–200`) | `25` |
| `MAX_EVIDENCE_UPLOAD_MB` | Max evidence upload size (`1–100`) | `10` |
| `FRAUD_RISK_THRESHOLD` | Fraud escalation threshold (`0.0–1.0`) | `0.7` |
| `BACKEND_CORS_ORIGINS` | Comma-separated allowed browser origins (`*` rejected in `production`) | `http://localhost:5173,...` |
| `VITE_API_BASE_URL` | Frontend API base URL (unset uses Vite proxy in dev) | `http://127.0.0.1:8000` |

## Production Safety Checks

When `APP_ENV=production` (or `prod`), FastAPI refuses to start if:
- `JWT_SECRET` is empty, equals the dev placeholder, or is shorter than 32 characters.
- `SEED_DEMO_DATA` is `true`.
- `BACKEND_CORS_ORIGINS` contains `*`.
