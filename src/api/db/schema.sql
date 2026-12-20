-- Database schema for Intelligent Refund Processing Engine (Policy v0.4)
-- SQLite DDL for all 7 tables with indexes

-- Enable foreign keys and WAL mode on connection
-- PRAGMA journal_mode=WAL;
-- PRAGMA foreign_keys=ON;
-- PRAGMA busy_timeout=5000;

-- 1. users table: RBAC demo accounts for Swagger testing
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN (
        'CUSTOMER', 'OPS_MAKER', 'OPS_CHECKER', 'OPS_MANAGER', 
        'COMPLIANCE_OFFICER', 'AI_AGENT_SERVICE'
    )),
    linked_customer_id TEXT NULL,
    is_active INTEGER DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 2. customers table: Seeded from Excel (10K rows)
CREATE TABLE IF NOT EXISTS customers (
    customer_id TEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    segment TEXT NOT NULL CHECK (segment IN ('RET', 'PRM', 'SME', 'CORP', 'INST')),
    kyc_status TEXT NOT NULL CHECK (kyc_status IN ('VERIFIED', 'PENDING', 'REJECTED', 'SUSPENDED')),
    account_status TEXT NOT NULL CHECK (account_status IN ('ACTIVE', 'DORMANT', 'FROZEN', 'CLOSED')),
    sanctions_flag INTEGER DEFAULT 0 CHECK (sanctions_flag IN (0, 1)),
    fraud_risk_score REAL DEFAULT 0.0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 3. payments table: Original payment records (seeded from Excel)
CREATE TABLE IF NOT EXISTS payments (
    payment_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    channel TEXT NOT NULL CHECK (channel IN ('MOB', 'WEB', 'BR', 'API', 'RM')),
    type_code TEXT NOT NULL CHECK (type_code IN ('P01', 'P02', 'P03', 'P04', 'P05', 'P06', 'P07')),
    purpose_code TEXT NOT NULL CHECK (purpose_code IN (
        'GOODS', 'SERVICES', 'FAMILY', 'SUPPLIER', 'EDUCATION', 
        'MEDICAL', 'TAX', 'OTHER', 'MISSING'
    )),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    currency TEXT NOT NULL,
    fx_reference_rate TEXT NOT NULL,  -- Decimal string e.g., '0.85'
    origin_country TEXT NOT NULL,
    destination_country TEXT NOT NULL,
    beneficiary_id TEXT,
    beneficiary_name TEXT,
    execution_time TEXT NOT NULL,  -- ISO-8601
    settlement_status TEXT NOT NULL CHECK (settlement_status IN (
        'PENDING', 'SETTLED', 'FAILED', 'NOT_SETTLED', 'IN_PROGRESS', 'CANCELLED'
    )),
    payment_status TEXT NOT NULL,
    original_fees_cents INTEGER DEFAULT 0,
    cumulative_refunded_cents INTEGER DEFAULT 0,
    policy_version TEXT DEFAULT 'v0.4',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id) ON DELETE RESTRICT
);

-- 4. refund_cases table: Refund request cases with state machine
CREATE TABLE IF NOT EXISTS refund_cases (
    case_id TEXT PRIMARY KEY,
    payment_id TEXT NOT NULL,
    requester_id TEXT NOT NULL,
    channel TEXT NOT NULL CHECK (channel IN ('WEB', 'MOB', 'API', 'BR', 'CONTACT_CENTER')),
    request_time TEXT NOT NULL,  -- ISO-8601
    requested_amount_cents INTEGER NOT NULL CHECK (requested_amount_cents > 0),
    reason_code TEXT NOT NULL CHECK (reason_code IN (
        'BANK_ERROR', 'DUPLICATE_DEBIT', 'UNAUTHORIZED', 'BENEFICIARY_RETURN',
        'MERCHANT_CANCEL', 'PROCESSING_ERROR', 'STATUTORY_REMEDY', 'DISCRETIONARY'
    )),
    case_classification TEXT CHECK (case_classification IN (
        'ERROR', 'DISPUTE', 'AUTHORIZED_RETURN', 'DISCRETIONARY'
    )),
    evidence_refs TEXT,  -- JSON array of evidence file references
    decision_state TEXT NOT NULL CHECK (decision_state IN (
        'APPROVE', 'REJECT', 'PENDING_EVIDENCE', 'PENDING_COUNTERPARTY',
        'REFER_COMPLIANCE', 'REFER_SCHEME', 'CANCELLED'
    )),
    eligibility TEXT CHECK (eligibility IN ('true', 'false', 'conditional')),
    matched_rule_ids TEXT,  -- JSON array of matched policy rule IDs
    calculated_deadline TEXT,  -- ISO-8601
    permitted_amount_cents INTEGER,
    compliance_status TEXT,
    human_approval_required INTEGER DEFAULT 0 CHECK (human_approval_required IN (0, 1)),
    explanation TEXT,
    next_action TEXT,
    external_recall_reference TEXT,
    refund_posting_id TEXT,
    return_funds_confirmed INTEGER DEFAULT 0 CHECK (return_funds_confirmed IN (0, 1)),
    status TEXT DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED', 'CANCELLED')),
    version INTEGER DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (payment_id) REFERENCES payments(payment_id) ON DELETE RESTRICT
);

-- 5. approval_requests table: Maker-Checker, Manager, Compliance approval queue
CREATE TABLE IF NOT EXISTS approval_requests (
    approval_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    required_tier TEXT NOT NULL CHECK (required_tier IN (
        'STANDARD', 'MAKER_CHECKER', 'OPS_MANAGER', 'COMPLIANCE_CLEARANCE'
    )),
    maker_id TEXT NOT NULL,
    checker_id TEXT NULL,
    manager_id TEXT NULL,
    compliance_officer_id TEXT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'PENDING', 'CHECKER_APPROVED', 'APPROVED', 'REJECTED'
    )),
    comments TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (case_id) REFERENCES refund_cases(case_id) ON DELETE CASCADE,
    FOREIGN KEY (maker_id) REFERENCES users(user_id) ON DELETE RESTRICT,
    FOREIGN KEY (checker_id) REFERENCES users(user_id) ON DELETE RESTRICT,
    FOREIGN KEY (manager_id) REFERENCES users(user_id) ON DELETE RESTRICT,
    FOREIGN KEY (compliance_officer_id) REFERENCES users(user_id) ON DELETE RESTRICT
);

-- 6. audit_events table: Append-only event log with SHA-256 hash chaining
CREATE TABLE IF NOT EXISTS audit_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,  -- ISO-8601
    actor TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN (
        'CASE_CREATED', 'CASE_LINKED', 'GUARDRAIL_RUN', 'DECISION_PROPOSED',
        'APPROVAL_REQUESTED', 'APPROVAL_DECIDED', 'REFUND_POSTED', 
        'CASE_CLOSED', 'EVIDENCE_VERIFIED', 'COMPLIANCE_REVIEWED',
        'COUNTERPARTY_CONFIRMED'
    )),
    payload_json TEXT NOT NULL,
    prev_hash TEXT,
    event_hash TEXT NOT NULL,
    FOREIGN KEY (case_id) REFERENCES refund_cases(case_id) ON DELETE CASCADE
);

-- 7. idempotency_keys table: Idempotency protection for POST endpoints
CREATE TABLE IF NOT EXISTS idempotency_keys (
    idempotency_key TEXT PRIMARY KEY,
    endpoint TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    response_status INTEGER NOT NULL,
    response_body TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP DEFAULT (datetime('now', '+1 day'))
);

-- Synthetic decision examples are reference fixtures, not live refund cases.
CREATE TABLE IF NOT EXISTS synthetic_test_cases (
    scenario_id TEXT PRIMARY KEY,
    payment_id TEXT NOT NULL,
    expected_decision TEXT NOT NULL,
    generated_request_timestamp TEXT,
    generated_refund_reason TEXT,
    generated_requested_amount_cents INTEGER,
    generated_requested_currency TEXT,
    expected_action TEXT,
    policy_rule_references TEXT,
    decision_rationale TEXT,
    source_file TEXT NOT NULL,
    source_row_json TEXT NOT NULL,
    FOREIGN KEY (payment_id) REFERENCES payments(payment_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_synthetic_test_cases_payment_id
ON synthetic_test_cases(payment_id);

-- Policy ingestion job history (tracks background and synchronous ingestion runs)
CREATE TABLE IF NOT EXISTS ingestion_jobs (
    job_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    stored_filename TEXT NOT NULL,
    actor_user_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED')),
    records INTEGER DEFAULT 0,
    chunks_indexed INTEGER DEFAULT 0,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_created_at ON ingestion_jobs(created_at);

-- Indexes for performance
CREATE INDEX IF NOT EXISTS idx_payments_customer_id ON payments(customer_id);
CREATE INDEX IF NOT EXISTS idx_payments_payment_id ON payments(payment_id);
CREATE INDEX IF NOT EXISTS idx_refund_cases_payment_id ON refund_cases(payment_id);
CREATE INDEX IF NOT EXISTS idx_refund_cases_status ON refund_cases(status);

-- Policy Section 8: Unique open case per (payment_id, reason_code)
CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_open_case 
ON refund_cases(payment_id, reason_code) WHERE status = 'OPEN';

CREATE INDEX IF NOT EXISTS idx_approval_requests_case_id ON approval_requests(case_id);
CREATE INDEX IF NOT EXISTS idx_approval_requests_status ON approval_requests(status);
CREATE INDEX IF NOT EXISTS idx_audit_events_case_id ON audit_events(case_id);
CREATE INDEX IF NOT EXISTS idx_audit_events_timestamp ON audit_events(timestamp);
CREATE INDEX IF NOT EXISTS idx_audit_events_event_id ON audit_events(event_id);

CREATE TRIGGER IF NOT EXISTS audit_events_no_update
BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events is append-only');
END;

CREATE TRIGGER IF NOT EXISTS audit_events_no_delete
BEFORE DELETE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events is append-only');
END;

-- Trigger to update updated_at timestamp on refund_cases (preserve ISO-8601)
CREATE TRIGGER IF NOT EXISTS update_refund_cases_timestamp 
AFTER UPDATE ON refund_cases
FOR EACH ROW
WHEN OLD.updated_at = NEW.updated_at  -- Only update if not already updated
BEGIN
    UPDATE refund_cases SET updated_at = datetime('now') WHERE case_id = NEW.case_id;
END;

-- Trigger to update updated_at timestamp on approval_requests (preserve ISO-8601)
CREATE TRIGGER IF NOT EXISTS update_approval_requests_timestamp 
AFTER UPDATE ON approval_requests
FOR EACH ROW
WHEN OLD.updated_at = NEW.updated_at  -- Only update if not already updated
BEGIN
    UPDATE approval_requests SET updated_at = datetime('now') WHERE approval_id = NEW.approval_id;
END;