-- Migration 040: Downstream RFQ, Dummy Planning, Transport, and Order Date Proposal tables + read-only views.
-- Apply as neondb_owner. Least-privilege grants applied via scripts/apply_migration_040.py.

-- 1. Read-only views in scm for dataset tables currently residing in public.*
CREATE OR REPLACE VIEW scm.supplier_scorecards AS SELECT * FROM public.supplier_scorecards;
CREATE OR REPLACE VIEW scm.supplier_risk_assessments AS SELECT * FROM public.supplier_risk_assessments;
CREATE OR REPLACE VIEW scm.supplier_quotes AS SELECT * FROM public.supplier_quotes;
CREATE OR REPLACE VIEW scm.rfqs AS SELECT * FROM public.rfqs;
CREATE OR REPLACE VIEW scm.rfq_suppliers AS SELECT * FROM public.rfq_suppliers;
CREATE OR REPLACE VIEW scm.award_decisions AS SELECT * FROM public.award_decisions;
CREATE OR REPLACE VIEW scm.goods_receipt_notes AS SELECT * FROM public.goods_receipt_notes;
CREATE OR REPLACE VIEW scm.grn_lines AS SELECT * FROM public.grn_lines;
CREATE OR REPLACE VIEW scm.shipments AS SELECT * FROM public.shipments;
CREATE OR REPLACE VIEW scm.carriers AS SELECT * FROM public.carriers;
CREATE OR REPLACE VIEW scm.tracking_events AS SELECT * FROM public.tracking_events;
CREATE OR REPLACE VIEW scm.proof_of_delivery AS SELECT * FROM public.proof_of_delivery;
CREATE OR REPLACE VIEW scm.capacity_calendar AS SELECT * FROM public.capacity_calendar;
CREATE OR REPLACE VIEW scm.work_centers AS SELECT * FROM public.work_centers;
CREATE OR REPLACE VIEW scm.currencies AS SELECT * FROM public.currencies;

-- 2. Extend order_orchestration_runs and order_events cleanly
ALTER TABLE scm.order_orchestration_runs
    ADD COLUMN IF NOT EXISTS failed_stage TEXT,
    ADD COLUMN IF NOT EXISTS date_proposal_id TEXT;

ALTER TABLE scm.order_orchestration_runs
    DROP CONSTRAINT IF EXISTS order_orchestration_runs_state_check;

ALTER TABLE scm.order_orchestration_runs
    ADD CONSTRAINT order_orchestration_runs_state_check CHECK (
        state IN (
            'received',
            'inventory_check',
            'awaiting_planner_approval',
            'inventory_resolved',
            'pending_other_agents',
            'ready_for_review',
            'provisional',
            'confirmed',
            'rejected',
            'needs_planner_attention',
            'failed'
        )
    );

ALTER TABLE scm.order_events
    DROP CONSTRAINT IF EXISTS order_events_event_type_check;

ALTER TABLE scm.order_events
    ADD CONSTRAINT order_events_event_type_check CHECK (
        event_type IN (
            'order_created',
            'order_approved',
            'order_amended',
            'supplier_delay',
            'stock_status_changed',
            'proposal_expired',
            'allocation_approved',
            'allocation_rejected',
            'donor_reallocated',
            'date_proposal_rejected'
        )
    );

-- 3. Parameter & assumption store (all buffers, cutoffs, weights)
CREATE TABLE IF NOT EXISTS scm.date_parameters (
    param_key      TEXT PRIMARY KEY,
    value_text     TEXT,
    value_num      NUMERIC(12, 4),
    description    TEXT NOT NULL,
    is_assumption  BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

WITH seed_params(param_key, value_text, value_num, description, is_assumption) AS (
    VALUES
        ('INBOUND_QC_DAYS', '1', 1.0, '[ASSUMPTION] Working days for inbound QC inspection after supplier arrival', TRUE),
        ('POST_PROD_DAYS', '1', 1.0, '[ASSUMPTION] Working days for final QA & dispatch staging after production finish', TRUE),
        ('FG_HANDLING_DAYS', '1', 1.0, '[ASSUMPTION] Working days for finished goods picking/packing before dispatch', TRUE),
        ('DATE_PERCENTILE', 'P80', 80.0, '[ASSUMPTION] Default conservative percentile for duration estimates', TRUE),
        ('MIN_SAMPLES', '5', 5.0, '[ASSUMPTION] Minimum observations before hierarchical shrinkage fallback', TRUE),
        ('HISTORY_MONTHS', '18', 18.0, '[ASSUMPTION] Maximum trailing months of history used in statistics', TRUE),
        ('PLANNING_HORIZON_DAYS', '120', 120.0, '[ASSUMPTION] Maximum scheduling horizon for dummy capacity planner', TRUE),
        ('RFQ_WEIGHT_COST', '0.35', 0.35, '[ASSUMPTION] Baseline RFQ ranking weight for landed cost', TRUE),
        ('RFQ_WEIGHT_LEAD_TIME', '0.30', 0.30, '[ASSUMPTION] Baseline RFQ ranking weight for P80 delivery speed', TRUE),
        ('RFQ_WEIGHT_RELIABILITY', '0.25', 0.25, '[ASSUMPTION] Baseline RFQ ranking weight for on-time/fill reliability', TRUE),
        ('RFQ_WEIGHT_RISK', '0.10', 0.10, '[ASSUMPTION] Baseline RFQ ranking weight for low risk tier', TRUE),
        ('CALENDAR_ID', 'CAL-STD', NULL, '[ASSUMPTION] Mon-Sat plant calendar (proposed_default_pending_owner_confirmation)', TRUE)
)
INSERT INTO scm.date_parameters (param_key, value_text, value_num, description, is_assumption, updated_at)
SELECT s.param_key, s.value_text, s.value_num, s.description, s.is_assumption, now()
FROM seed_params s
ON CONFLICT (param_key) DO NOTHING;

-- 4. Learned historical lead-time & transport duration stats
CREATE TABLE IF NOT EXISTS scm.supplier_lead_time_stats (
    stat_key             TEXT PRIMARY KEY,
    plant_id             TEXT NOT NULL,
    supplier_id          TEXT NOT NULL,
    material_id          TEXT NOT NULL,
    sample_n             INT NOT NULL DEFAULT 0,
    lead_p50             NUMERIC(10, 2),
    lead_p80             NUMERIC(10, 2),
    mean_slip_days       NUMERIC(10, 2),
    on_time_rate         NUMERIC(6, 4),
    fill_rate            NUMERIC(6, 4),
    reject_rate          NUMERIC(6, 4),
    proc_cycle_p50       NUMERIC(10, 2),
    proc_cycle_p80       NUMERIC(10, 2),
    master_avg_lead_time NUMERIC(10, 2),
    confidence           TEXT NOT NULL CHECK (confidence IN ('high', 'medium', 'low')),
    basis_level          TEXT NOT NULL,
    as_of_date           DATE NOT NULL,
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_scm_sup_lt_stats_lookup
    ON scm.supplier_lead_time_stats(material_id, supplier_id, plant_id);

CREATE TABLE IF NOT EXISTS scm.transport_stats (
    stat_key       TEXT PRIMARY KEY,
    origin_plant   TEXT NOT NULL,
    dest_city      TEXT NOT NULL,
    mode           TEXT NOT NULL,
    sample_n       INT NOT NULL DEFAULT 0,
    transit_p50    NUMERIC(10, 2),
    transit_p80    NUMERIC(10, 2),
    on_time_rate   NUMERIC(6, 4),
    confidence     TEXT NOT NULL CHECK (confidence IN ('high', 'medium', 'low')),
    basis_level    TEXT NOT NULL,
    as_of_date     DATE NOT NULL,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_scm_transport_stats_lookup
    ON scm.transport_stats(origin_plant, dest_city, mode);

-- 5. Downstream specialist agent persistence tables
CREATE TABLE IF NOT EXISTS scm.rfq_recommendations (
    recommendation_id    TEXT PRIMARY KEY,
    request_id           TEXT UNIQUE NOT NULL,
    order_id             TEXT NOT NULL,
    lot_id               TEXT NOT NULL,
    plant_id             TEXT NOT NULL,
    status               TEXT NOT NULL CHECK (status IN ('proposed', 'needs_information', 'no_supplier', 'failed')),
    critical_material_id TEXT,
    latest_arrival_date  DATE,
    material_ready_date  DATE,
    materials            JSONB NOT NULL DEFAULT '[]'::jsonb,
    rationale            TEXT,
    mode                 TEXT NOT NULL,
    verifier_report      JSONB,
    llm_calls            INT NOT NULL DEFAULT 0,
    repair_count         INT NOT NULL DEFAULT 0,
    flags                JSONB NOT NULL DEFAULT '[]'::jsonb,
    assumptions          JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_scm_rfq_rec_order_lot
    ON scm.rfq_recommendations(order_id, lot_id);

CREATE TABLE IF NOT EXISTS scm.planning_results (
    plan_result_id TEXT PRIMARY KEY,
    request_id     TEXT UNIQUE NOT NULL,
    order_id       TEXT NOT NULL,
    plant_id       TEXT NOT NULL,
    provider       TEXT NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('achievable', 'not_achievable', 'mixed', 'failed')),
    results        JSONB NOT NULL DEFAULT '[]'::jsonb,
    flags          JSONB NOT NULL DEFAULT '[]'::jsonb,
    assumptions    JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_scm_planning_results_order
    ON scm.planning_results(order_id);

CREATE TABLE IF NOT EXISTS scm.planning_tentative_load (
    load_id        BIGSERIAL PRIMARY KEY,
    plan_id        TEXT NOT NULL,
    request_id     TEXT NOT NULL,
    order_id       TEXT NOT NULL,
    lot_id         TEXT NOT NULL,
    plant_id       TEXT NOT NULL,
    work_center_id TEXT NOT NULL,
    load_date      DATE NOT NULL,
    units          NUMERIC(12, 3) NOT NULL CHECK (units >= 0),
    status         TEXT NOT NULL DEFAULT 'held' CHECK (status IN ('held', 'released')),
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    released_at    TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_scm_plan_tentative_load_held
    ON scm.planning_tentative_load(plant_id, work_center_id, load_date)
    WHERE status = 'held';

CREATE INDEX IF NOT EXISTS idx_scm_plan_tentative_load_order
    ON scm.planning_tentative_load(order_id, status);

CREATE TABLE IF NOT EXISTS scm.transport_plans (
    transport_plan_id  TEXT PRIMARY KEY,
    request_id         TEXT UNIQUE NOT NULL,
    order_id           TEXT NOT NULL,
    lot_id             TEXT NOT NULL,
    origin             TEXT NOT NULL,
    destination        TEXT NOT NULL,
    request_mode       TEXT NOT NULL CHECK (request_mode IN ('estimate', 'plan')),
    mode               TEXT NOT NULL,
    carrier_id         TEXT,
    ready_to_ship_date DATE,
    dispatch_date      DATE,
    transit_days_p50   NUMERIC(10, 2) NOT NULL,
    transit_days_p80   NUMERIC(10, 2) NOT NULL,
    delivery_date      DATE,
    confidence         TEXT NOT NULL CHECK (confidence IN ('high', 'medium', 'low')),
    basis              JSONB NOT NULL DEFAULT '{}'::jsonb,
    flags              JSONB NOT NULL DEFAULT '[]'::jsonb,
    assumptions        JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_scm_transport_plans_order_lot
    ON scm.transport_plans(order_id, lot_id);

-- 6. Validated per-order delivery-date proposal
CREATE TABLE IF NOT EXISTS scm.order_date_proposals (
    proposal_id            TEXT PRIMARY KEY,
    order_id               TEXT NOT NULL,
    run_id                 TEXT REFERENCES scm.order_orchestration_runs(run_id) ON DELETE CASCADE,
    status                 TEXT NOT NULL CHECK (
                               status IN (
                                   'ready_for_review',
                                   'needs_planner_attention',
                                   'provisional',
                                   'confirmed',
                                   'rejected',
                                   'superseded'
                               )
                           ),
    lots                   JSONB NOT NULL DEFAULT '[]'::jsonb,
    items                  JSONB NOT NULL DEFAULT '[]'::jsonb,
    first_delivery_date    DATE,
    complete_delivery_date DATE,
    requested_dates        JSONB NOT NULL DEFAULT '{}'::jsonb,
    meets_request          BOOLEAN,
    days_late              INT NOT NULL DEFAULT 0,
    confidence             TEXT NOT NULL CHECK (confidence IN ('high', 'medium', 'low')),
    critical_stage         TEXT,
    flags                  JSONB NOT NULL DEFAULT '[]'::jsonb,
    validation_report      JSONB NOT NULL DEFAULT '{}'::jsonb,
    assumptions            JSONB NOT NULL DEFAULT '[]'::jsonb,
    explanation            TEXT,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by             TEXT,
    decided_at             TIMESTAMPTZ,
    decision_note          TEXT
);

CREATE INDEX IF NOT EXISTS idx_scm_order_date_proposals_order
    ON scm.order_date_proposals(order_id, created_at DESC);
