"""
FastAPI main application with SQLite WAL setup, CORS, and router registration.
"""
import logging
import sqlite3
from contextlib import asynccontextmanager, closing
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend_config import settings
from endpoints import auth, payments, evidence, refunds, approvals, policy_knowledge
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
    try:
        with closing(get_db_connection()) as conn:
            journal_mode = conn.execute("PRAGMA journal_mode=WAL;").fetchone()[0]
            if str(journal_mode).upper() != "WAL":
                raise RuntimeError(f"SQLite journal mode is {journal_mode}, expected WAL")
            schema_path = Path(__file__).resolve().parent / "db" / "schema.sql"
            conn.executescript(schema_path.read_text(encoding="utf-8"))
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

# Bearer-token auth does not need allow_credentials=True with wildcard origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Replace with ["http://localhost:3000", "http://localhost:5173"] if using cookies
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/api/v1", tags=["auth"])
app.include_router(payments.router, prefix="/api/v1", tags=["payments"])
app.include_router(evidence.router, prefix="/api/v1", tags=["evidence"])
app.include_router(refunds.router, prefix="/api/v1", tags=["refunds"])
app.include_router(approvals.router, prefix="/api/v1", tags=["approvals"])
app.include_router(policy_knowledge.router, prefix="/api/v1")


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