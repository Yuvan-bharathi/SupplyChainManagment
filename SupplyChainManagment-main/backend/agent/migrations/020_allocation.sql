-- ============================================================================
-- Migration: 020_allocation.sql
-- Description: Inventory Agent v3 Scarce Material Allocation Intelligence +
--              v2 review queue prerequisite, read-only public views in scm,
--              and synthetic commercial/substitute tables.
-- ============================================================================

-- 1. Read-only views in scm pointing at public inbound & production tables
CREATE OR REPLACE VIEW scm.asns AS SELECT * FROM public.asns;
CREATE OR REPLACE VIEW scm.asn_lines AS SELECT * FROM public.asn_lines;
CREATE OR REPLACE VIEW scm.purchase_orders AS SELECT * FROM public.purchase_orders;
CREATE OR REPLACE VIEW scm.purchase_order_lines AS SELECT * FROM public.purchase_order_lines;
CREATE OR REPLACE VIEW scm.supplier_delay_events AS SELECT * FROM public.supplier_delay_events;
CREATE OR REPLACE VIEW scm.production_work_orders AS SELECT * FROM public.production_work_orders;

-- 2. Mark synthetic vs dataset orders on scm.customer_orders
ALTER TABLE scm.customer_orders ADD COLUMN IF NOT EXISTS is_synthetic BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE scm.customer_orders ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

-- 3. Approved substitutes (synthetic until real master data is loaded)
CREATE TABLE IF NOT EXISTS scm.approved_substitutes (
    substitute_id              TEXT PRIMARY KEY,
    material_id                TEXT NOT NULL,
    substitute_material_id     TEXT NOT NULL,
    product_id                 TEXT, -- NULL = approved for all products using the material
    conversion_ratio           NUMERIC(10,4) NOT NULL DEFAULT 1, -- 1 unit of material = ratio units of substitute
    max_substitution_pct       NUMERIC(5,2) NOT NULL DEFAULT 100,
    cost_delta_per_unit        NUMERIC(12,4) NOT NULL DEFAULT 0,
    requires_customer_approval BOOLEAN NOT NULL DEFAULT FALSE,
    valid_from                 DATE,
    valid_to                   DATE,
    is_synthetic               BOOLEAN NOT NULL DEFAULT TRUE,
    tenant_id                  TEXT NOT NULL DEFAULT 'T001',
    created_at                 TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 4. Customer commercial terms (synthetic until real commercial master is loaded)
CREATE TABLE IF NOT EXISTS scm.customer_commercial_terms (
    customer_id              TEXT PRIMARY KEY,
    customer_tier            TEXT NOT NULL DEFAULT 'standard' CHECK (customer_tier IN ('strategic', 'key', 'standard')),
    late_penalty_pct_per_day NUMERIC(6,3) NOT NULL DEFAULT 0,
    penalty_cap_pct          NUMERIC(6,3) NOT NULL DEFAULT 0,
    grace_days               INT NOT NULL DEFAULT 0,
    line_stop_clause         BOOLEAN NOT NULL DEFAULT FALSE,
    is_synthetic             BOOLEAN NOT NULL DEFAULT TRUE,
    tenant_id                TEXT NOT NULL DEFAULT 'T001',
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 5. Allocation cost parameters (all values are business ASSUMPTIONS)
CREATE TABLE IF NOT EXISTS scm.allocation_cost_params (
    param        TEXT PRIMARY KEY,
    value        NUMERIC NOT NULL,
    note         TEXT,
    is_synthetic BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 6. Order notes (untrusted plain-text notes/emails attached to orders)
CREATE TABLE IF NOT EXISTS scm.order_notes (
    note_id      BIGSERIAL PRIMARY KEY,
    order_id     TEXT NOT NULL,
    note_text    TEXT NOT NULL,
    source       TEXT NOT NULL DEFAULT 'customer_email',
    is_synthetic BOOLEAN NOT NULL DEFAULT TRUE,
    tenant_id    TEXT NOT NULL DEFAULT 'T001',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 7. Allocation conflicts
CREATE TABLE IF NOT EXISTS scm.allocation_conflicts (
    conflict_id   TEXT PRIMARY KEY,
    plant_id      TEXT NOT NULL,
    material_ids  TEXT[] NOT NULL,
    order_ids     TEXT[] NOT NULL,
    orderset_hash TEXT NOT NULL,
    trigger       TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('open', 'proposal_ready', 'approved', 'rejected', 'superseded', 'expired', 'closed')),
    detected_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Idempotency: at most one open/proposal_ready conflict per (plant_id, orderset_hash)
CREATE UNIQUE INDEX IF NOT EXISTS uq_scm_alloc_conflict_active
    ON scm.allocation_conflicts (plant_id, orderset_hash)
    WHERE status IN ('open', 'proposal_ready');

-- 8. Allocation proposals (pending planner approval)
CREATE TABLE IF NOT EXISTS scm.allocation_proposals (
    proposal_id        TEXT PRIMARY KEY,
    conflict_id        TEXT NOT NULL REFERENCES scm.allocation_conflicts(conflict_id),
    status             TEXT NOT NULL CHECK (status IN ('pending_approval', 'approved', 'rejected', 'stale', 'expired', 'superseded', 'needs_information')),
    options            JSONB NOT NULL,
    recommended_option TEXT,
    baselines          JSONB NOT NULL,
    risk_signals       JSONB NOT NULL DEFAULT '[]',
    verifier_report    JSONB NOT NULL,
    rationale          TEXT,
    mode               TEXT NOT NULL,
    votes              JSONB,
    prompt_version     TEXT,
    model_id           TEXT,
    tool_trace         JSONB DEFAULT '[]',
    llm_calls          INT DEFAULT 0,
    repair_count       INT DEFAULT 0,
    duration_ms        INT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at         TIMESTAMPTZ NOT NULL,
    decided_by         TEXT,
    decided_at         TIMESTAMPTZ,
    decision_option    TEXT,
    decision_note      TEXT
);

-- 9. Allocation events outbox for the Order Orchestrator
CREATE TABLE IF NOT EXISTS scm.allocation_events (
    event_id    BIGSERIAL PRIMARY KEY,
    order_id    TEXT NOT NULL,
    event_type  TEXT NOT NULL CHECK (event_type IN ('reallocated_in', 'reallocated_out', 'promise_at_risk', 'awaiting_substitute_approval')),
    proposal_id TEXT,
    payload     JSONB NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    consumed_at TIMESTAMPTZ
);

-- 10. v2 Prerequisite: Inventory review queue for failed/needs_information proposals
CREATE TABLE IF NOT EXISTS scm.inventory_review_queue (
    review_id       TEXT PRIMARY KEY,
    conflict_id     TEXT,
    proposal_id     TEXT,
    order_id        TEXT,
    reason          TEXT NOT NULL,
    missing_fields  JSONB NOT NULL DEFAULT '[]',
    errors          JSONB NOT NULL DEFAULT '[]',
    status          TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'in_review', 'resolved', 'dismissed')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at     TIMESTAMPTZ,
    resolved_by     TEXT,
    resolution_note TEXT
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_scm_alloc_conflicts_status ON scm.allocation_conflicts(status, plant_id);
CREATE INDEX IF NOT EXISTS idx_scm_alloc_proposals_status ON scm.allocation_proposals(status, conflict_id);
CREATE INDEX IF NOT EXISTS idx_scm_alloc_events_unconsumed ON scm.allocation_events(consumed_at) WHERE consumed_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_scm_order_notes_order ON scm.order_notes(order_id);
CREATE INDEX IF NOT EXISTS idx_scm_review_queue_status ON scm.inventory_review_queue(status);
CREATE INDEX IF NOT EXISTS idx_scm_substitutes_mat ON scm.approved_substitutes(material_id);
