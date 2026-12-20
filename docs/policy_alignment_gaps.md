# Policy Alignment and Agent Integration Gaps

**Review date:** 2026-12-20
**Status:** Assessment of the current demo implementation; not policy or legal approval.

## Documents reviewed

The following locally supplied files were reviewed. They are not included in
this commit:

- `Bank_Payments_Refund_Policy_Business_Only_v04 1 1.pdf` — v0.4 review draft
- `Payment_Refund_Hackathon_Companion_v01 1.pdf`
- `Hackathon_Bank_Transaction_Image_Template_Editable.pdf`
- `Hackathon_Buyer_Paid_Invoice_Template.pdf`

The policy and companion are explicitly review drafts. Their limits, jurisdictions,
and procedures are illustrative and must not be used as approved production rules.

## Verification summary

The payment-specific case-list endpoint behaved correctly in an isolated test
database: an authenticated customer could retrieve a case for their own payment,
and received HTTP 403 for another customer's payment. The route is in
[`refunds.py`](../src/api/endpoints/refunds.py); ownership is checked by
[`get_payment_for_customer`](../src/api/endpoints/deps.py).

Before the agent endpoints were added, the combined backend and knowledge-graph
suite passed 59 tests. After adding and testing the policy endpoints, the full
suite passed 66 tests. After merging the latest retrieval-pipeline work and
connecting policy queries to its input/output guardrails, the full suite passes
73 tests. Additional isolated probes exposed the policy gaps below; a passing
suite does not establish full parity with the companion's scenarios.

## Gaps requiring remediation

| ID | Priority | Gap | Observed behavior and impact |
|---|---|---|---|
| GAP-01 | Critical | Unsupported payment/channel combinations fail open | If no processing window is configured, the guardrail treats the request as within-window; a missing ceiling does not reject it. An isolated P02/MOB proposal returned `APPROVE`, although that combination is absent from the policy matrix. See [`_calculate_deadline`](../src/api/services/guardrail_service.py) and [`_check_financial_limits`](../src/api/services/guardrail_service.py). |
| GAP-02 | High | Product ceiling is not cumulative | The principal check accounts for prior refunds, but the per-type ceiling compares only the current proposed amount. A P04 payment with $9,000 previously refunded and a new $2,000 request passed the $10,000 ceiling. Repeated refunds can therefore exceed the product cap while remaining below original principal. |
| GAP-03 | High | Evidence is optional during decisioning | A P04 merchant-cancellation case with no evidence references was proposed and returned `APPROVE`. Evidence references are optional and are stored but not verified by the guardrail flow. This does not meet the policy's evidence-backed decision and missing-evidence requirements. |
| GAP-04 | High | GOODS/SERVICES reasons are not restricted | The policy limits eligible GOODS/SERVICES requests to defined grounds (such as non-delivery, merchant cancellation, duplicate debit, or proven error). The purpose override implementation has no GOODS/SERVICES branch; an isolated P04 GOODS `DISCRETIONARY` request returned `APPROVE`. |
| GAP-05 | High | Some exception reasons still hit ordinary deadlines | The deadline bypass covers bank error, duplicate debit, and unauthorized payment, but not `PROCESSING_ERROR` or `STATUTORY_REMEDY`. A day-20 P04 processing-error request was rejected, despite the policy allowing operational/legal exception paths to override ordinary windows. |
| GAP-06 | High | No API flow records counterparty-return confirmation | The guardrail requires `return_funds_confirmed` for settled payments, but the validate/propose request schemas and endpoints do not accept or persist that confirmation. Settled cases can be held at `PENDING_COUNTERPARTY` without an API path to advance them after confirmation. |
| GAP-07 | High | Screening and mandatory-rights coverage is incomplete | The customer schema stores a fraud-risk score, but refund guardrails only act on the sanctions flag and destination. The reviewed implementation does not perform refund-beneficiary screening or integrate scheme/legal-rights decisions. Those must not be represented as production-validated controls. |
| GAP-08 | Medium | Image evidence cannot be automatically verified | The image template permits export to PNG or PDF. PNG uploads are explicitly returned as unverified because OCR is absent. PDF verification checks only payment ID, amount, and paid status; it does not validate all invoice fields or the template's invoice/reference linkage. |
| GAP-09 | Medium | Golden tests differ from companion scenarios | Tests named TC-01 through TC-08 do not consistently use the companion's inputs. For example, TC-01 uses P04/WEB rather than P04/MOB; TC-03 uses P02 rather than P05; TC-04 uses P03 rather than P06; TC-08 uses P02/WEB rather than P03/BR. Passing those tests is not equivalent to validating the published golden cases. |
| GAP-10 | Scope | Payment initiation and live execution are not implemented | The API operates on existing payment rows and its execution service updates the local SQLite database. It does not initiate payments, connect to payment rails/correspondents, reconcile returned funds, or send customer notifications. |

## Agent, ingestion, and retrieval integration status

- [`backend_tools.py`](../src/api/tools/backend_tools.py) provides an agent tool
  for cited policy retrieval alongside refund-case tools. It remains a tool
  library; this change does not add a standalone chat/agent orchestrator.
- `POST /api/v1/agent/policy/query` exposes the retrieval pipeline, including
  query/output guardrails and cited answers, to the AI service and authorized
  staff.
- `POST /api/v1/policies/ingest` accepts uploaded policy files but is restricted
  to `OPS_MANAGER` and `COMPLIANCE_OFFICER`; AI agents cannot alter the policy
  corpus. Files are retained under the ignored `data/policies` directory;
  ingestion is synchronous and requires the graph, LLM, and embedding services
  to be configured.
- The companion's baseline-vs-ontology-vs-guardrail comparative evaluation and
  reported metrics are not currently exposed as an agent workflow.

Policy retrieval is advisory. Policy ingestion, refund execution, and approvals
remain human-controlled.

## Refund flows the AI may assist with

The policy's section 11.1 says MOB/WEB requests should run automatic checks and
return an outcome such as `APPROVE`, `PENDING_EVIDENCE`, `REFER_SCHEME`, or
`REJECT`. It does not explicitly grant a generative AI agent authority to approve
or execute a refund. Sections 5 and 10 require evidence-backed decisions,
approval authority and segregation of duties, and prohibit issuing a refund
before returned funds are received or an authorized bank-funded remediation is
recorded. Therefore `APPROVE` from an automated check is an eligibility outcome,
not proof that money has been refunded or permission for the AI to execute it.

Within the current implementation, the AI may assist through these stages:

1. Retrieve payment and case data, check for duplicates, and inspect uploaded
   evidence. Evidence verification is limited (see GAP-03 and GAP-08).
2. Retrieve cited policy guidance and prepare a structured proposal.
3. Run the deterministic guardrails and persist the proposal with its audit
   event. The guardrail result, not the LLM answer, determines the enforced
   decision state and any required approval tier.
4. Route `PENDING_EVIDENCE`, `PENDING_COUNTERPARTY`, `REFER_COMPLIANCE`, and
   `REFER_SCHEME` cases for the needed customer evidence, return confirmation,
   or specialist review. The agent cannot clear these holds by itself.

These are the v0.4 matrix paths on which automated checks can help assess
eligibility. The window and ceiling are necessary conditions only; the payment
must also pass account authority, evidence, purpose, jurisdiction, sanctions and
fraud, cumulative-principal, settlement, and other applicable controls:

| Payment type | Permitted channel(s) | Window | Illustrative ceiling | Required handling |
|---|---|---:|---:|---|
| P01 domestic instant credit | MOB / WEB | 2 hours | USD 20,000 | Cancel before settlement; settled payments use a recall |
| P01 domestic instant credit | BR / API | 1 day | USD 50,000 | Recall after settlement |
| P02 domestic batch transfer | WEB / BR / API | 3 business days | USD 100,000 | Batch cancel before cutoff; otherwise recall |
| P03 international wire | WEB / BR / API | 5 days | USD 50,000 equivalent | Correspondent recall; return is not guaranteed |
| P04 bill / merchant payment | MOB / WEB | 15 days | USD 10,000 | Merchant refund or scheme dispute |
| P05 education remittance | WEB / BR | 10 days | USD 25,000 equivalent | Beneficiary return / recall; no discretionary refund |
| P06 medical remittance | WEB / BR | 10 days | USD 25,000 equivalent | Beneficiary return / recall; no discretionary refund |
| P07 corporate supplier payment | WEB / API / BR | 5 business days | USD 100,000 equivalent | Supplier-authorized return / recall |

Important routing conditions:

- For P05/P06, and for FAMILY/TAX purposes, do not auto-approve a discretionary
  refund. Genuine processing errors, mandatory rights, and beneficiary-approved
  returns must go to specialist review rather than being silently denied.
- Unsupported destination, sanctions/legal-freeze, ownership dispute, fraud
  concern, litigation, or uncertain legal/scheme rights require the relevant
  compliance, legal, or scheme route; do not execute automatically.
- Requests above USD 50,000 equivalent require maker-checker approval; requests
  above USD 200,000 equivalent also require Payments Operations Manager
  approval. Branch and corporate API operating procedures add their own
  controls.
- For settled funds held externally, pursue the applicable recall/return path;
  do not promise success. A refund may be issued only after funds return or
  authorized bank-funded remediation is recorded.

Accordingly, today's AI boundary is **assist, check, and propose**, not
**approve or pay**. The API denies the AI role access to approval decisions and
refund execution. Any future straight-through AI execution would need explicit
bank authorization, approved rules, complete controls, and a reviewed change to
the role and segregation-of-duties model; the draft alone does not provide that
authorization.

## Suggested remediation order

1. Reject unknown payment/channel combinations and enforce cumulative ceilings.
2. Enforce evidence requirements and explicit eligible reason codes before
   decision proposals can become `APPROVE`.
3. Add a controlled, auditable counterparty-confirmation workflow and complete
   exception handling for operational errors and mandatory remedies.
4. Align automated tests with the companion's exact TC-01–TC-08 inputs.
5. Add comparative evaluation for baseline RAG, ontology-enhanced RAG, and
   guardrail-assisted decisions; add durable background ingestion jobs if policy
   documents exceed the synchronous API's operational limits.
6. Keep the system in demo mode until the draft policy is approved and live
   screening, payment-rail, reconciliation, and notification integrations exist.
