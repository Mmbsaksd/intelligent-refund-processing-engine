# API Reference

The Refund API runs as a FastAPI application. All endpoints are browsable and testable at `/docs` (Swagger UI) once the server is running.

## Authentication

All protected endpoints use `Bearer` token authentication. Get a token from `POST /api/v1/auth/token` using one of the seeded demo accounts.

In Swagger UI, click **Authorize**, enter a username and password, and all subsequent requests will include the token automatically.

---

## Seeded demo accounts

| Username | Password | Role | What they can do |
|---|---|---|---|
| `customer_demo` | `customer123` | `CUSTOMER` | View and initiate refunds for their own payments only |
| `ops_maker` | `maker123` | `OPS_MAKER` | View cases, create cases, submit for approval |
| `ops_checker` | `checker123` | `OPS_CHECKER` | Approve/reject MAKER_CHECKER tier; execute approved refunds |
| `ops_manager` | `manager123` | `OPS_MANAGER` | Second-level approval for amounts > $200k; execute refunds |
| `compliance_officer` | `compliance123` | `COMPLIANCE_OFFICER` | Clear or reject COMPLIANCE_CLEARANCE holds |
| `ai_agent_service` | `agent123` | `AI_AGENT_SERVICE` | Read data, retrieve policy, run guardrails, propose decisions — **cannot ingest, approve, or execute** |

---

## Endpoints

### Health

#### `GET /health`
Public. Returns database connectivity and schema readiness.

```json
{
  "status": "healthy",
  "database": "connected",
  "tables_ready": true,
  "missing_tables": [],
  "policy_version": "v0.4",
  "service": "refund-processing-backend"
}
```

Returns `503` with `status: "degraded"` if any of the 7 required tables are missing.

---

### Auth

#### `POST /api/v1/auth/token`
Public. Accepts `application/x-www-form-urlencoded` with `username` and `password` fields (standard OAuth2 password flow).

```json
{
  "access_token": "eyJ...",
  "token_type": "bearer",
  "role": "OPS_MAKER",
  "user_id": "USR-MAKER-01"
}
```

---

### Customers

#### `GET /api/v1/customers/{customer_id}`
Roles: all authenticated. `CUSTOMER` role can only access their own `customer_id` (Anti-IDOR).

Returns segment, KYC status, account status, sanctions flag, and fraud risk score. `AI_AGENT_SERVICE` receives beneficiary IDs masked to `XXXX-{last4}`.

---

### Payments

#### `GET /api/v1/payments/{payment_id}`
Roles: all authenticated. `CUSTOMER` role restricted to their own payments.

Returns the full payment record including `usd_equivalent`, `remaining_amount_cents`, and `cumulative_refunded_cents` as computed fields.

#### `GET /api/v1/payments/?customer_id=...`
Roles: all authenticated. Accepts optional filters: `start_date`, `end_date`, `channel`, `purpose_code`, `limit`, `offset`.

---

### Evidence

#### `POST /api/v1/evidence/verify`
Roles: all authenticated.

Accepts `payment_id` and an uploaded PNG/PDF or stored evidence filename. PDF
verification checks for the payment ID, amount, and paid/settled status in
extractable text; it does not validate invoice authenticity or all invoice
fields. PNG files are stored but returned as unverified until OCR is configured.
This is a consistency check, not proof that the document is genuine.

---

### Policy Knowledge

#### `POST /api/v1/agent/policy/query`
Roles: `AI_AGENT_SERVICE`, `OPS_MAKER`, `OPS_CHECKER`, `OPS_MANAGER`, `COMPLIANCE_OFFICER`.

Runs the retrieval pipeline, including query and citation-output guardrails, and
returns an LLM-generated advisory answer with source chunks. This answer is not
an authorization; refund decisions must still pass the deterministic guardrails.

Request body:
```json
{
  "query": "What is the refund window for a P04 merchant payment?",
  "top_k": 5
}
```

`query` must contain non-whitespace text and be at most 4,000 characters; the
retrieval guardrail defaults to a 2,000-character limit, configurable with
`RETRIEVAL_MAX_QUERY_LENGTH`. `top_k` defaults to 5 and is limited to 1–50.
The response includes a `status` such as `answered` or `insufficient_evidence`,
the answer, sources, and `advisory: true`.

#### `POST /api/v1/policies/ingest`
Roles: `OPS_MANAGER`, `COMPLIANCE_OFFICER`. **`AI_AGENT_SERVICE` receives `403 Forbidden`.**

Accepts one PDF, DOCX, XLSX, or XLSM upload up to 25 MB. The document is parsed,
chunked, embedded, and indexed in Neo4j before the request returns. The server
stores it under a generated filename in `data/policies`; it does not accept
filesystem paths from the caller. Requires Neo4j credentials, an OpenAI or Gemini key, and the
embedding dependencies.

Returns the original filename, source-record count, and indexed-chunk count.
Indexing is synchronous, so large documents may take time to complete.

---

### Refund Cases

#### `GET /api/v1/refunds/by-payment/{payment_id}`
Roles: all authenticated.

Lists all refund cases for a payment. Used by the AI agent to check for existing open cases before creating a new one.

#### `POST /api/v1/refunds/cases`
Roles: all authenticated. Supports `Idempotency-Key` header.

Creates a new refund case. If a case already exists for `(payment_id, reason_code)` with status `OPEN`, returns `DUPLICATE_LINKED` instead of creating a second case.

Request body:
```json
{
  "payment_id": "PAY-001",
  "requester_id": "USR-MAKER-01",
  "channel": "WEB",
  "requested_amount_cents": 150000,
  "reason_code": "BANK_ERROR",
  "evidence_refs": ["receipt.pdf"]
}
```

#### `POST /api/v1/refunds/{case_id}/validate`
Roles: all authenticated.

Runs the deterministic guardrail engine against a proposed decision without persisting anything. Use this to check what the engine would decide before committing.

Request body:
```json
{
  "proposed_decision_state": "APPROVE",
  "proposed_amount_cents": 150000,
  "reason_code": "BANK_ERROR",
  "rule_ids": ["REF-FIN-01"]
}
```

Response:
```json
{
  "passed": true,
  "final_decision_state": "APPROVE",
  "violations": [],
  "calculated_deadline": "2024-01-15T23:59:59",
  "usd_equivalent": "1500.00",
  "required_approval_tier": "STANDARD",
  "human_approval_required": false,
  "permitted_amount_cents": 150000
}
```

#### `POST /api/v1/refunds/{case_id}/propose-decision`
Roles: `AI_AGENT_SERVICE`, `OPS_MAKER`.

Persists a `DecisionPayload` to the case and appends an audit event. If the guardrail engine assigned a non-`STANDARD` approval tier, this endpoint automatically creates an `approval_requests` row. Does not execute any payout.

An `APPROVE` decision is an eligibility outcome, not a posted refund. Required
staff approvals and the separate staff-only execution endpoint still apply.

#### `POST /api/v1/refunds/{case_id}/execute`
Roles: `OPS_MAKER`, `OPS_CHECKER`, `OPS_MANAGER`. Requires `Idempotency-Key` header. **`AI_AGENT_SERVICE` receives `403 Forbidden`.**

Executes the refund only if `decision_state == APPROVE`, `status == OPEN`, and all required approval tiers are satisfied. Runs inside an atomic `BEGIN IMMEDIATE` SQLite transaction with optimistic locking (`version = version + 1`). Updates `payments.cumulative_refunded_cents`, generates a `refund_posting_id`, closes the case, and appends `REFUND_POSTED` to the audit log.

Returns `409 Conflict` if called twice with the same `Idempotency-Key` (cached response, no double-increment).

#### `GET /api/v1/refunds/{case_id}/audit`
Roles: `OPS_MAKER`, `OPS_CHECKER`, `OPS_MANAGER`, `COMPLIANCE_OFFICER`.

Returns the full ordered audit trail for a case. Each event includes a `prev_hash` and `event_hash` (SHA-256 chain). The response includes `hash_chain_valid: true/false` indicating whether the chain is intact.

---

### Approvals

#### `GET /api/v1/approvals/pending`
Roles: `OPS_CHECKER`, `OPS_MANAGER`, `COMPLIANCE_OFFICER`. **`AI_AGENT_SERVICE` receives `403 Forbidden`.**

Returns pending approval requests scoped to the caller's role tier. `OPS_CHECKER` sees `MAKER_CHECKER` tier requests; `OPS_MANAGER` sees `OPS_MANAGER` tier; `COMPLIANCE_OFFICER` sees `COMPLIANCE_CLEARANCE` tier.

#### `POST /api/v1/approvals/{approval_id}/decide`
Roles: `OPS_CHECKER`, `OPS_MANAGER`, `COMPLIANCE_OFFICER`. **`AI_AGENT_SERVICE` receives `403 Forbidden`.**

Records an `APPROVE` or `REJECT` decision. Enforces segregation of duties: the approver must not be the same user as the case maker. For `OPS_MANAGER` tier, the manager and checker must also be different users.

Request body:
```json
{
  "decision": "APPROVE",
  "comments": "Verified bank error on transaction trace."
}
```

---

## Guardrail violations

When `/validate` returns violations, each has the following shape:

```json
{
  "rule_id": "REF-FIN-03",
  "description": "USD equivalent (55000.00) exceeds ceiling (50000) for P01/MOB",
  "severity": "BLOCKING",
  "override_allowed": false
}
```

`severity` values:
- `BLOCKING` — the decision cannot proceed as proposed; `passed` will be `false`.
- `WARNING` — noted but does not block; human review recommended.

`override_allowed: true` means a compliance officer or operations manager can explicitly clear the violation.

---

## Decision state machine

```
         OPEN (created)
              │
     validate + propose-decision
              │
    ┌─────────┼─────────────┬────────────────┬──────────────┐
    ▼         ▼             ▼                ▼              ▼
 APPROVE   REJECT   PENDING_EVIDENCE  PENDING_       REFER_
                                      COUNTERPARTY   COMPLIANCE
    │                                                     │
    │ (approvals/decide if tier > STANDARD)         REFER_SCHEME
    │
 execute
    │
 CLOSED
```

`CANCELLED` can be set by the duplicate case gate or manually.

---

## Policy v0.4 — financial ceilings

Maximum refundable USD equivalent per original transaction:

| Payment type | MOB | WEB | BR | API |
|---|---|---|---|---|
| P01 | $20,000 | $20,000 | $50,000 | $50,000 |
| P02 | — | $100,000 | $100,000 | $100,000 |
| P03 | — | $50,000 | $50,000 | $50,000 |
| P04 | $10,000 | $10,000 | — | — |
| P05 | — | $25,000 | $25,000 | — |
| P06 | — | $25,000 | $25,000 | — |
| P07 | — | $100,000 | $100,000 | $100,000 |

## Policy v0.4 — processing windows

| Payment type | Channel | Window |
|---|---|---|
| P01 | MOB, WEB | 2 hours |
| P01 | BR, API | 1 calendar day |
| P02 | WEB, BR, API | 3 business days |
| P03 | WEB, BR, API | 5 calendar days |
| P04 | MOB, WEB | 15 calendar days |
| P05, P06 | WEB, BR | 10 calendar days |
| P07 | WEB, API, BR | 5 business days |

`BANK_ERROR`, `DUPLICATE_DEBIT`, and `UNAUTHORIZED` reason codes override ordinary windows with a 30-day window.

Business days exclude weekends and US federal holidays. Deadlines are inclusive through 23:59:59 `America/New_York` on the final eligible day.
