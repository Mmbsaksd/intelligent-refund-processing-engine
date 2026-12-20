# Embedding Model Migration Guide: MiniLM (384-dim) → OpenAI `text-embedding-3-small` (1536-dim)

**Current active default:** `EMBEDDING_PROVIDER=huggingface`, `EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2`, `EMBEDDING_DIMENSIONS=384`.

> **Warning:** Never change `EMBEDDING_PROVIDER` or `EMBEDDING_DIMENSIONS` in `.env` alone against a populated Neo4j database. Query embeddings and stored chunk embeddings must come from the exact same model and dimension.

## Safe Migration Procedure (Zero Data Loss)

1. **Snapshot / Backup:** Export existing `:Document`, `:Chunk` (text/metadata), `:BankingEntity`, and `:FIBOClass` counts via `GET /api/v1/policies/graph/status`. Keep original source files in `data/policies/`.
2. **Create a versioned staging index (recommended) or schedule maintenance window:**
   - Option A (Blue/Green): Create a new vector index `chunk_embedding_openai_1536` (`vector.dimensions: 1536`, cosine) and write `c.embedding_openai_1536` before switching `VECTOR_SEARCH_QUERY`.
   - Option B (Maintenance window): Stop ingestion & query traffic, drop `chunk_embedding` (384-dim), and recreate with `1536` dimensions.
3. **Update `.env` consistently:**
   ```env
   EMBEDDING_PROVIDER=openai
   EMBEDDING_DIMENSIONS=1536
   OPENAI_EMBEDDING_MODEL=text-embedding-3-small
   OPENAI_EMBEDDING_DIMENSIONS=1536
   ```
4. **Re-embed ALL existing chunks** (in batches) using `src.ingestion.embeddings.get_embeddings()`, setting `c.embedding`, `c.embedding_provider = 'openai'`, and `c.embedding_model = 'text-embedding-3-small'`.
5. **Verify compatibility (read-only):** Run `Neo4jKnowledgeStore().check_embedding_compatibility()` and confirm `compatible: true`, `stored_dimensions: [1536]`, `stored_models: ["text-embedding-3-small"]`, and `chunk_embedding` is `ONLINE`.
6. **Smoke test:** Execute vector, keyword, hybrid RRF, and Policy Assistant queries; compare Recall@K and latency against MiniLM baseline.

## Rollback Procedure

1. Restore `.env` to:
   ```env
   EMBEDDING_PROVIDER=huggingface
   EMBEDDING_DIMENSIONS=384
   EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
   ```
2. Point queries back to the 384-dim index (Option A) or recreate `chunk_embedding` with `vector.dimensions: 384` and re-embed all chunks from source text with MiniLM (Option B).
3. Verify `check_embedding_compatibility()` returns `compatible: true`.
