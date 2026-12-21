from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from src.ingestion.loaders import load_docx

_API_DIR = str(Path(__file__).resolve().parents[2] / "src" / "api")
if _API_DIR not in sys.path:
    sys.path.insert(0, _API_DIR)

from endpoints.policy_knowledge import _sanitize_error_message  # noqa: E402
from main import app  # noqa: E402


def test_load_docx_rejects_corrupt_file_with_value_error(tmp_path: Path) -> None:
    bad_docx = tmp_path / "corrupt.docx"
    bad_docx.write_bytes(b"PK\x03\x04not-a-valid-docx-archive")
    with pytest.raises(ValueError, match="Invalid or corrupted DOCX file"):
        load_docx(bad_docx)


def test_sanitize_error_message_redacts_secrets() -> None:
    exc = RuntimeError(
        "Failed calling neo4j+s://admin:supersecret@db.example.com with "
        "sk-proj-1234567890abcdef and Bearer tok_abc123456789"
    )
    sanitized = _sanitize_error_message(exc)
    assert "supersecret" not in sanitized
    assert "sk-proj-1234567890abcdef" not in sanitized
    assert "tok_abc123456789" not in sanitized
    assert "[REDACTED]" in sanitized


def test_policy_query_returns_safe_json_on_unexpected_exception() -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        tok = client.post(
            "/api/v1/auth/token",
            data={"username": "ops_manager", "password": "demo-password"},
        )
        assert tok.status_code == 200
        hdr = {"Authorization": f"Bearer {tok.json()['access_token']}"}

        with patch(
            "endpoints.policy_knowledge.PolicyKnowledgeService.query",
            side_effect=KeyError("sk-secret1234567890"),
        ):
            res = client.post(
                "/api/v1/agent/policy/query",
                headers=hdr,
                json={"query": "What is the refund window?", "top_k": 5},
            )
        assert res.status_code == 500
        body = res.json()
        assert "detail" in body
        assert "sk-secret1234567890" not in body["detail"]
        assert "[REDACTED]" in body["detail"]


def test_policy_ingest_corrupt_docx_returns_422() -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        tok = client.post(
            "/api/v1/auth/token",
            data={"username": "ops_manager", "password": "demo-password"},
        )
        assert tok.status_code == 200
        hdr = {"Authorization": f"Bearer {tok.json()['access_token']}"}

        with patch(
            "endpoints.policy_knowledge._validate_knowledge_configuration",
            return_value=None,
        ):
            res = client.post(
                "/api/v1/policies/ingest",
                headers=hdr,
                files={
                    "file": (
                        "corrupt.docx",
                        b"PK\x03\x04corrupt-zip-body",
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    )
                },
            )
        assert res.status_code == 422
        assert "Invalid or corrupted DOCX file" in res.json()["detail"]
