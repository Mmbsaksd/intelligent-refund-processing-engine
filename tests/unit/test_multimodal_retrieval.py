from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.retrieval.pipeline import RetrievalPipeline
from src.retrieval.schemas import RetrievalStatus

_API_DIR = str(Path(__file__).resolve().parents[2] / "src" / "api")
if _API_DIR not in sys.path:
    sys.path.insert(0, _API_DIR)

from main import app  # noqa: E402

_VALID_PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"


class _StubRetriever:
    def retrieve_with_diagnostics(self, query: str, top_k: int = 5):
        return {
            "sources": [
                {
                    "chunk_id": "chk-p04",
                    "text": "P04 merchant refunds are eligible within 15 calendar days.",
                    "locator": "page:1",
                    "source_name": "refund_policy.pdf",
                    "entities": [{"name": "P04", "entity_type": "PaymentRail"}],
                    "relations": [],
                }
            ],
            "diagnostics": {"mode": "hybrid", "partial_retrieval": False},
        }

    def close(self) -> None:
        return None


class _StubVisionModel:
    def __init__(self, vision_summary: str, answer_text: str) -> None:
        self.vision_summary = vision_summary
        self.answer_text = answer_text
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        if self.calls == 1:
            return SimpleNamespace(content=self.vision_summary, response_metadata={})
        return SimpleNamespace(content=self.answer_text, response_metadata={})


def _get_auth_headers(client: TestClient) -> dict[str, str]:
    tok = client.post(
        "/api/v1/auth/token",
        data={"username": "ops_manager", "password": "demo-password"},
    )
    assert tok.status_code == 200
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


def test_multimodal_endpoint_rejects_empty_query_and_no_image() -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        hdr = _get_auth_headers(client)
        res = client.post(
            "/api/v1/agent/policy/query/multimodal",
            headers=hdr,
            data={"query": "   ", "top_k": "5"},
        )
        assert res.status_code == 422


def test_multimodal_endpoint_rejects_unsupported_and_spoofed_images() -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        hdr = _get_auth_headers(client)
        res_ext = client.post(
            "/api/v1/agent/policy/query/multimodal",
            headers=hdr,
            data={"query": "check policy", "top_k": "5"},
            files={"image": ("anim.gif", b"GIF89a...", "image/gif")},
        )
        assert res_ext.status_code == 415

        res_spoof = client.post(
            "/api/v1/agent/policy/query/multimodal",
            headers=hdr,
            data={"query": "check policy", "top_k": "5"},
            files={"image": ("fake.png", b"not-actually-a-png", "image/png")},
        )
        assert res_spoof.status_code == 415


def test_multimodal_endpoint_rejects_oversized_image() -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        hdr = _get_auth_headers(client)
        with patch(
            "endpoints.policy_knowledge._max_query_image_bytes",
            return_value=10,
        ):
            res = client.post(
                "/api/v1/agent/policy/query/multimodal",
                headers=hdr,
                data={"query": "", "top_k": "5"},
                files={"image": ("big.png", _VALID_PNG, "image/png")},
            )
        assert res.status_code == 413


def test_pipeline_execute_multimodal_image_only_and_text_plus_image() -> None:
    model_img_only = _StubVisionModel(
        vision_summary="Receipt for P04 merchant payment of USD 120.",
        answer_text="P04 merchant refunds are eligible within 15 calendar days [S1].",
    )
    pipeline = RetrievalPipeline(
        retriever=_StubRetriever(),
        answer_model=model_img_only,
    )
    res_img_only = pipeline.execute_multimodal(
        query="",
        image_bytes=_VALID_PNG,
        image_mime_type="image/png",
        top_k=5,
    )
    assert res_img_only.status == RetrievalStatus.ANSWERED
    assert "[S1]" in res_img_only.answer
    assert res_img_only.diagnostics["multimodal"] is True

    model_both = _StubVisionModel(
        vision_summary="Receipt showing P04 merchant charge.",
        answer_text="Based on the receipt and policy, P04 refunds are eligible within 15 calendar days [S1].",
    )
    pipeline_both = RetrievalPipeline(
        retriever=_StubRetriever(),
        answer_model=model_both,
    )
    res_both = pipeline_both.execute_multimodal(
        query="Is this P04 payment eligible for a refund?",
        image_bytes=_VALID_PNG,
        image_mime_type="image/png",
        top_k=5,
    )
    assert res_both.status == RetrievalStatus.ANSWERED
    assert "[S1]" in res_both.answer


def test_pipeline_execute_multimodal_blank_image_only_returns_insufficient_evidence() -> None:
    model = _StubVisionModel(vision_summary="NO_READABLE_CONTENT", answer_text="")
    pipeline = RetrievalPipeline(retriever=_StubRetriever(), answer_model=model)
    res = pipeline.execute_multimodal(
        query="",
        image_bytes=_VALID_PNG,
        image_mime_type="image/png",
        top_k=5,
    )
    assert res.status == RetrievalStatus.INSUFFICIENT_EVIDENCE
