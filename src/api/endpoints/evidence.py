"""
Evidence verification endpoints.
"""
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Form
from schemas.auth import AuthContext
from endpoints.deps import get_current_user
from services.evidence_service import EvidenceService

router = APIRouter()

@router.post("/evidence/verify")
async def verify_evidence_document(
    payment_id: str = Form(..., description="Payment ID"),
    evidence_file: Optional[UploadFile] = File(None, description="PNG/PDF evidence file"),
    evidence_file_name: Optional[str] = Form(None, description="Evidence filename reference"),
    current_user: AuthContext = Depends(get_current_user)
):
    """
    Verify evidence document against payment record.
    
    Accepts PNG/PDF file or filename reference.
    Verifies extracted Transaction ID / Invoice ID / amount / PAID status against DB.
    AI Agent accessible endpoint.
    """
    # Verify payment exists and user is authorized
    from endpoints.deps import get_payment_for_customer
    get_payment_for_customer(payment_id, current_user)
    
    if evidence_file is not None:
        from backend_config import settings as api_settings

        max_bytes = int(api_settings.MAX_EVIDENCE_UPLOAD_MB) * 1024 * 1024
        content = await evidence_file.read(max_bytes + 1)
        return EvidenceService.store_and_verify(
            payment_id,
            evidence_file.filename or "",
            content,
        )
    if evidence_file_name:
        return EvidenceService.verify(payment_id, evidence_file_name)
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="Upload a PDF/PNG or provide a stored evidence filename",
    )