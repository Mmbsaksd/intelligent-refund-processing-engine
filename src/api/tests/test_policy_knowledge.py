import os

from fastapi.testclient import TestClient

from backend_config import settings as backend_settings
from endpoints import policy_knowledge
from main import app
from services.policy_knowledge_service import PolicyKnowledgeService
from src.retrieval.schemas import RetrievalResponse, RetrievalStatus
from tools.backend_tools import backend_tools, search_refund_policy


def _login(client: TestClient, username: str) -> str:
    response = client.post(
        "/api/v1/auth/token",
        data={
            "username": username,
            "password": os.getenv("DEMO_PASSWORD", "demo-password"),
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def test_ai_agent_can_query_policy_with_sources(monkeypatch):
    monkeypatch.setattr(
        policy_knowledge,
        "_validate_knowledge_configuration",
        lambda: None,
    )
    monkeypatch.setattr(
        PolicyKnowledgeService,
        "query",
        staticmethod(
            lambda query, top_k, authorization_context=None: {
                "answer": "Eligible within the policy window [S1].",
                "status": "answered",
                "sources": [{"chunk_id": "chunk-1", "source_name": "policy.pdf"}],
            }
        ),
    )
    with TestClient(app) as client:
        token = _login(client, "ai_agent_service")
        response = client.post(
            "/api/v1/agent/policy/query",
            headers={"Authorization": f"Bearer {token}"},
            json={"query": "When can a merchant refund be requested?", "top_k": 3},
        )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "answer": "Eligible within the policy window [S1].",
        "status": "answered",
        "sources": [{"chunk_id": "chunk-1", "source_name": "policy.pdf"}],
        "advisory": True,
        "retrieval_mode": "hybrid",
        "partial_retrieval": False,
        "diagnostics": {},
    }


def test_customers_cannot_query_internal_policy_endpoint(monkeypatch):
    monkeypatch.setattr(backend_settings, "DEMO_MODE", False)
    with TestClient(app) as client:
        token = _login(client, "customer_demo")
        response = client.post(
            "/api/v1/agent/policy/query",
            headers={"Authorization": f"Bearer {token}"},
            json={"query": "What is the refund policy?"},
        )

    assert response.status_code == 403


def test_policy_query_returns_service_unavailable_without_neo4j(monkeypatch):
    monkeypatch.setattr(policy_knowledge.knowledge_settings, "neo4j_password", None)
    with TestClient(app) as client:
        token = _login(client, "ai_agent_service")
        response = client.post(
            "/api/v1/agent/policy/query",
            headers={"Authorization": f"Bearer {token}"},
            json={"query": "What is the refund policy?"},
        )

    assert response.status_code == 503
    assert "Neo4j credentials" in response.json()["detail"]


def test_ingestion_is_staff_only_and_returns_ingestion_counts(monkeypatch, tmp_path):
    monkeypatch.setattr(backend_settings, "DEMO_MODE", False)
    monkeypatch.setattr(policy_knowledge, "POLICY_DOCUMENT_DIR", tmp_path)
    monkeypatch.setattr(
        policy_knowledge,
        "_validate_knowledge_configuration",
        lambda: None,
    )
    monkeypatch.setattr(
        PolicyKnowledgeService,
        "ingest_file",
        staticmethod(
            lambda path: {
                "file": str(path),
                "records": 2,
                "chunks_indexed": 4,
            }
        ),
    )

    with TestClient(app) as client:
        agent_token = _login(client, "ai_agent_service")
        denied = client.post(
            "/api/v1/policies/ingest",
            headers={"Authorization": f"Bearer {agent_token}"},
            files={"file": ("policy.pdf", b"%PDF-1.7 synthetic", "application/pdf")},
        )
        assert denied.status_code == 403

        compliance_token = _login(client, "compliance_officer")
        accepted = client.post(
            "/api/v1/policies/ingest",
            headers={"Authorization": f"Bearer {compliance_token}"},
            files={"file": ("refund-policy.pdf", b"%PDF-1.7 synthetic", "application/pdf")},
        )

    assert accepted.status_code == 201, accepted.text
    body = accepted.json()
    assert body["filename"] == "refund-policy.pdf"
    assert body["records"] == 2
    assert body["chunks_indexed"] == 4
    assert body["status"] == "COMPLETED"
    assert body["job_id"].startswith("ING-")
    stored_files = list(tmp_path.iterdir())
    assert len(stored_files) == 1
    assert stored_files[0].read_bytes() == b"%PDF-1.7 synthetic"


def test_ingestion_rejects_mismatched_file_signature(monkeypatch):
    monkeypatch.setattr(
        policy_knowledge,
        "_validate_knowledge_configuration",
        lambda: None,
    )
    with TestClient(app) as client:
        token = _login(client, "ops_manager")
        response = client.post(
            "/api/v1/policies/ingest",
            headers={"Authorization": f"Bearer {token}"},
            files={"file": ("policy.pdf", b"not a PDF", "application/pdf")},
        )

    assert response.status_code == 415


def test_agent_tools_expose_policy_search_but_not_policy_ingestion(monkeypatch):
    monkeypatch.setattr(
        PolicyKnowledgeService,
        "query",
        staticmethod(
            lambda query, top_k, authorization_context=None: {
                "answer": "See source [S1].",
                "status": "answered",
                "sources": [{"chunk_id": "chunk-2"}],
            }
        ),
    )

    assert search_refund_policy.invoke({"query": "refund timeline"}) == {
        "ok": True,
        "answer": "See source [S1].",
        "status": "answered",
        "sources": [{"chunk_id": "chunk-2"}],
        "advisory": True,
    }
    assert "search_refund_policy" in {tool.name for tool in backend_tools}
    assert not any("ingest" in tool.name for tool in backend_tools)


def test_policy_query_removes_server_local_paths(monkeypatch):
    class FakePipeline:
        closed = False

        def execute(self, request):
            assert request.query == "policy query"
            assert request.top_k == 2
            assert request.authorization_context == {"role": "OPS_MAKER"}
            return RetrievalResponse(
                status=RetrievalStatus.ANSWERED,
                answer="See source [S1].",
                sources=[
                    {
                        "chunk_id": "chunk-3",
                        "source_path": "C:/private/data/policies/policy.pdf",
                    }
                ],
            )

        def close(self):
            self.closed = True

    pipeline = FakePipeline()
    monkeypatch.setattr(
        "services.policy_knowledge_service.RetrievalPipeline",
        lambda: pipeline,
    )

    result = PolicyKnowledgeService.query(
        "policy query",
        2,
        authorization_context={"role": "OPS_MAKER"},
    )

    assert result == {
        "status": "answered",
        "answer": "See source [S1].",
        "sources": [{"chunk_id": "chunk-3"}],
        "retrieval_mode": "hybrid",
        "partial_retrieval": False,
        "diagnostics": {},
    }
    assert pipeline.closed is True
