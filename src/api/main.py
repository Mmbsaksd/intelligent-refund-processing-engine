"""
FastAPI main application with SQLite WAL setup, CORS, and router registration.
"""
import logging
import sqlite3
import sys
from contextlib import asynccontextmanager, closing
from pathlib import Path

_API_DIR = str(Path(__file__).resolve().parent)
if _API_DIR not in sys.path:
    sys.path.insert(0, _API_DIR)

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend_config import settings
from routes import api_router
from db.connection import get_db_connection
from scripts.load_data import seed_demo_data

logger = logging.getLogger(__name__)
REQUIRED_TABLES = {
    "users", "customers", "payments", "refund_cases", 
    "approval_requests", "audit_events", "idempotency_keys"
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize the persistent schema and verify WAL mode."""
    settings.validate_runtime_security()
    try:
        with closing(get_db_connection()) as conn:
            journal_mode = conn.execute("PRAGMA journal_mode=WAL;").fetchone()[0]
            if str(journal_mode).upper() != "WAL":
                raise RuntimeError(f"SQLite journal mode is {journal_mode}, expected WAL")
            schema_path = Path(__file__).resolve().parent / "db" / "schema.sql"
            conn.executescript(schema_path.read_text(encoding="utf-8"))
            columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(refund_cases)").fetchall()
            }
            if "return_funds_confirmed" not in columns:
                conn.execute(
                    "ALTER TABLE refund_cases "
                    "ADD COLUMN return_funds_confirmed INTEGER DEFAULT 0 "
                    "CHECK (return_funds_confirmed IN (0, 1))"
                )
            if settings.SEED_DEMO_DATA and settings.APP_ENV.strip().lower() not in {"production", "prod"}:
                seed_demo_data(conn)
            conn.commit()
            logger.info("SQLite WAL mode and schema verified")
    except sqlite3.Error:
        logger.exception("Database initialization failed")
        raise

    yield
    logger.info("Shutting down application...")


app = FastAPI(
    title="Intelligent Refund Processing Engine API",
    description="Enterprise backend for AI-powered refund processing with RBAC and deterministic guardrails",
    version="1.0.0",
    lifespan=lifespan,
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Log full traceback to backend terminal and return a safe JSON error."""
    logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "detail": f"Internal server error ({type(exc).__name__}). Check backend logs for details."
        },
    )

# Configure CORS allowlist from BACKEND_CORS_ORIGINS
cors_origins = [
    origin.strip()
    for origin in settings.BACKEND_CORS_ORIGINS.split(",")
    if origin.strip()
] or ["http://localhost:5173", "http://127.0.0.1:5173"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)


@app.get("/health/live", tags=["health"])
def health_live():
    """Lightweight liveness probe."""
    return {"status": "alive", "service": "refund-processing-backend"}


@app.get("/health/ready", tags=["health"])
def health_ready():
    """Readiness probe reporting SQLite, Neo4j, embeddings, and LLM status without exposing secrets."""
    from src.graph_settings import settings as knowledge_settings

    components: dict[str, dict[str, object]] = {}

    # 1. SQLite
    try:
        with closing(get_db_connection()) as conn:
            conn.execute("SELECT 1").fetchone()
            rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            existing_tables = {row[0] for row in rows}
            missing = sorted(REQUIRED_TABLES - existing_tables)
        components["sqlite"] = {
            "status": "ready" if not missing else "degraded",
            "missing_tables": missing,
        }
    except Exception as exc:
        components["sqlite"] = {"status": "error", "error": type(exc).__name__}

    # 2. Neo4j connectivity (read-only)
    if not knowledge_settings.neo4j_password:
        components["neo4j"] = {"status": "not_configured"}
    else:
        try:
            from src.knowledge_graph.store import Neo4jKnowledgeStore

            store = Neo4jKnowledgeStore()
            try:
                store.verify_connection()
                schema = store.inspect_schema()
                components["neo4j"] = {
                    "status": "ready",
                    "has_chunk_vector_index": schema["has_chunk_vector_index"],
                    "chunk_vector_index_state": schema.get("chunk_vector_index_state"),
                    "has_chunk_fulltext_index": schema["has_chunk_fulltext_index"],
                    "chunk_fulltext_index_state": schema.get("chunk_fulltext_index_state"),
                    "vector_dimension_compatible": schema["vector_dimension_compatible"],
                }
            finally:
                store.close()
        except Exception as exc:
            components["neo4j"] = {"status": "unavailable", "error": type(exc).__name__}

    # 3. Embeddings dependency availability (supports huggingface default and openai)
    try:
        import importlib.util

        active_provider = knowledge_settings.embedding_provider
        if active_provider == "openai":
            emb_ready = bool(knowledge_settings.openai_api_key)
            components["embeddings"] = {
                "status": "ready" if emb_ready else "not_configured",
                "provider": "openai",
                "model": knowledge_settings.openai_embedding_model,
                "dimensions": knowledge_settings.openai_embedding_dimensions,
            }
        else:
            has_hf = importlib.util.find_spec("langchain_huggingface") is not None
            has_st = importlib.util.find_spec("sentence_transformers") is not None
            components["embeddings"] = {
                "status": "ready" if (has_hf and has_st) else "not_installed",
                "provider": "huggingface",
                "model": knowledge_settings.embedding_model,
                "dimensions": knowledge_settings.embedding_dimensions,
            }
    except Exception as exc:
        components["embeddings"] = {"status": "error", "error": type(exc).__name__}

    # 4. LLM provider configuration (never expose key values)
    try:
        summary = knowledge_settings.llm_config_summary()
        provider = summary["active_provider"]
        components["llm"] = {
            "status": "configured" if provider else "not_configured",
            "provider": provider,
            "openai_model": summary["openai_model"],
            "openai_timeout_seconds": summary["openai_timeout_seconds"],
            "openai_max_retries": summary["openai_max_retries"],
        }
    except Exception:
        components["llm"] = {"status": "not_configured"}

    sqlite_ok = components["sqlite"]["status"] == "ready"
    overall = "ready" if sqlite_ok else "not_ready"
    return JSONResponse(
        status_code=200 if sqlite_ok else 503,
        content={
            "status": overall,
            "policy_version": settings.POLICY_VERSION,
            "service": "refund-processing-backend",
            "components": components,
        },
    )


@app.get("/health", tags=["health"])
def health_check():
    """Sync health check (runs in FastAPI threadpool) verifying DB and schema readiness."""
    try:
        with closing(get_db_connection()) as conn:
            db_ok = conn.execute("SELECT 1").fetchone()[0] == 1
            rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            existing_tables = {row[0] for row in rows}
            missing_tables = sorted(REQUIRED_TABLES - existing_tables)
            tables_ready = len(missing_tables) == 0

        payload = {
            "status": "healthy" if (db_ok and tables_ready) else "degraded",
            "database": "connected" if db_ok else "disconnected",
            "tables_ready": tables_ready,
            "missing_tables": missing_tables,
            "policy_version": settings.POLICY_VERSION,
            "service": "refund-processing-backend",
        }
        status_code = 200 if (db_ok and tables_ready) else 503
        return JSONResponse(content=payload, status_code=status_code)
    except Exception as exc:
        logger.exception("Health check failed")
        return JSONResponse(
            content={
                "status": "unhealthy",
                "error": str(exc),
                "policy_version": settings.POLICY_VERSION,
                "service": "refund-processing-backend",
            },
            status_code=503,
        )


@app.get("/", tags=["root"])
def root():
    return {
        "message": "Intelligent Refund Processing Engine API",
        "version": "1.0.0",
        "policy_version": settings.POLICY_VERSION,
        "docs": "/docs",
        "redoc": "/redoc",
    }