-- DRAFT MIGRATION 006: PO Documents, Extractions, Extraction Fields, and Outbox Tenant Scoping
-- STATUS: DRAFT ONLY — DO NOT APPLY TO NEON WITHOUT REVIEW AND EXPLICIT APPROVAL.
-- EXECUTION OWNER: Run as `supply_chain_admin` (owner of `public` and `scm` schemas and `scm.order_events`).
-- ORDERING: Apply AFTER 004, 005, and 003_rls_tenant_policies_DRAFT.sql (006 defines explicit RLS for all four po_* tables and preserves NO FORCE ROW LEVEL SECURITY on po_extraction_outbox).

CREATE TABLE IF NOT EXISTS public.po_documents (
    document_id       TEXT PRIMARY KEY,
    tenant_id         TEXT NOT NULL,
    plant_id          TEXT NOT NULL,
    intake_channel    TEXT NOT NULL CHECK (intake_channel IN ('email', 'upload', 'bulk_upload', 'api')),
    filename          TEXT NOT NULL,
    source_ref        TEXT,
    file_sha256       TEXT NOT NULL,
    storage_uri       TEXT NOT NULL,
    object_key        TEXT NOT NULL,
    mime_type         TEXT NOT NULL,
    size_bytes        BIGINT NOT NULL,
    page_count        INT,
    status            TEXT NOT NULL DEFAULT 'STORED'
                      CHECK (status IN (
                          'RECEIVED', 'STORED', 'QUEUED', 'EXTRACTING',
                          'EXTRACTED', 'NEEDS_INFORMATION', 'PENDING_REVIEW',
                          'READY_FOR_VALIDATION', 'ORDER_CREATED', 'FAILED'
                      )),
    version           INT NOT NULL DEFAULT 1,
    linked_order_id   TEXT,
    correlation_id    TEXT,
    pubsub_message_id TEXT,
    created_by        TEXT NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_po_documents_tenant_sha256 UNIQUE (tenant_id, file_sha256),
    CONSTRAINT uq_po_documents_tenant_doc UNIQUE (tenant_id, document_id)
);

CREATE INDEX IF NOT EXISTS idx_po_documents_tenant_status
    ON public.po_documents (tenant_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS public.po_extractions (
    extraction_id       TEXT PRIMARY KEY,
    tenant_id           TEXT NOT NULL,
    document_id         TEXT NOT NULL,
    order_id            TEXT,
    extractor_provider  TEXT NOT NULL,
    extractor_version   TEXT NOT NULL,
    attempt_no          INT NOT NULL DEFAULT 1,
    status              TEXT NOT NULL,
    overall_confidence  NUMERIC(5, 4),
    missing_fields_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    error_code          TEXT,
    error_message       TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_po_extractions_tenant_ext UNIQUE (tenant_id, extraction_id),
    CONSTRAINT uq_po_extractions_tenant_doc_attempt UNIQUE (tenant_id, document_id, attempt_no),
    CONSTRAINT fk_po_extractions_document_tenant
        FOREIGN KEY (tenant_id, document_id)
        REFERENCES public.po_documents (tenant_id, document_id)
        ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_po_extractions_tenant_doc
    ON public.po_extractions (tenant_id, document_id);

CREATE TABLE IF NOT EXISTS public.po_extraction_fields (
    field_id        TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL,
    extraction_id   TEXT NOT NULL,
    field_path      TEXT NOT NULL,
    extracted_value TEXT,
    confidence      NUMERIC(5, 4) NOT NULL,
    page_number     INT NOT NULL DEFAULT 1,
    source_snippet  TEXT,
    corrected_value TEXT,
    corrected_by    TEXT,
    corrected_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_po_extraction_fields_ext_path UNIQUE (extraction_id, field_path),
    CONSTRAINT fk_po_extraction_fields_extraction_tenant
        FOREIGN KEY (tenant_id, extraction_id)
        REFERENCES public.po_extractions (tenant_id, extraction_id)
        ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_po_extraction_fields_tenant_ext
    ON public.po_extraction_fields (tenant_id, extraction_id);

-- Outbox for Intake -> Pub/Sub extraction publication (separate from scm.order_events)
CREATE TABLE IF NOT EXISTS public.po_extraction_outbox (
    event_id          BIGSERIAL PRIMARY KEY,
    tenant_id         TEXT NOT NULL,
    plant_id          TEXT NOT NULL,
    document_id       TEXT NOT NULL,
    object_key        TEXT NOT NULL,
    sha256            TEXT NOT NULL,
    dedupe_key        TEXT UNIQUE NOT NULL,
    status            TEXT NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending', 'processing', 'published', 'failed')),
    attempts          INT NOT NULL DEFAULT 0,
    max_attempts      INT NOT NULL DEFAULT 5 CHECK (max_attempts >= 1),
    next_attempt_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    lease_until       TIMESTAMPTZ,
    lease_token       TEXT,
    pubsub_message_id TEXT,
    published_at      TIMESTAMPTZ,
    last_error        TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT fk_po_extraction_outbox_document_tenant
        FOREIGN KEY (tenant_id, document_id)
        REFERENCES public.po_documents (tenant_id, document_id)
        ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_po_extraction_outbox_pending
    ON public.po_extraction_outbox (status, next_attempt_at, event_id)
    WHERE status IN ('pending', 'processing');

-- Idempotent column guards for pre-existing local/dev tables
ALTER TABLE public.po_documents ADD COLUMN IF NOT EXISTS filename TEXT;
ALTER TABLE public.po_documents ADD COLUMN IF NOT EXISTS version INT NOT NULL DEFAULT 1;
ALTER TABLE public.po_documents ADD COLUMN IF NOT EXISTS linked_order_id TEXT;
ALTER TABLE public.po_documents ADD COLUMN IF NOT EXISTS correlation_id TEXT;
ALTER TABLE public.po_documents ADD COLUMN IF NOT EXISTS pubsub_message_id TEXT;
ALTER TABLE public.po_extraction_outbox ADD COLUMN IF NOT EXISTS lease_until TIMESTAMPTZ;
ALTER TABLE public.po_extraction_outbox ADD COLUMN IF NOT EXISTS lease_token TEXT;
ALTER TABLE public.po_extraction_outbox ADD COLUMN IF NOT EXISTS max_attempts INT NOT NULL DEFAULT 5;

-- Strict RLS on PO document, extraction, and field tables (both ENABLE and FORCE)
ALTER TABLE public.po_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.po_documents FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_policy ON public.po_documents;
CREATE POLICY tenant_isolation_policy ON public.po_documents FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

ALTER TABLE public.po_extractions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.po_extractions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_policy ON public.po_extractions;
CREATE POLICY tenant_isolation_policy ON public.po_extractions FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

ALTER TABLE public.po_extraction_fields ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.po_extraction_fields FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_policy ON public.po_extraction_fields;
CREATE POLICY tenant_isolation_policy ON public.po_extraction_fields FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

-- On po_extraction_outbox: ENABLE RLS (without FORCE) so:
--   1. `supply_chain_user` (non-owner) is strictly bound by tenant_isolation_policy.
--   2. Narrowly scoped SECURITY DEFINER relay functions owned by `supply_chain_admin`
--      (table owner) can claim/acknowledge outbox batches across tenants without
--      granting BYPASSRLS to `supply_chain_user` or using spoofable GUCs.
ALTER TABLE public.po_extraction_outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.po_extraction_outbox NO FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_policy ON public.po_extraction_outbox;
CREATE POLICY tenant_isolation_policy ON public.po_extraction_outbox FOR ALL
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

-- Cross-tenant outbox relay claim helper (short transaction; publish occurs AFTER commit)
CREATE OR REPLACE FUNCTION public.claim_po_extraction_outbox_batch(
    p_limit INT DEFAULT 25,
    p_lease_seconds INT DEFAULT 60
)
RETURNS TABLE (
    event_id BIGINT,
    tenant_id TEXT,
    plant_id TEXT,
    document_id TEXT,
    object_key TEXT,
    sha256 TEXT,
    dedupe_key TEXT,
    attempts INT,
    max_attempts INT,
    lease_token TEXT
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_limit INT := LEAST(GREATEST(COALESCE(p_limit, 25), 1), 100);
    v_lease INT := LEAST(GREATEST(COALESCE(p_lease_seconds, 60), 5), 300);
BEGIN
    -- Prevent events claimed on their final attempt from staying stuck in 'processing'
    -- if the worker crashes before calling mark_po_extraction_outbox_published/retry_or_failed.
    UPDATE public.po_extraction_outbox o
    SET status = 'failed',
        lease_until = NULL,
        lease_token = NULL,
        last_error = COALESCE(NULLIF(o.last_error, ''), 'Processing lease expired at max_attempts')
    WHERE o.status = 'processing'
      AND o.lease_until IS NOT NULL
      AND o.lease_until <= now()
      AND o.attempts >= o.max_attempts;

    RETURN QUERY
    WITH claimed AS (
        SELECT o.event_id
        FROM public.po_extraction_outbox o
        WHERE o.attempts < o.max_attempts
          AND (
              (o.status = 'pending' AND o.next_attempt_at <= now())
              OR (o.status = 'processing' AND o.lease_until IS NOT NULL AND o.lease_until <= now())
          )
        ORDER BY o.next_attempt_at, o.event_id
        LIMIT v_limit
        FOR UPDATE SKIP LOCKED
    )
    UPDATE public.po_extraction_outbox o
    SET status = 'processing',
        attempts = o.attempts + 1,
        lease_until = now() + make_interval(secs => v_lease),
        lease_token = md5(random()::text || clock_timestamp()::text || o.event_id::text || (o.attempts + 1)::text)
    FROM claimed c
    WHERE o.event_id = c.event_id
    RETURNING o.event_id, o.tenant_id, o.plant_id, o.document_id,
              o.object_key, o.sha256, o.dedupe_key, o.attempts, o.max_attempts, o.lease_token;
END;
$$;

-- Mark claimed outbox event as published (called in a separate transaction after Pub/Sub ACK)
CREATE OR REPLACE FUNCTION public.mark_po_extraction_outbox_published(
    p_event_id BIGINT,
    p_tenant_id TEXT,
    p_lease_token TEXT,
    p_pubsub_message_id TEXT
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_updated INT := 0;
BEGIN
    IF p_tenant_id IS NULL OR btrim(p_tenant_id) = ''
       OR p_lease_token IS NULL OR btrim(p_lease_token) = ''
       OR p_pubsub_message_id IS NULL OR btrim(p_pubsub_message_id) = '' THEN
        RETURN FALSE;
    END IF;
    UPDATE public.po_extraction_outbox o
    SET status = 'published',
        pubsub_message_id = p_pubsub_message_id,
        published_at = now(),
        lease_until = NULL,
        lease_token = NULL,
        last_error = NULL
    WHERE o.event_id = p_event_id
      AND o.tenant_id = p_tenant_id
      AND o.status = 'processing'
      AND o.lease_token = p_lease_token;
    GET DIAGNOSTICS v_updated = ROW_COUNT;
    RETURN v_updated = 1;
END;
$$;

-- Requeue for retry or transition to terminal 'failed' once max_attempts is reached
CREATE OR REPLACE FUNCTION public.mark_po_extraction_outbox_retry_or_failed(
    p_event_id BIGINT,
    p_tenant_id TEXT,
    p_lease_token TEXT,
    p_error TEXT,
    p_backoff_seconds INT DEFAULT 30
)
RETURNS TEXT
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_backoff INT := LEAST(GREATEST(COALESCE(p_backoff_seconds, 30), 5), 3600);
    v_status TEXT;
BEGIN
    IF p_tenant_id IS NULL OR btrim(p_tenant_id) = ''
       OR p_lease_token IS NULL OR btrim(p_lease_token) = '' THEN
        RETURN NULL;
    END IF;
    UPDATE public.po_extraction_outbox o
    SET status = CASE WHEN o.attempts >= o.max_attempts THEN 'failed' ELSE 'pending' END,
        lease_until = NULL,
        lease_token = NULL,
        next_attempt_at = CASE
            WHEN o.attempts >= o.max_attempts THEN o.next_attempt_at
            ELSE now() + make_interval(secs => v_backoff)
        END,
        last_error = LEFT(COALESCE(p_error, ''), 2000)
    WHERE o.event_id = p_event_id
      AND o.tenant_id = p_tenant_id
      AND o.status = 'processing'
      AND o.lease_token = p_lease_token
    RETURNING o.status INTO v_status;
    RETURN v_status;
END;
$$;

-- Runtime grants for application role `supply_chain_user`
REVOKE ALL ON FUNCTION public.claim_po_extraction_outbox_batch(INT, INT) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.mark_po_extraction_outbox_published(BIGINT, TEXT, TEXT, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.mark_po_extraction_outbox_retry_or_failed(BIGINT, TEXT, TEXT, TEXT, INT) FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE, DELETE
    ON public.po_documents, public.po_extractions, public.po_extraction_fields, public.po_extraction_outbox
    TO supply_chain_user;
GRANT USAGE, SELECT ON SEQUENCE public.po_extraction_outbox_event_id_seq TO supply_chain_user;
GRANT EXECUTE ON FUNCTION public.claim_po_extraction_outbox_batch(INT, INT) TO supply_chain_user;
GRANT EXECUTE ON FUNCTION public.mark_po_extraction_outbox_published(BIGINT, TEXT, TEXT, TEXT) TO supply_chain_user;
GRANT EXECUTE ON FUNCTION public.mark_po_extraction_outbox_retry_or_failed(BIGINT, TEXT, TEXT, TEXT, INT) TO supply_chain_user;

-- Multi-tenant column for scm.order_events (nullable; NO RLS enabled on scm.order_events).
-- NOTE: Because 003 enables FORCE ROW LEVEL SECURITY on public.customer_orders, an automatic
-- cross-tenant backfill cannot safely read customer_orders when no app.tenant_id is set.
-- Historical scm.order_events rows therefore remain NULL here and must be backfilled via
-- a separately controlled, audited per-tenant job. Newly created order_events must set tenant_id.
ALTER TABLE scm.order_events
    ADD COLUMN IF NOT EXISTS tenant_id TEXT;

CREATE INDEX IF NOT EXISTS idx_scm_order_events_tenant_pending
    ON scm.order_events (tenant_id, status, next_attempt_at, event_id)
    WHERE status IN ('pending', 'processing');
