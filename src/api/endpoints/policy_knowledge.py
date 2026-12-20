from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile, status
from neo4j.exceptions import ServiceUnavailable
from starlette.concurrency import run_in_threadpool

from backend_config import settings as api_settings
from db.connection import get_db_connection
from endpoints.deps import require_roles
from schemas.auth import AuthContext, UserRole
from schemas.policy import (
    PolicyIngestionJob,
    PolicyIngestionResponse,
    PolicyQueryRequest,
    PolicyQueryResponse,
    PolicyQueryStatus,
)
from services.policy_knowledge_service import PolicyKnowledgeService
from src.graph_settings import settings as knowledge_settings

logger = logging.getLogger(__name__)
router = APIRouter()

def _max_policy_file_bytes() -> int:
    return int(api_settings.MAX_POLICY_UPLOAD_MB) * 1024 * 1024


MAX_POLICY_FILE_BYTES = _max_policy_file_bytes()
SUPPORTED_POLICY_SUFFIXES = {".pdf", ".docx", ".xlsx", ".xlsm"}
POLICY_DOCUMENT_DIR = Path(__file__).resolve().parents[3] / "data" / "policies"
POLICY_QUERY_ROLES = [
    UserRole.AI_AGENT_SERVICE,
    UserRole.OPS_MAKER,
    UserRole.OPS_CHECKER,
    UserRole.OPS_MANAGER,
    UserRole.COMPLIANCE_OFFICER,
]
POLICY_INGEST_ROLES = [
    UserRole.OPS_MANAGER,
    UserRole.COMPLIANCE_OFFICER,
]


def _validate_knowledge_configuration() -> None:
    if not knowledge_settings.neo4j_password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Policy knowledge service is not configured with Neo4j credentials",
        )
    try:
        knowledge_settings.validate_llm_credentials()
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc


def _has_supported_signature(suffix: str, content: bytes) -> bool:
    if suffix == ".pdf":
        return content.startswith(b"%PDF-")
    return content.startswith(b"PK\x03\x04")


def _save_policy_upload(original_filename: str, suffix: str, content: bytes) -> tuple[str, Path]:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(original_filename).stem)[:80]
    stored_filename = f"{uuid4().hex}_{stem or 'policy'}{suffix}"
    POLICY_DOCUMENT_DIR.mkdir(parents=True, exist_ok=True)
    path = POLICY_DOCUMENT_DIR / stored_filename
    path.write_bytes(content)
    return stored_filename, path


def _create_ingestion_job(
    job_id: str,
    filename: str,
    stored_filename: str,
    actor_user_id: str,
    initial_status: str,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO ingestion_jobs
                (job_id, filename, stored_filename, actor_user_id, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (job_id, filename, stored_filename, actor_user_id, initial_status, now, now),
        )
        conn.commit()
    finally:
        conn.close()


def _update_ingestion_job(
    job_id: str,
    *,
    job_status: str,
    records: int = 0,
    chunks_indexed: int = 0,
    error_message: str | None = None,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db_connection()
    try:
        conn.execute(
            """
            UPDATE ingestion_jobs
            SET status = ?, records = ?, chunks_indexed = ?, error_message = ?, updated_at = ?
            WHERE job_id = ?
            """,
            (job_status, records, chunks_indexed, error_message, now, job_id),
        )
        conn.commit()
    finally:
        conn.close()


def _run_background_ingestion(job_id: str, path: Path) -> None:
    _update_ingestion_job(job_id, job_status="RUNNING")
    try:
        result = PolicyKnowledgeService.ingest_file(path)
        _update_ingestion_job(
            job_id,
            job_status="COMPLETED",
            records=int(result["records"]),
            chunks_indexed=int(result["chunks_indexed"]),
        )
    except Exception as exc:
        logger.exception("Background policy ingestion failed for job %s", job_id)
        _update_ingestion_job(
            job_id,
            job_status="FAILED",
            error_message=f"{type(exc).__name__}: {str(exc)[:300]}",
        )


async def _validate_and_read_upload(file: UploadFile) -> tuple[str, str, bytes]:
    original_filename = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    suffix = Path(original_filename).suffix.lower()
    if suffix not in SUPPORTED_POLICY_SUFFIXES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Supported policy formats are PDF, DOCX, XLSX, and XLSM",
        )
    max_bytes = _max_policy_file_bytes()
    try:
        content = await file.read(max_bytes + 1)
    finally:
        await file.close()

    if not content:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Policy document is empty",
        )
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Policy document exceeds the {api_settings.MAX_POLICY_UPLOAD_MB} MB limit",
        )
    if not _has_supported_signature(suffix, content):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Policy document content does not match its file type",
        )
    return original_filename, suffix, content


@router.post(
    "/agent/policy/query",
    response_model=PolicyQueryResponse,
    tags=["agent-policy"],
)
def query_policy(
    request: PolicyQueryRequest,
    current_user: AuthContext = Depends(require_roles(POLICY_QUERY_ROLES)),
) -> PolicyQueryResponse:
    """Return advisory policy retrieval with source citations and diagnostics."""
    _validate_knowledge_configuration()
    try:
        result = PolicyKnowledgeService.query(
            request.query,
            request.top_k,
            authorization_context={
                "user_id": current_user.user_id,
                "role": current_user.role.value,
            },
        )
    except (RuntimeError, ServiceUnavailable) as exc:
        logger.exception("Policy retrieval service is unavailable")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Policy retrieval service is unavailable",
        ) from exc
    return PolicyQueryResponse(
        status=PolicyQueryStatus(result["status"]),
        answer=result["answer"],
        sources=result["sources"],
        advisory=True,
        retrieval_mode=result.get("retrieval_mode", "hybrid"),
        partial_retrieval=bool(result.get("partial_retrieval", False)),
        diagnostics=result.get("diagnostics") or {},
    )


@router.post(
    "/policies/ingest",
    response_model=PolicyIngestionResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["policy-ingestion"],
)
async def ingest_policy_document(
    file: UploadFile = File(...),
    current_user: AuthContext = Depends(require_roles(POLICY_INGEST_ROLES)),
) -> PolicyIngestionResponse:
    """Synchronously ingest one policy document using the existing ingestion pipeline."""
    _validate_knowledge_configuration()
    original_filename, suffix, content = await _validate_and_read_upload(file)
    stored_filename, path = _save_policy_upload(original_filename, suffix, content)
    job_id = f"ING-{uuid4().hex[:12].upper()}"
    _create_ingestion_job(job_id, original_filename, stored_filename, current_user.user_id, "RUNNING")
    try:
        result = await run_in_threadpool(PolicyKnowledgeService.ingest_file, path)
    except ValueError as exc:
        _update_ingestion_job(job_id, job_status="FAILED", error_message=str(exc)[:300])
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except (RuntimeError, ServiceUnavailable) as exc:
        _update_ingestion_job(
            job_id, job_status="FAILED", error_message=f"{type(exc).__name__}: {str(exc)[:300]}"
        )
        logger.exception("Policy ingestion service is unavailable")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Policy ingestion service is unavailable",
        ) from exc

    _update_ingestion_job(
        job_id,
        job_status="COMPLETED",
        records=int(result["records"]),
        chunks_indexed=int(result["chunks_indexed"]),
    )
    return PolicyIngestionResponse(
        filename=original_filename,
        records=result["records"],
        chunks_indexed=result["chunks_indexed"],
        job_id=job_id,
        status="COMPLETED",
    )


@router.post(
    "/policies/ingest/async",
    response_model=PolicyIngestionJob,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["policy-ingestion"],
)
async def ingest_policy_document_async(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    current_user: AuthContext = Depends(require_roles(POLICY_INGEST_ROLES)),
) -> PolicyIngestionJob:
    """Queue a policy document ingestion job without blocking the request thread."""
    _validate_knowledge_configuration()
    original_filename, suffix, content = await _validate_and_read_upload(file)
    stored_filename, path = _save_policy_upload(original_filename, suffix, content)
    job_id = f"ING-{uuid4().hex[:12].upper()}"
    _create_ingestion_job(job_id, original_filename, stored_filename, current_user.user_id, "QUEUED")
    background_tasks.add_task(_run_background_ingestion, job_id, path)
    now = datetime.now(timezone.utc).isoformat()
    return PolicyIngestionJob(
        job_id=job_id,
        filename=original_filename,
        actor_user_id=current_user.user_id,
        status="QUEUED",
        created_at=now,
        updated_at=now,
    )


@router.get(
    "/policies/jobs",
    response_model=list[PolicyIngestionJob],
    tags=["policy-ingestion"],
)
def list_ingestion_jobs(
    current_user: AuthContext = Depends(require_roles(POLICY_QUERY_ROLES)),
) -> list[PolicyIngestionJob]:
    """Return policy ingestion job history."""
    del current_user
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT job_id, filename, actor_user_id, status, records, chunks_indexed, "
            "error_message, created_at, updated_at "
            "FROM ingestion_jobs ORDER BY created_at DESC LIMIT 100"
        ).fetchall()
        return [PolicyIngestionJob(**dict(row)) for row in rows]
    finally:
        conn.close()


@router.get(
    "/policies/jobs/{job_id}",
    response_model=PolicyIngestionJob,
    tags=["policy-ingestion"],
)
def get_ingestion_job(
    job_id: str,
    current_user: AuthContext = Depends(require_roles(POLICY_QUERY_ROLES)),
) -> PolicyIngestionJob:
    """Fetch status of a single ingestion job."""
    del current_user
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT job_id, filename, actor_user_id, status, records, chunks_indexed, "
            "error_message, created_at, updated_at "
            "FROM ingestion_jobs WHERE job_id = ?",
            (job_id,),
        ).fetchone()
        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Ingestion job not found",
            )
        return PolicyIngestionJob(**dict(row))
    finally:
        conn.close()


@router.get("/policies/graph/status", tags=["policy-ingestion"])
def get_graph_status(
    current_user: AuthContext = Depends(require_roles(POLICY_QUERY_ROLES)),
) -> dict[str, Any]:
    """Read-only Neo4j schema, index, and node/relationship count inspection."""
    del current_user
    if not knowledge_settings.neo4j_password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Neo4j credentials are not configured",
        )
    try:
        return PolicyKnowledgeService.inspect_graph_schema()
    except Exception as exc:
        logger.exception("Neo4j graph status check failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Unable to inspect Neo4j graph: {type(exc).__name__}",
        ) from exc
