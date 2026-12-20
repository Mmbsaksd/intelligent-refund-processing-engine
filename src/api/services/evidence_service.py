import re
import secrets
from io import BytesIO
from pathlib import Path
from typing import Any

from backend_config import settings
from services.payment_service import PaymentService

MAX_EVIDENCE_BYTES = 10 * 1024 * 1024


class EvidenceService:
    @staticmethod
    def store_and_verify(
        payment_id: str,
        file_name: str,
        content: bytes,
    ) -> dict[str, Any]:
        if not PaymentService.get_payment_details(payment_id):
            return {"payment_id": payment_id, "verified": False, "reason": "Payment not found"}
        if not content or len(content) > MAX_EVIDENCE_BYTES:
            return {"verified": False, "reason": "Evidence must be between 1 byte and 10 MB"}
        extension = Path(file_name).suffix.lower()
        if extension not in {".pdf", ".png"}:
            return {"verified": False, "reason": "Only PDF and PNG evidence is accepted"}
        valid_signature = (
            content.startswith(b"%PDF-")
            if extension == ".pdf"
            else content.startswith(b"\x89PNG\r\n\x1a\n")
        )
        if not valid_signature:
            return {"verified": False, "reason": "Evidence file content does not match its format"}
        directory = Path(settings.EVIDENCE_DIR)
        directory.mkdir(parents=True, exist_ok=True)
        evidence_ref = f"{secrets.token_urlsafe(18)}{extension}"
        destination = directory / evidence_ref
        destination.write_bytes(content)
        result = EvidenceService.verify(payment_id, evidence_ref)
        result["evidence_file_name"] = evidence_ref
        return result

    @staticmethod
    def verify(
        payment_id: str,
        evidence_file_name: str,
    ) -> dict[str, Any]:
        if Path(evidence_file_name).name != evidence_file_name:
            return {"verified": False, "reason": "Invalid evidence filename"}
        path = Path(settings.EVIDENCE_DIR) / evidence_file_name
        try:
            resolved_path = path.resolve(strict=True)
            resolved_path.relative_to(Path(settings.EVIDENCE_DIR).resolve())
        except (FileNotFoundError, ValueError):
            return {"verified": False, "reason": "Evidence file not found"}
        if resolved_path.stat().st_size > MAX_EVIDENCE_BYTES:
            return {"verified": False, "reason": "Evidence exceeds the 10 MB limit"}

        if resolved_path.suffix.lower() == ".png":
            return {
                "payment_id": payment_id,
                "verified": False,
                "reason": "PNG evidence requires OCR; it was not treated as verified",
            }
        try:
            from pypdf import PdfReader

            text = "\n".join(
                page.extract_text() or ""
                for page in PdfReader(BytesIO(resolved_path.read_bytes())).pages
            )
        except Exception as exc:
            return {
                "payment_id": payment_id,
                "verified": False,
                "reason": f"Unable to read PDF evidence: {type(exc).__name__}",
            }

        payment = PaymentService.get_payment_details(payment_id)
        if not payment:
            return {"payment_id": payment_id, "verified": False, "reason": "Payment not found"}
        amount = f"{payment.amount_cents / 100:,.2f}"
        amount_matches = re.search(
            rf"(?<![\d.])(?:{re.escape(amount)}|{re.escape(amount.replace(',', ''))})(?!\d)",
            text,
        ) is not None
        transaction_matches = payment_id.casefold() in text.casefold()
        status_matches = payment.payment_status.upper() in {"PAID", "COMPLETED", "SETTLED"} and bool(
            re.search(r"\b(PAID|COMPLETED|SETTLED)\b", text, re.IGNORECASE)
        )
        return {
            "payment_id": payment_id,
            "verified": transaction_matches and amount_matches and status_matches,
            "matches": {
                "transaction_id": transaction_matches,
                "amount": amount_matches,
                "status": status_matches,
            },
            "message": "Evidence matches the payment" if transaction_matches and amount_matches and status_matches
            else "Evidence does not match all required payment fields",
        }
