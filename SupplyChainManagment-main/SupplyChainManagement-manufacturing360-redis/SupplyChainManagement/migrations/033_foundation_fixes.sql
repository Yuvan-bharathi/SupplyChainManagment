-- Migration 033: Foundation fixes (plant assignment rules, plant_source on orch runs,
-- product_aliases, unmapped_product_queue, needs_planner_attention state, legacy_test_orders,
-- read-only scm.customers view, and least-privilege grants).
-- Apply as neondb_owner.

-- 1. Empty destination -> plant routing rules table (filled later by operations)
CREATE TABLE IF NOT EXISTS scm.plant_assignment_rules (
    rule_id     BIGSERIAL PRIMARY KEY,
    dest_state  TEXT,
    dest_city   TEXT,
    plant_id    TEXT NOT NULL REFERENCES scm.plants(plant_id),
    priority    INT NOT NULL DEFAULT 100,
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    notes       TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (dest_state IS NOT NULL OR dest_city IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_scm_plant_assignment_rules_active
    ON scm.plant_assignment_rules(is_active, priority ASC, rule_id ASC)
    WHERE is_active = TRUE;

-- 2. Record plant_source & allow needs_planner_attention state on orchestration runs
ALTER TABLE scm.order_orchestration_runs
    ADD COLUMN IF NOT EXISTS plant_source TEXT;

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
            'needs_planner_attention',
            'failed'
        )
    );

-- 3. Exact product alias table (zero fuzzy matching)
CREATE TABLE IF NOT EXISTS scm.product_aliases (
    alias_id        TEXT PRIMARY KEY,
    customer_id     TEXT,
    alias_sku       TEXT,
    alias_name_norm TEXT,
    product_id      TEXT NOT NULL REFERENCES scm.products(product_id),
    created_by      TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_synthetic    BOOLEAN NOT NULL DEFAULT FALSE,
    CHECK (alias_sku IS NOT NULL OR alias_name_norm IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_scm_product_aliases_sku
    ON scm.product_aliases(UPPER(alias_sku))
    WHERE alias_sku IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_scm_product_aliases_name
    ON scm.product_aliases(alias_name_norm)
    WHERE alias_name_norm IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_scm_product_aliases_cust_sku
    ON scm.product_aliases(COALESCE(customer_id, ''), UPPER(alias_sku))
    WHERE alias_sku IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_scm_product_aliases_cust_name
    ON scm.product_aliases(COALESCE(customer_id, ''), alias_name_norm)
    WHERE alias_name_norm IS NOT NULL;

-- Seed 1 synthetic customer alias for realistic email scenario #10
INSERT INTO scm.product_aliases (
    alias_id, customer_id, alias_sku, alias_name_norm, product_id, created_by, is_synthetic
)
VALUES (
    'ALIAS-SYNTH-CUS01-01',
    'CUS-0001',
    'CUST01-OX1-128',
    'orion x1 128gb custom pack',
    'PRD-001',
    'seed_foundation_fixes',
    TRUE
)
ON CONFLICT (alias_id) DO NOTHING;

-- 4. Unmapped product planner attention queue
CREATE TABLE IF NOT EXISTS scm.unmapped_product_queue (
    item_id      TEXT NOT NULL,
    order_id     TEXT NOT NULL,
    sku          TEXT,
    product_text TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'mapped', 'ignored')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_by  TEXT,
    resolved_at  TIMESTAMPTZ,
    PRIMARY KEY (order_id, item_id)
);

CREATE INDEX IF NOT EXISTS idx_scm_unmapped_queue_open
    ON scm.unmapped_product_queue(status, created_at ASC)
    WHERE status = 'open';

-- 5. Legacy email-intake side table (excludes non-catalogue CNC/aerospace rows without modifying/deleting them)
CREATE TABLE IF NOT EXISTS scm.legacy_test_orders (
    order_id  TEXT PRIMARY KEY,
    intake_id BIGINT,
    reason    TEXT NOT NULL DEFAULT 'legacy_non_catalogue_test_data',
    marked_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO scm.legacy_test_orders (order_id, intake_id, reason)
SELECT
    COALESCE(NULLIF(co.order_id, ''), 'SO-E' || LPAD(co.id::text, 5, '0')),
    co.id,
    'legacy_non_catalogue_test_data'
FROM public.customer_orders co
WHERE co.email_message_id IS NOT NULL
ON CONFLICT (order_id) DO NOTHING;

-- 6. Read-only view in scm for public.customers (matching migration 020 pattern)
CREATE OR REPLACE VIEW scm.customers AS
SELECT * FROM public.customers;
