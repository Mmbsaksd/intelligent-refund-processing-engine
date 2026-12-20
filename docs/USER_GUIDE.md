# User Guide

This guide walks through each screen of the Intelligent Refund Processing Engine web application (`http://localhost:5173`).

## 1. Login (`/login`)

- Click any seeded account chip to fill the username, then enter your configured `DEMO_PASSWORD`:
  - `customer_demo` (`CUSTOMER`) — submit and view only own payments/refunds.
  - `ops_maker` (`OPS_MAKER`) — create cases, validate guardrails, confirm returned funds, execute approved cases.
  - `ops_checker` (`OPS_CHECKER`) — approve/reject `MAKER_CHECKER` and first-stage `OPS_MANAGER` requests.
  - `ops_manager` (`OPS_MANAGER`) — final `OPS_MANAGER` approvals, policy ingestion, user activation.
  - `compliance_officer` (`COMPLIANCE_OFFICER`) — compliance clearance, policy ingestion, audit review.
  - `ai_agent_service` (`AI_AGENT_SERVICE`) — policy Q&A and proposal-only orchestration (cannot approve or execute).
- Unauthenticated visits automatically redirect to `/login`.

## 2. Dashboard (`/`)

Displays live metrics computed directly from SQLite:
- Total refund cases (open/closed), approved, rejected, pending approvals, under review/holds, and refunded volume.
- Decision distribution bars and recent cases / audit activity.
- **System Readiness** snapshot from `/health/ready` (`sqlite`, `neo4j`, `embeddings`, `llm`).

## 3. Payments (`/payments`)

- Search payments by payment ID, customer ID, or beneficiary name, and filter by channel (`MOB`, `WEB`, `BR`, `API`, `RM`).
- Click **Inspect** to view corridor, FX rate, cumulative refunded amount, remaining refundable balance, and linked refund cases.
- Click **Refund** to jump straight to Create Refund pre-filled with that payment.

## 4. Create Refund & Evidence Upload (`/refunds/new`)

1. Select the payment and review the remaining refundable balance.
2. Enter the refund amount, channel, reason code, and optional description/question.
   - For `CONTACT_CENTER`, check the step-up verification box (`X-StepUp-Verified`).
3. **Upload supporting evidence (PDF or PNG):** click **Upload & Verify** to check the document against the payment ID, amount, status, currency, and invoice reference.
   - Text-based PDFs are checked automatically. PNG images are stored safely but marked **unverified** (no OCR configured) and fail closed.
4. Submit:
   - Staff/agent roles run full orchestration (`POST /api/v1/agent/refunds/orchestrate`), including optional advisory Neo4j policy retrieval.
   - Customers submit a refund request scoped strictly to their own payments.

## 5. Refund Cases (`/refunds`) & Case Details (`/refunds/:caseId`)

- Filter cases by search query, case status (`OPEN`, `CLOSED`, `CANCELLED`), or decision state.
- On **Case Details**:
  - Review refund summary, payment info, customer screening fields (masked for AI), matched rule IDs, explanation, approval history, and SHA-256 audit timeline.
  - Click **Validate Guardrails** to re-run Policy v0.4 rules deterministically.
  - Click **Re-run Orchestration** to re-evaluate the open case (for example after uploading verified evidence or confirming returned funds).
  - **Confirm Counterparty Return (staff only):** visible on open `SETTLED` payments; enter the external recall reference to clear `PENDING_COUNTERPARTY`.
  - **Execute Refund (Simulator):** visible only to authorized staff on open `APPROVE` cases after required approvals are complete. Posts a **simulated** refund in SQLite; no real bank transfer is sent.

## 6. Approval Queue (`/approvals`)

- Visible to `OPS_CHECKER`, `OPS_MANAGER`, and `COMPLIANCE_OFFICER`.
- Displays only pending approvals for your role tier.
- Enter optional review comments and click **Approve** or **Reject**, then confirm in the dialog. The backend enforces maker-checker segregation of duties.

## 7. Policy Assistant (`/policy-assistant`)

- Enter a natural-language refund policy question and choose `Top K`.
- Displays:
  - Generated advisory answer with `[S1]` citations (or `insufficient_evidence` when the policy documents do not cover the question).
  - Retrieval mode badge (`hybrid`, `vector_only`, or `keyword_only`) and **Partial retrieval** warning if one search channel failed.
  - Expandable **Retrieval Diagnostics & Stage Timings**.
  - **Supporting Evidence** cards showing chunk text, RRF/vector/keyword scores, extracted entities, graph relationships, and FIBO ontology alignments.

## 8. Policy Administration (`/policy-admin`)

- **Upload Policy Document** (`OPS_MANAGER`, `COMPLIANCE_OFFICER`): accepts PDF, DOCX, XLSX, or XLSM up to `MAX_POLICY_UPLOAD_MB` (default `25 MB`). Triggers asynchronous background ingestion via the existing `IngestionPipeline`.
- **Neo4j Knowledge Graph Status:** read-only view of the configured database, index states (`ONLINE`), embedding dimensions, and node/relationship counts.
- **Ingestion History:** auto-polls `QUEUED`/`RUNNING` jobs and displays record/chunk counts or processing errors.

## 9. Audit History (`/audit`)

- Search append-only audit events by case ID or event type.
- Displays actor, timestamp, SHA-256 hash, and live chain-integrity status (`VERIFIED` or `FAILED`).

## 10. Users & Roles (`/users`)

- Read-only account list for `OPS_MANAGER` and `COMPLIANCE_OFFICER` (password hashes are never exposed).
- `OPS_MANAGER` can activate/deactivate accounts (cannot deactivate their own active account).
