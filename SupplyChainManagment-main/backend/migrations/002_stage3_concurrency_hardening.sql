-- Stage 3: PostgreSQL Multi-Worker Concurrency Hardening
-- Safe to run idempotently on existing Neon / PostgreSQL databases.

ALTER TABLE IF EXISTS public.approval_requests
    ADD COLUMN IF NOT EXISTS requester_user_id TEXT;

ALTER TABLE IF EXISTS public.approval_requests
    ADD COLUMN IF NOT EXISTS escalated_level TEXT;

CREATE TABLE IF NOT EXISTS public.scm_approval_escalations (
    approval_id TEXT NOT NULL,
    escalated_level TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    escalated_at TEXT NOT NULL,
    PRIMARY KEY (approval_id, escalated_level)
);

CREATE TABLE IF NOT EXISTS public.scm_approval_metadata (
    approval_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    requester_user_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);
