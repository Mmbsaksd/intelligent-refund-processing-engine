# Refund Processing Backend

This repository contains a FastAPI backend for the Bank Payments and Refund Policy v0.4 workflow. It exposes the same refund-processing capabilities through authenticated REST endpoints and LangChain tools for a single AI agent. The backend does not include a frontend or connect to a real payment rail.

For the detailed policy and endpoint requirements, see [enterprise_backend_architecture_flow.md](./enterprise_backend_architecture_flow.md).

## Architecture

- `src/api/main.py` configures the FastAPI application, CORS, routes, health check, and database startup.
- `src/api/endpoints/` contains the HTTP routes for authentication, customer/payment lookup, evidence, refunds, and approvals.
- `src/api/services/` owns database access and business logic. Routes and agent tools call these services rather than duplicating policy calculations.
- `src/api/schemas/` defines the typed request, response, and domain models.
- `src/api/tools/backend_tools.py` exports the agent-facing LangChain tools.
- `src/api/db/schema.sql` defines the SQLite schema, indexes, foreign keys, and audit-event immutability triggers.
- `src/api/endpoints/policy_knowledge.py` exposes cited policy retrieval to the AI service and staff, and staff-authorized policy ingestion.

SQLite is configured for WAL mode, a five-second busy timeout, and foreign-key enforcement. The application initializes the schema and seeds demo users when it starts.

## Refund workflow

1. A customer, operations maker, or agent authenticates and looks up the payment and related cases.
2. The caller opens a refund case. Customer payment ownership is checked, requester identity comes from the authenticated account, and an idempotency key can safely replay case creation.
3. The backend runs deterministic guardrails for duplicate cases, sanctions and destination corridors, payment purpose, processing deadlines, principal and FX ceilings, settlement status, and approval tier.
4. The agent or maker may save a decision proposal. The proposal is revalidated by the backend; an agent cannot execute a refund or make a human approval.
5. Required human approvals are processed through the role-scoped queue with segregation-of-duties checks. Manager-tier approval requires a distinct checker and manager.
6. An authorized staff member can execute an eligible case through the simulator. The simulator performs the posting atomically, enforces principal and approval checks, updates the case and payment, stores an idempotent response, and appends an audit event.

All amounts use integer cents and FX calculations use `Decimal`. Deadline calculations use the configured bank timezone and policy windows; they are not delegated to an LLM.

## Authentication and roles

Users are stored in the `users` table. Startup seeds six demo accounts:

| Username | Role | Main capabilities |
| --- | --- | --- |
| `customer_demo` | `CUSTOMER` | Access own customer/payment data and initiate requests |
| `ops_maker` | `OPS_MAKER` | Open cases, submit proposals, and execute cases after required approvals |
| `ops_checker` | `OPS_CHECKER` | Review Maker-Checker approvals and participate in manager-tier approvals |
| `ops_manager` | `OPS_MANAGER` | Complete the second approval for manager-tier cases |
| `compliance_officer` | `COMPLIANCE_OFFICER` | Review compliance-clearance requests |
| `ai_agent_service` | `AI_AGENT_SERVICE` | Look up data, check evidence, retrieve cited policy, open cases, run guardrails, and propose decisions |

Seeded passwords are set with `DEMO_PASSWORD` (default: `demo-password`) and stored as salted PBKDF2 hashes. Set a strong `JWT_SECRET` and a private demo password through environment variables for local use; replace both with managed secrets in a deployed environment.

## API surface

The API is available under `/api/v1` and can be explored at `/docs`.

- **Authentication:** `POST /auth/token`, `POST /auth/login`, `GET /auth/me`
- **Customer and payment lookup:** `GET /customers/{customer_id}`, `GET /payments/{payment_id}`, `GET /payments`, `GET /payments/{payment_id}/remaining`
- **Evidence:** `POST /evidence/verify`
- **Refund cases:** list by payment, create, validate, propose a decision, execute through the simulator, retrieve audit history, and update case status
- **Approvals:** list role-scoped pending approvals, decide an approval, and check a case's approval status
- **Agent policy query:** `POST /api/v1/agent/policy/query` returns an advisory answer and source chunks. The AI role and designated operations/compliance roles may call it.
- **Policy ingestion:** `POST /api/v1/policies/ingest` accepts one PDF, DOCX, XLSX, or XLSM document (up to 25 MB). Only `OPS_MANAGER` and `COMPLIANCE_OFFICER` may ingest; policy changes remain human-controlled.

The AI agent is intentionally denied access to approval decisions, policy ingestion, and refund execution. Policy retrieval is advisory; the deterministic refund guardrails remain authoritative for case decisions. Customer access is limited to the customer's linked account. Agent payment responses mask beneficiary details. The audit trail uses SHA-256 hash chaining and database triggers to prevent updates or deletes.

The policy query and ingestion endpoints require Neo4j, an OpenAI or Gemini key, and the embedding dependencies. They load these services on demand and return HTTP 503 when configuration or the external knowledge service is unavailable.

## Connecting an AI agent

The backend exposes two ways for an agent to use refund capabilities:

- **HTTP integration:** a separately hosted agent authenticates to the REST API
  and calls the routes below. This is the preferred option when the agent runs
  outside this repository.
- **In-process tools:** a LangChain agent running in the backend environment can
  register `backend_tools` from `tools.backend_tools`. Its runtime must have
  `src/api` on `PYTHONPATH`; these tools call the same backend services as the
  REST routes.

The policy query endpoint is wired to `PolicyKnowledgeService`, which invokes
the `RetrievalPipeline`. That pipeline applies input checks, hybrid Neo4j
vector/full-text retrieval, citation-aware response validation, and source-path
sanitization before returning an advisory answer.

### Prepare and retrieve policy

1. Start Neo4j and configure `NEO4J_PASSWORD` plus an `OPENAI_API_KEY` or
   `GEMINI_API_KEY`. Install the `embeddings` extra so the local embedding model
   is available.
2. Obtain a bearer token from `POST /api/v1/auth/token` using the
   `application/x-www-form-urlencoded` fields `username` and `password`.
3. An `OPS_MANAGER` or `COMPLIANCE_OFFICER` uploads an approved policy file to
   `POST /api/v1/policies/ingest` as multipart field `file`. The API validates
   the supported type and size, stores a generated server-side filename, and
   synchronously runs `IngestionPipeline` to index the document in Neo4j.
   The same trusted operator can use the `ingest-policies` CLI for controlled
   bulk ingestion.
4. An authenticated AI service calls
   `POST /api/v1/agent/policy/query` with JSON such as:

   ```json
   {
     "query": "What is the refund window for a P04 merchant payment?",
     "top_k": 5
   }
   ```

   The response contains `status`, `answer`, `sources`, and `advisory`. The
   `search_refund_policy` LangChain tool uses this same retrieval service.
   Treat `insufficient_evidence` or a blocked/clarification status as a reason
   to abstain or ask for help; policy text is not an approval.

For example, from PowerShell an operator can upload a policy document with
`curl.exe` after obtaining a staff token:

```powershell
curl.exe -X POST "http://127.0.0.1:8000/api/v1/policies/ingest" `
  -H "Authorization: Bearer $opsToken" `
  -F "file=@C:\path\to\approved-policy.pdf"
```

### Refund decision handoff

For a refund request, the agent tools support payment/customer lookup, duplicate
case checks, evidence checks, case creation, deterministic guardrail validation,
policy search, and saving a decision proposal. An HTTP-based agent can use the
corresponding `/api/v1` routes instead. The backend re-runs deterministic rules
when saving a proposal; the LLM must not decide eligibility on its own.

An `APPROVE` proposal is not a completed refund. The AI role has no approval or
execution tool and receives `403 Forbidden` from human approval and refund
execution routes. Authorized staff must complete any required approval tiers
and separately execute eligible cases. The policy ingestion route is also
staff-only; do not expose it as an AI tool.

## Evidence and execution boundaries

Evidence uploads are size-limited and stored under generated safe filenames. Text-based PDFs are checked for a payment identifier, amount, and paid/settled status. PNG evidence is stored but remains unverified because OCR is not configured; the service fails closed rather than treating an image as verified.

Refund execution is a local simulator only. It creates a simulated posting reference and updates the SQLite payment/case records; it does not send money or call an external bank or payment provider.

## Database and synthetic data

The main operational tables are `users`, `customers`, `payments`, `refund_cases`, `approval_requests`, `audit_events`, and `idempotency_keys`. `synthetic_test_cases` stores the companion workbook's expected outcomes and source row as reference data; those scenarios are not inserted as live refund cases.

To load the supplied workbooks, run from `src/api`:

```powershell
python -m scripts.load_data --sample-dir ..\..\sample
```

The importer upserts records so reruns are repeatable. Source omissions are handled conservatively: unknown purposes remain `MISSING`, missing beneficiaries remain null, USD FX defaults to 1 (other missing rates use the supplied USD equivalent), origin country defaults to `US`, and synthetic customer KYC defaults to `PENDING`. Where a customer has conflicting segments across synthetic payment rows, the most frequent segment is selected deterministically. Sanctions, fraud, and legal-freeze indicators are aggregated conservatively.

## Running and testing

From the repository root:

```powershell
python -m pip install -e ".[embeddings,gemini]"
python -m pip install -r src/api/requirements.txt
$env:JWT_SECRET = "replace-with-a-long-random-secret"
$env:DEMO_PASSWORD = "choose-a-local-demo-password"
python -m uvicorn --app-dir src/api main:app --reload
```

Run the backend test suite with:

```powershell
python -m pytest -q
```

The tests cover the policy examples and boundaries, authentication for all seeded roles, customer access controls, agent/human separation, approval segregation of duties, evidence behavior, case and execution idempotency, and audit integrity.
