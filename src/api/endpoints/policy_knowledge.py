import logging
from pathlib import Path
import re
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from neo4j.exceptions import ServiceUnavailable
from starlette.concurrency import run_in_threadpool

from src.graph_settings import settings as knowledge_settings
from endpoints.deps import require_roles
from schemas.auth import AuthContext, UserRole
from schemas.policy import (
    PolicyIngestionResponse,
    PolicyQueryRequest,
    PolicyQueryResponse,
    PolicyQueryStatus,
)
from services.policy_knowledge_service import PolicyKnowledgeService

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_POLICY_FILE_BYTES = 25 * 1024 * 1024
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


@router.post(
    "/agent/policy/query",
    response_model=PolicyQueryResponse,
    tags=["agent-policy"],
)
def query_policy(
    request: PolicyQueryRequest,
    current_user: AuthContext = Depends(require_roles(POLICY_QUERY_ROLES)),
) -> PolicyQueryResponse:
    """Return advisory policy retrieval with source citations for agents and staff."""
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
    """Ingest one policy document; only compliance and operations managers may call it."""
    _validate_knowledge_configuration()

    original_filename = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    suffix = Path(original_filename).suffix.lower()
    if suffix not in SUPPORTED_POLICY_SUFFIXES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Supported policy formats are PDF, DOCX, XLSX, and XLSM",
        )

    try:
        content = await file.read(MAX_POLICY_FILE_BYTES + 1)
    finally:
        await file.close()

    if not content:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Policy document is empty",
        )
    if len(content) > MAX_POLICY_FILE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Policy document exceeds the 25 MB limit",
        )
    if not _has_supported_signature(suffix, content):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Policy document content does not match its file type",
        )

    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(original_filename).stem)[:80]
    stored_filename = f"{uuid4().hex}_{stem or 'policy'}{suffix}"
    POLICY_DOCUMENT_DIR.mkdir(parents=True, exist_ok=True)
    path = POLICY_DOCUMENT_DIR / stored_filename
    path.write_bytes(content)
    try:
        result = await run_in_threadpool(PolicyKnowledgeService.ingest_file, path)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except (RuntimeError, ServiceUnavailable) as exc:
        logger.exception("Policy ingestion service is unavailable")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Policy ingestion service is unavailable",
        ) from exc

    logger.info(
        "Policy document ingested",
        extra={
            "actor_user_id": current_user.user_id,
            "stored_filename": stored_filename,
            "record_count": result["records"],
            "chunk_count": result["chunks_indexed"],
        },
    )
    return PolicyIngestionResponse(
        filename=original_filename,
        records=result["records"],
        chunks_indexed=result["chunks_indexed"],
    )
