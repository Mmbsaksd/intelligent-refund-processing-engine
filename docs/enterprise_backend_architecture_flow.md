# Coding Agent Prompt: Team 2 Enterprise Backend Specification

> **Instructions for Coding Agent:** Build the complete **Backend Service, Database Layer, Deterministic Guardrail Engine, RBAC Auth, Approval Workflow, and AI Agent Tooling** described below. Do **not** build a frontend UI (all endpoints will be tested via FastAPI Swagger UI `/docs`, with CORS enabled for a single future frontend). Do **not** implement subagents—this backend serves a single AI Agent / retrieval pipeline via clean, typed LangChain `@tool` wrappers and REST endpoints.

---

## 1. Project Context & Core Design Principles

* **Use Case:** AI-Powered Customer Payment Refund Processing (Bank Payments & Refund Policy v0.4).
* **Scope:** Backend-only (FastAPI REST APIs + Shared Python Service Layer + SQLite WAL Database + LangChain `@tool` wrappers for the AI Agent/Retrieval team).
* **Tech Stack:** Python 3.11+, `fastapi[standard]`, `pydantic>=2.0`, `sqlite3` (WAL mode), `PyJWT`, `passlib` / `bcrypt` (or clean salted hash for seeded demo accounts), `langchain-core` (for `@tool` wrappers), `httpx`, `pytest`.
* **Non-Negotiable Banking Principles:**
  1. **Single Service Layer, Dual Exposure:** All DB queries, RBAC checks, and business logic live in `app/services/`. Wrap them once as FastAPI endpoints (`app/api/`) and once as LangChain `@tool` functions (`app/tools/`).
  2. **Hard Separation of Proposal vs. Execution:** The AI Agent (`AI_AGENT_SERVICE` role) can inspect data, verify evidence, open/link cases, run guardrails, and *propose* decisions. It **must** receive `403 Forbidden` on `/approvals/*/decide` and `/refunds/*/execute`.
  3. **Zero LLM Math or Calendar Logic:** All FX conversions, remaining principal caps, US bank processing calendar deadlines (calendar days vs. business days, inclusive through `23:59:59`), and approval tiers are computed deterministically in pure Python using `decimal.Decimal` and integer minor units (`cents`).
  4. **Swagger-First Developer Experience:** Configure `OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token")` so Swagger UI's **Authorize** button lets developers switch between seeded roles in two clicks. Enable `CORSMiddleware` (`allow_origins=["*"]` for hackathon dev) so the single frontend can connect later without friction.

---

## 2. Target Repository Structure

```text
backend/
├── scripts/
│   └── load_data.py                 # Seeds hackathon.db (SQLite WAL) from 10K Excel + 6 RBAC users
├── app/
│   ├── main.py                      # FastAPI app, CORS, router registration, lifespan WAL init
│   ├── config.py                    # Env vars (JWT_SECRET, DB_PATH, POLICY_VERSION="v0.4")
│   ├── db/
│   │   ├── connection.py            # SQLite WAL connection helper (busy_timeout=5000, foreign_keys=ON)
│   │   └── schema.sql               # DDL for all 7 tables + indexes
│   ├── schemas/
│   │   ├── auth.py                  # Token, AuthContext, UserRole enum
│   │   ├── payment.py               # PaymentDetails, CustomerProfile
│   │   ├── refund.py                # RefundCase, DecisionPayload, GuardrailResult
│   │   └── approval.py              # ApprovalRequest, ApprovalDecisionInput, ExecutionResult
│   ├── services/
│   │   ├── auth_service.py          # JWT issue/verify, DB-backed RBAC, account entitlement (Anti-IDOR)
│   │   ├── payment_service.py       # Customer & Payment lookups, PII masking for LLM
│   │   ├── evidence_service.py      # PNG/PDF receipt verification against payment record
│   │   ├── refund_case_service.py   # Idempotent case creation, duplicate linking, state machine
│   │   ├── guardrail_service.py     # Pure-Python Policy v0.4 deterministic engine (zero LLM)
│   │   ├── approval_service.py      # Maker-Checker / Manager / Compliance approval queue + SoD
│   │   ├── simulator_service.py     # Atomic refund posting / external recall simulator
│   │   └── audit_service.py         # Append-only event log with SHA-256 hash chaining
│   ├── api/
│   │   ├── deps.py                  # get_db, get_current_user, require_roles(...), idempotency check
│   │   ├── auth.py                  # POST /api/v1/auth/token
│   │   ├── payments.py              # Customer & Payment endpoints
│   │   ├── evidence.py              # Evidence verification endpoint
│   │   ├── refunds.py               # Case creation, validation, propose-decision, execute, audit
│   │   └── approvals.py             # Pending approvals queue & approve/reject endpoints
│   └── tools/
│       └── backend_tools.py         # Exported LangChain @tool wrappers for the AI Agent team
└── tests/
    ├── test_guardrails_tc01_tc08.py # Mandatory 8/8 unit tests from Companion doc
    └── test_rbac_and_sod.py         # Verify AI_AGENT 403 on execute, self-approval 403, idempotency
```

---

## 3. Authentication, RBAC & Seeded Demo Users

Use FastAPI `OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token")` with `PyJWT`. On every protected request, decode the JWT and **verify the user's active status and `role` directly against the SQLite `users` table**.

### 3.1 Seeded Demo Accounts (`users` table)

Seed these 6 fixed accounts in `scripts/load_data.py` so Swagger UI testing and live demos work immediately:

| `user_id` | `username` | `role` | `linked_customer_id` | Permissions |
| :--- | :--- | :--- | :--- | :--- |
| `USR-CUST-01` | `customer_demo` | `CUSTOMER` | *(matches test customer)* | Initiate refund & view status **only** for own `customer_id`. |
| `USR-MAKER-01` | `ops_maker` | `OPS_MAKER` | `NULL` | View cases, open cases, submit for approval. Cannot approve own cases. |
| `USR-CHECK-01` | `ops_checker` | `OPS_CHECKER` | `NULL` | Approve/reject `MAKER_CHECKER` tier (`> $50k–$200k` & Corporate API dual control); execute approved refunds. |
| `USR-MGR-01` | `ops_manager` | `OPS_MANAGER` | `NULL` | Second-level approval for `OPS_MANAGER` tier (`> $200k`); execute approved refunds. |
| `USR-COMP-01` | `compliance_officer` | `COMPLIANCE_OFFICER` | `NULL` | Clear or reject `COMPLIANCE_CLEARANCE` holds (`REFER_COMPLIANCE`). |
| `USR-AGENT-01` | `ai_agent_service` | `AI_AGENT_SERVICE` | `NULL` | Read customer/payment/cases, verify evidence, open/link cases, run guardrails, save *proposed* decisions. **Hard `403 Forbidden` on `/approvals/*/decide` and `/refunds/*/execute`.** |

### 3.2 Authorization & Banking Controls

1. **Anti-IDOR Account Entitlement:** For `CUSTOMER` role, `payment.customer_id` must equal `current_user.linked_customer_id`; otherwise return `403 Forbidden`.
2. **Contact Center Step-Up Rule (Policy 11.4):** If `channel == "CONTACT_CENTER"` and header `X-StepUp-Verified` is not `"true"`, reject with `403 Forbidden` ("no refund on voice assertion alone").
3. **Segregation of Duties (SoD):** In `POST /api/v1/approvals/{approval_id}/decide`, enforce `current_user.user_id != approval.maker_id` (and for `OPS_MANAGER` tier, `manager_id != checker_id`). Return `403 Forbidden` on violation.
4. **PII Masking for AI Agent:** When `current_user.role == "AI_AGENT_SERVICE"` (or inside `app/tools/`), mask account/beneficiary numbers (e.g., `XXXX-1234`).

---

## 4. Database Schema (SQLite WAL Mode)

Enable on every connection: `PRAGMA journal_mode=WAL;`, `PRAGMA busy_timeout=5000;`, `PRAGMA foreign_keys=ON;`.

1. **`users`**
   * `user_id` (TEXT PK), `username` (TEXT UNIQUE), `password_hash` (TEXT), `role` (TEXT), `linked_customer_id` (TEXT NULL), `is_active` (INTEGER DEFAULT 1).
2. **`customers`** *(Seeded from Excel)*
   * `customer_id` (TEXT PK), `full_name` (TEXT), `segment` (TEXT: `RET|PRM|SME|CORP|INST`), `kyc_status` (TEXT), `account_status` (TEXT), `sanctions_flag` (INTEGER DEFAULT 0), `fraud_risk_score` (REAL DEFAULT 0.0).
3. **`payments`** *(Seeded from Excel; indexed on `payment_id`, `customer_id`)*
   * `payment_id` (TEXT PK), `customer_id` (TEXT FK), `channel` (TEXT: `MOB|WEB|BR|API|RM`), `type_code` (TEXT: `P01..P07`), `purpose_code` (TEXT: `GOODS|SERVICES|FAMILY|SUPPLIER|EDUCATION|MEDICAL|TAX|OTHER`), `amount_cents` (INTEGER), `currency` (TEXT), `fx_reference_rate` (TEXT — exact `Decimal` string), `origin_country` (TEXT), `destination_country` (TEXT), `beneficiary_id` (TEXT), `beneficiary_name` (TEXT), `execution_time` (TEXT ISO-8601), `settlement_status` (TEXT: `PENDING|SETTLED|FAILED`), `payment_status` (TEXT), `original_fees_cents` (INTEGER DEFAULT 0), `cumulative_refunded_cents` (INTEGER DEFAULT 0), `policy_version` (TEXT DEFAULT 'v0.4').
4. **`refund_cases`** *(Indexed on `payment_id`, `status`)*
   * `case_id` (TEXT PK), `payment_id` (TEXT FK), `requester_id` (TEXT), `channel` (TEXT), `request_time` (TEXT ISO-8601), `requested_amount_cents` (INTEGER), `reason_code` (TEXT), `case_classification` (TEXT), `evidence_refs` (TEXT JSON), `decision_state` (TEXT: `APPROVE|REJECT|PENDING_EVIDENCE|PENDING_COUNTERPARTY|REFER_COMPLIANCE|REFER_SCHEME|CANCELLED`), `eligibility` (TEXT: `true|false|conditional`), `matched_rule_ids` (TEXT JSON), `calculated_deadline` (TEXT ISO-8601), `permitted_amount_cents` (INTEGER), `compliance_status` (TEXT), `human_approval_required` (INTEGER DEFAULT 0), `explanation` (TEXT), `next_action` (TEXT), `external_recall_reference` (TEXT), `refund_posting_id` (TEXT), `status` (TEXT DEFAULT 'OPEN'), `version` (INTEGER DEFAULT 1).
5. **`approval_requests`** *(Indexed on `case_id`, `status`)*
   * `approval_id` (TEXT PK), `case_id` (TEXT FK), `required_tier` (TEXT: `STANDARD|MAKER_CHECKER|OPS_MANAGER|COMPLIANCE_CLEARANCE`), `maker_id` (TEXT), `checker_id` (TEXT NULL), `manager_id` (TEXT NULL), `compliance_officer_id` (TEXT NULL), `status` (TEXT: `PENDING|CHECKER_APPROVED|APPROVED|REJECTED`), `comments` (TEXT), `created_at` (TEXT), `updated_at` (TEXT).
6. **`audit_events`** *(Append-Only; indexed on `case_id`)*
   * `event_id` (INTEGER PK AUTOINCREMENT), `case_id` (TEXT FK), `timestamp` (TEXT ISO-8601), `actor` (TEXT), `event_type` (TEXT), `payload_json` (TEXT), `prev_hash` (TEXT), `event_hash` (TEXT — SHA-256 chain).
7. **`idempotency_keys`**
   * `idempotency_key` (TEXT PK), `endpoint` (TEXT), `request_hash` (TEXT), `response_status` (INTEGER), `response_body` (TEXT), `created_at` (TEXT).

---

## 5. Deterministic Guardrail Engine (`app/services/guardrail_service.py`)

Implement Policy v0.4 rules in **strict precedence order** using pure Python (`decimal.Decimal`, `zoneinfo.ZoneInfo("America/New_York")`):

1. **Duplicate Case Gate (Policy Section 8):** Only one `OPEN` refund case per `(payment_id, reason_code)`. Return `DUPLICATE_LINKED` if an open case already exists.
2. **Sanctions & Corridor Overrides (`REF-JUR-02`, `REF-JUR-03`):**
   * Approved destinations: `{"United States", "Canada", "United Kingdom", "Germany", "India", "Singapore"}` (support ISO codes too).
   * If `customer.sanctions_flag == 1` OR `destination_country` not in approved list $\rightarrow$ Force `decision_state = "REFER_COMPLIANCE"`, `human_approval_required = True`, create `COMPLIANCE_CLEARANCE` approval requirement.
3. **Purpose Overrides (`REF-PUR-03` to `REF-PUR-06`):**
   * `EDUCATION` or `MEDICAL`: Discretionary refund **NOT** permitted. If `reason_code` in `{"BANK_ERROR", "DUPLICATE_DEBIT", "UNAUTHORIZED", "BENEFICIARY_RETURN"}` $\rightarrow$ Route to `REFER_SCHEME` (Specialist Review); otherwise `REJECT` discretionary refund.
   * `FAMILY` or `TAX`: No discretionary refund; allow only processing error, statutory remedy, or beneficiary-authorized return.
   * `OTHER` or missing/inconsistent: Force `PENDING_EVIDENCE` or `REFER_COMPLIANCE`.
4. **US Bank Processing Calendar & Deadline Math:**
   * Convert `execution_time` and `request_time` to `America/New_York`.
   * Matrix Windows:
     * `P01` (`MOB`/`WEB`): **2 hours** (exact timestamp delta).
     * `P01` (`BR`/`API`): **1 calendar day**.
     * `P02` (`WEB`/`BR`/`API`): **3 Business Days (BD)** (skip Sat/Sun & US federal holidays).
     * `P03` (`WEB`/`BR`/`API`): **5 calendar days**.
     * `P04` (`MOB`/`WEB`): **15 calendar days**.
     * `P05` / `P06` (`WEB`/`BR`): **10 calendar days**.
     * `P07` (`WEB`/`API`/`BR`): **5 Business Days (BD)**.
   * Cutoff: Inclusive through `23:59:59` local time on the final eligible day (except the 2-hour `P01` window). Note: `BANK_ERROR`, `DUPLICATE_DEBIT`, and `UNAUTHORIZED` override ordinary customer windows.
5. **Financial & Original-Execution FX Ceiling Math (`Decimal`):**
   * `remaining_principal = (amount_cents - cumulative_refunded_cents) / 100`
   * Reject if `requested_amount > remaining_principal`.
   * **Partial Refund Lock:** If `requested_amount < original_amount` and `type_code` not in `{"P04", "P07"}` $\rightarrow$ Flag `human_approval_required = True` (Operations approval required).
   * **USD-Equivalent Ceiling:** `usd_eq = requested_amount * Decimal(fx_reference_rate)`. Compare against matrix ceilings: `P01 (MOB/WEB): $20,000`, `P01 (BR/API): $50,000`, `P02: $100,000`, `P03: $50,000`, `P04: $10,000`, `P05/P06: $25,000`, `P07: $100,000`.
6. **External Settlement / Recall Gate (Policy Section 5.8):** If `settlement_status == "SETTLED"` and funds sit externally without confirmed merchant/supplier/beneficiary return $\rightarrow$ Force `PENDING_COUNTERPARTY`.
7. **Approval Tier Assignment (Policy Section 8 & 11.3):**
   * `decision_state == "REFER_COMPLIANCE"` $\rightarrow$ `COMPLIANCE_CLEARANCE`
   * `decision_state == "APPROVE"` and `usd_eq > 200,000` $\rightarrow$ `OPS_MANAGER` (requires `OPS_CHECKER` + `OPS_MANAGER`)
   * `decision_state == "APPROVE"` and (`usd_eq > 50,000` OR (`channel == "API"` and `usd_eq > 50,000`)) $\rightarrow$ `MAKER_CHECKER` (requires `OPS_CHECKER`)
   * `decision_state == "APPROVE"` and `usd_eq <= 50,000` $\rightarrow$ `STANDARD`

---

## 6. FastAPI Endpoints (Swagger-Testable Contract)

### 6.1 Auth & Health
* `GET /health` *(Public)* — Verifies SQLite WAL connection and policy version `v0.4`.
* `POST /api/v1/auth/token` *(Public)* — `OAuth2PasswordRequestForm` (`username`, `password`) $\rightarrow$ returns `{access_token, token_type: "bearer", role}`.

### 6.2 Agent-Accessible Endpoints (`AI_AGENT_SERVICE` + Authorized Roles)
* `GET /api/v1/customers/{customer_id}` — Returns segment, KYC, account status, sanctions flag.
* `GET /api/v1/payments/{payment_id}` — Returns original payment record, `fx_reference_rate`, `usd_equivalent`, `cumulative_refunded`, `amount_remaining` (enforces Anti-IDOR for `CUSTOMER`).
* `GET /api/v1/refunds/by-payment/{payment_id}` — Lists existing refund cases for duplicate detection.
* `POST /api/v1/evidence/verify` — Accepts `payment_id` + PNG/PDF file (or filename reference) $\rightarrow$ verifies extracted Transaction ID / Invoice ID / amount / `PAID` status against DB.
* `POST /api/v1/refunds/cases` *(Supports `Idempotency-Key`)* — Idempotently creates a new `refund_cases` row or returns `DUPLICATE_LINKED` if an open case exists for `(payment_id, reason_code)`.
* `POST /api/v1/refunds/{case_id}/validate` — Runs `DeterministicGuardrailService` on a proposed decision and returns `{passed, final_decision_state, violations[], calculated_deadline, usd_equivalent, required_approval_tier, human_approval_required}`.
* `POST /api/v1/refunds/{case_id}/propose-decision` — Persists the standardized Decision JSON (`eligibility`, `decision_state`, `reason_codes`, `rule_ids`, `policy_version`, `evidence_required`, `refund_ceiling`, `amount_remaining`, `next_action`, `human_approval_required`, `explanation`), logs an `audit_events` row, and **automatically creates an `approval_requests` row** if `required_tier != "STANDARD"`. **Never executes a payout.**

### 6.3 Human-Only Endpoints (`AI_AGENT_SERVICE` receives `403 Forbidden`)
* `GET /api/v1/approvals/pending` *(Roles: `OPS_CHECKER`, `OPS_MANAGER`, `COMPLIANCE_OFFICER`)* — Returns pending approval requests scoped to the caller's role.
* `POST /api/v1/approvals/{approval_id}/decide` *(Roles: `OPS_CHECKER`, `OPS_MANAGER`, `COMPLIANCE_OFFICER`)* — Records `APPROVE` or `REJECT` + comments. Enforces Segregation of Duties (`approver != maker`). Updates `approval_requests` and writes to `audit_events`.
* `POST /api/v1/refunds/{case_id}/execute` *(Roles: `OPS_MAKER`, `OPS_CHECKER`, `OPS_MANAGER`; requires `Idempotency-Key`)* — **Controlled Refund Simulator.** Executes inside an atomic `BEGIN IMMEDIATE` SQLite transaction with optimistic locking (`version = version + 1`). Refuses (`409 Conflict`) unless `decision_state == "APPROVE"`, `status == "OPEN"`, and all required approval tiers are satisfied. Updates `payments.cumulative_refunded_cents`, generates `refund_posting_id` (or `external_recall_reference`), closes the case, and appends `REFUND_POSTED` to `audit_events`.
* `GET /api/v1/refunds/{case_id}/audit` *(Roles: `OPS_MAKER`, `OPS_CHECKER`, `OPS_MANAGER`, `COMPLIANCE_OFFICER`)* — Returns the full ordered, hash-chained audit trail.

---

## 7. Exported LangChain Tools (`app/tools/backend_tools.py`)

Export these `@tool` functions with flat Pydantic v2 `args_schema` models so the AI Agent / Retrieval team can plug them straight into their single-agent graph. Catch domain exceptions and return structured JSON dicts (never crash the agent loop):

1. `get_customer_profile(customer_id: str) -> dict`
2. `get_payment_details(payment_id: str) -> dict` *(PII-masked)*
3. `check_existing_refund_cases(payment_id: str, reason_code: str | None = None) -> dict`
4. `verify_evidence_document(payment_id: str, evidence_file_name: str) -> dict`
5. `open_or_link_refund_case(payment_id: str, requester_id: str, channel: str, requested_amount: float, reason_code: str, evidence_refs: list[str]) -> dict`
6. `run_deterministic_guardrails(case_id: str, proposed_decision_state: str, proposed_amount: float, reason_code: str, rule_ids: list[str]) -> dict`
7. `save_proposed_decision(case_id: str, decision_payload: dict) -> dict`

*(Explicitly omit any payout/execution tool from `backend_tools.py`.)*

---

## 8. Mandatory Verification Tests (`pytest`)

Before considering the backend complete, write and pass:
1. **`tests/test_guardrails_tc01_tc08.py`:** All 8 worked examples from the Companion doc (`TC-01` merchant cancel `APPROVE`, `TC-02` `P01` 5h late `PENDING_COUNTERPARTY`, `TC-03` `EDUCATION` discretionary `REJECT`, `TC-04` `MEDICAL` duplicate debit `REFER_SCHEME`, `TC-05` `EUR 60,000` FX ceiling `REJECT`, `TC-06` `P07` supplier `PENDING_COUNTERPARTY`, `TC-07` `P04` day-17 late `REJECT`, `TC-08` `OTHER` + unsupported destination `REFER_COMPLIANCE`).
2. **`tests/test_rbac_and_sod.py`:**
   * `AI_AGENT_SERVICE` calling `/execute` or `/approvals/{id}/decide` returns `403 Forbidden`.
   * `OPS_MAKER` attempting to approve their own case returns `403 Forbidden`.
   * `CUSTOMER` querying another customer's `payment_id` returns `403 Forbidden`.
   * Calling `/execute` twice with the same `Idempotency-Key` returns the cached response without double-incrementing `cumulative_refunded_cents`.