import json
import ssl
import re
from hashlib import md5
from typing import Any

import httpx
from langchain_core.documents import Document
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.retrievers import BaseRetriever
from pydantic import Field

from config import get_llm, get_settings

from processing.schemas import QueryEntities

ALLOWED_NODES: tuple[str, ...] = (
    "Bank",
    "Customer",
    "CustomerSegment",
    "BankAccount",
    "PaymentProduct",
    "PaymentChannel",
    "PaymentRail",
    "Currency",
    "Country",
    "PaymentCorridor",
    "PaymentPurpose",
    "Beneficiary",
    "PaymentTransaction",
    "PaymentInstruction",
    "Settlement",
    "TransactionLimit",
    "ExchangeRate",
    "RefundRequest",
    "RefundCase",
    "RefundReason",
    "RefundMechanism",
    "RefundDecision",
    "RefundExecution",
    "RefundWindow",
    "Policy",
    "PolicyVersion",
    "PolicyRule",
    "EligibilityRule",
    "RefundMatrixRule",
    "Evidence",
    "Approval",
    "ComplianceCheck",
    "FraudCheck",
    "SanctionsCheck",
    "Authorization",
    "AuditEvent",
    "RegulatoryRequirement",
    "PaymentSchemeRule",
    "ServiceAgreement",
    "TransactionConfirmation",
)

ALLOWED_RELATIONSHIPS: tuple[str, ...] = (
    "OFFERS",
    "BELONGS_TO_SEGMENT",
    "OWNS_ACCOUNT",
    "DENOMINATED_IN",
    "INITIATES",
    "DEBITS_ACCOUNT",
    "AVAILABLE_TO_SEGMENT",
    "SUPPORTS_CHANNEL",
    "SUPPORTS_CURRENCY",
    "USES_RAIL",
    "SUPPORTS_CORRIDOR",
    "HAS_ELIGIBILITY_RULE",
    "HAS_REFUND_RULE",
    "HAS_LIMIT",
    "USES_PRODUCT",
    "INITIATED_VIA",
    "HAS_PURPOSE",
    "USES_CURRENCY",
    "HAS_INSTRUCTION",
    "HAS_SETTLEMENT",
    "USES_CORRIDOR",
    "HAS_BENEFICIARY",
    "USES_EXCHANGE_RATE",
    "REQUIRES_AUTHORIZATION",
    "ORIGINATES_IN",
    "DESTINED_FOR",
    "SUBMITS",
    "REFERS_TO",
    "HAS_REASON",
    "CREATES_CASE",
    "HAS_EVIDENCE",
    "EVALUATED_AGAINST",
    "HAS_DECISION",
    "HAS_COMPLIANCE_CHECK",
    "HAS_FRAUD_CHECK",
    "HAS_SANCTIONS_CHECK",
    "HAS_AUDIT_EVENT",
    "USES_MECHANISM",
    "REQUIRES_APPROVAL",
    "BASED_ON_VERSION",
    "JUSTIFIED_BY",
    "TRIGGERS_EXECUTION",
    "REFUNDS_TRANSACTION",
    "HAS_VERSION",
    "CONTAINS_RULE",
    "APPLIES_TO_PURPOSE",
    "APPLIES_TO_COUNTRY",
    "REFERENCES_REGULATION",
    "REFERENCES_SCHEME_RULE",
    "APPLIES_TO_PRODUCT",
    "PERMITS_SEGMENT",
    "PERMITS_CHANNEL",
    "APPLIES_TO_CHANNEL",
    "HAS_REFUND_WINDOW",
    "CHECKS_REGULATION",
    "GOVERNED_BY",
    "EVALUATES",
    "SCREENS",
    "AUTHORIZES",
    "TRACKS",
    "HAS_SERVICE_AGREEMENT",
    "HAS_CONFIRMATION",
)

_ENTITY_LABELS_FOR_INDEX: tuple[str, ...] = tuple(n for n in ALLOWED_NODES if n != "Document")
_NODE_SET = frozenset(ALLOWED_NODES)
_REL_SET = frozenset(ALLOWED_RELATIONSHIPS)


_QUERY_ENTITY_PROMPT = """Extract important refund-related entity terms from the customer query.
Include product names, order IDs, policy topics (e.g., damaged, gift card, return window, delayed delivery),
defect terms, or payment types explicitly mentioned. Do not invent facts."""


def _cypher_literal(value: Any) -> str:
    if isinstance(value, dict):
        json_text = json.dumps(value, ensure_ascii=False)
        return f"apoc.convert.fromJsonMap({json.dumps(json_text)})"
    if isinstance(value, list):
        json_text = json.dumps(value, ensure_ascii=False)
        return f"apoc.convert.fromJsonList({json.dumps(json_text)})"
    return json.dumps(value, ensure_ascii=False)


def _inline_cypher_parameters(query: str, params: dict[str, Any]) -> str:
    """Inline JSON-encoded values for Aura Query API parameter compatibility."""
    for name, value in params.items():
        query = re.sub(
            rf"\${re.escape(name)}(?=[^A-Za-z0-9_]|$)",
            lambda _: _cypher_literal(value),
            query,
        )
    return query


class Neo4jHttpGraph:
    """Minimal Neo4j GraphStore adapter backed by the HTTPS Query API."""

    def __init__(self, uri: str, username: str, password: str, database: str):
        self._http_base_url = uri.replace("neo4j+s://", "https://", 1).replace(
            "neo4j://", "https://", 1
        ).rstrip("/")
        self._query_url = f"{self._http_base_url}/db/{database}/query/v2"
        self._client = httpx.Client(
            auth=(username, password),
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            verify=ssl.create_default_context(),
            follow_redirects=True,
            timeout=60,
        )

    def query(
        self,
        query: str,
        params: dict[str, Any] | None = None,
        session_params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        del session_params
        statement = _inline_cypher_parameters(query, params or {})
        response = self._client.post(
            self._query_url,
            json={"statement": statement, "parameters": {}},
        )
        try:
            payload = response.json()
        except ValueError:
            response.raise_for_status()
            raise
        if not response.is_success:
            messages = "; ".join(
                error.get("message", str(error)) for error in payload.get("errors", [])
            )
            raise RuntimeError(
                f"Neo4j Query API HTTP {response.status_code}: "
                f"{messages or response.text}"
            )
        errors = payload.get("errors", [])
        if errors:
            messages = "; ".join(error.get("message", str(error)) for error in errors)
            raise RuntimeError(f"Neo4j Query API error: {messages}")

        data = payload.get("data", {})
        fields = data.get("fields", [])
        return [
            dict(zip(fields, values))
            for values in data.get("values", [])
        ]

    def add_graph_documents(
        self,
        graph_documents: list[Any],
        include_source: bool = False,
        baseEntityLabel: bool = False,
    ) -> None:
        if baseEntityLabel:
            self.query(
                "CREATE CONSTRAINT IF NOT EXISTS FOR (b:`__Entity__`) "
                "REQUIRE b.id IS UNIQUE"
            )

        if include_source:
            for document in graph_documents:
                if document.source is None:
                    raise TypeError(
                        "include_source is set to True, but a graph document has no source."
                    )

        node_query = (
            f"{'MERGE (d:`Document` {id:$document.metadata.id}) SET d.text = $document.page_content SET d += $document.metadata WITH d ' if include_source else ''}"
            "UNWIND $data AS row "
            "MERGE (source:`__Entity__` {id: row.id}) "
            "SET source += row.properties "
            f"{'MERGE (d)-[:MENTIONS]->(source) ' if include_source else ''}"
            "WITH source, row "
            "SET source:$(row.type) "
            "WITH source AS node "
            "RETURN distinct 'done' AS result"
        )
        relationship_query = (
            "UNWIND $data AS row "
            "MERGE (source:`__Entity__` {id: row.source}) "
            "MERGE (target:`__Entity__` {id: row.target}) "
            "WITH source, target, row "
            "CALL apoc.merge.relationship(source, row.type, {}, row.properties, target) "
            "YIELD rel "
            "RETURN distinct 'done'"
        )

        for document in graph_documents:
            for node in document.nodes:
                node.type = node.type.replace("`", "")
            node_params: dict[str, Any] = {
                "data": [node.__dict__ for node in document.nodes]
            }
            if include_source and document.source is not None:
                if not document.source.metadata.get("id"):
                    document.source.metadata["id"] = md5(
                        document.source.page_content.encode("utf-8")
                    ).hexdigest()
                node_params["document"] = document.source.__dict__

            self.query(node_query, node_params)
            self.query(
                relationship_query,
                {
                    "data": [
                        {
                            "source": relationship.source.id,
                            "source_label": relationship.source.type.replace("`", ""),
                            "target": relationship.target.id,
                            "target_label": relationship.target.type.replace("`", ""),
                            "type": relationship.type.replace(" ", "_").upper(),
                            "properties": relationship.properties,
                        }
                        for relationship in document.relationships
                    ]
                },
            )

    def close(self) -> None:
        self._client.close()


def get_neo4j_graph():
    """Create a Neo4j HTTPS Query API graph connection."""
    settings = get_settings()
    if not settings.neo4j_password:
        raise RuntimeError("NEO4J_PASSWORD is not configured in environment or .env.")
    return Neo4jHttpGraph(
        uri=settings.neo4j_uri,
        username=settings.neo4j_username,
        password=settings.neo4j_password,
        database=settings.neo4j_database,
    )

def create_entity_fulltext_index(graph=None) -> str:
    """Create a Neo4j 5.11+ full-text index across refund ontology entity nodes."""
    settings = get_settings()
    g = graph or get_neo4j_graph()
    idx_name = settings.neo4j_entity_index
    label_union = "|".join(_ENTITY_LABELS_FOR_INDEX)
    cypher = (
        f"CREATE FULLTEXT INDEX {idx_name} IF NOT EXISTS "
        f"FOR (n:{label_union}) "
        "ON EACH [n.id, n.name, n.policy_id, n.section, n.description]"
    )
    g.query(cypher)
    return idx_name