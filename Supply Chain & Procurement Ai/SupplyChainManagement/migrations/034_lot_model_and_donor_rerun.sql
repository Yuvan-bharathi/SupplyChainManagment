-- Migration 034: Per-lot inventory model, sequential lot agent calls,
-- donor_reallocated outbox event, and seeded synthetic plant routing rules.
-- Apply as neondb_owner.

-- 1. Lot-level inventory allocation results (per order line split across S1..S5)
CREATE TABLE IF NOT EXISTS scm.inventory_lots (
    lot_id                TEXT PRIMARY KEY,
    run_id                TEXT REFERENCES scm.order_orchestration_runs(run_id) ON DELETE CASCADE,
    order_id              TEXT NOT NULL,
    order_item_id         TEXT NOT NULL,
    product_id            TEXT NOT NULL,
    qty                   NUMERIC(12, 3) NOT NULL,
    source                TEXT NOT NULL CHECK (
                              source IN (
                                  'S1_free_fg',
                                  'S2_fg_reallocation',
                                  'S3_free_rm',
                                  'S4_rm_reallocation',
                                  'S5_purchase'
                              )
                          ),
    status                TEXT NOT NULL CHECK (
                              status IN (
                                  'allocated',
                                  'pending_planner_approval',
                                  'shortfall'
                              )
                          ),
    fg_origin_warehouse_id TEXT,
    bom_id                TEXT,
    reserved_refs         JSONB NOT NULL DEFAULT '[]'::jsonb,
    donor_orders          JSONB NOT NULL DEFAULT '[]'::jsonb,
    proposal_id           TEXT,
    shortfalls            JSONB NOT NULL DEFAULT '[]'::jsonb,
    next_agents           JSONB NOT NULL DEFAULT '[]'::jsonb,
    flags                 JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_scm_inventory_lots_order
    ON scm.inventory_lots(order_id, lot_id);

CREATE INDEX IF NOT EXISTS idx_scm_inventory_lots_run
    ON scm.inventory_lots(run_id)
    WHERE run_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_scm_inventory_lots_proposal
    ON scm.inventory_lots(proposal_id)
    WHERE proposal_id IS NOT NULL;

-- 2. Track per-lot downstream calls in scm.agent_calls
ALTER TABLE scm.agent_calls
    ADD COLUMN IF NOT EXISTS lot_id TEXT;

CREATE INDEX IF NOT EXISTS idx_scm_agent_calls_lot
    ON scm.agent_calls(run_id, lot_id)
    WHERE lot_id IS NOT NULL;

-- 3. Extend scm.order_events CHECK constraint for donor_reallocated re-runs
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
            'donor_reallocated'
        )
    );

-- 4. Seed clearly labelled synthetic destination -> plant routing rules
--    so P01 (Chennai) and P02 (Noida) both participate in intake routing.
WITH seed_rules(dest_state, dest_city, plant_id, priority, notes) AS (
    VALUES
        -- South & East India -> Chennai Plant P01
        ('TN', NULL, 'P01', 50, '[SYNTHETIC ASSUMPTION] South/East corridor routed to Chennai Plant P01'),
        ('Tamil Nadu', NULL, 'P01', 50, '[SYNTHETIC ASSUMPTION] South/East corridor routed to Chennai Plant P01'),
        ('KA', NULL, 'P01', 50, '[SYNTHETIC ASSUMPTION] South/East corridor routed to Chennai Plant P01'),
        ('Karnataka', NULL, 'P01', 50, '[SYNTHETIC ASSUMPTION] South/East corridor routed to Chennai Plant P01'),
        ('TS', NULL, 'P01', 50, '[SYNTHETIC ASSUMPTION] South/East corridor routed to Chennai Plant P01'),
        ('Telangana', NULL, 'P01', 50, '[SYNTHETIC ASSUMPTION] South/East corridor routed to Chennai Plant P01'),
        ('KL', NULL, 'P01', 50, '[SYNTHETIC ASSUMPTION] South/East corridor routed to Chennai Plant P01'),
        ('Kerala', NULL, 'P01', 50, '[SYNTHETIC ASSUMPTION] South/East corridor routed to Chennai Plant P01'),
        ('AP', NULL, 'P01', 50, '[SYNTHETIC ASSUMPTION] South/East corridor routed to Chennai Plant P01'),
        ('OD', NULL, 'P01', 50, '[SYNTHETIC ASSUMPTION] South/East corridor routed to Chennai Plant P01'),
        ('WB', NULL, 'P01', 50, '[SYNTHETIC ASSUMPTION] South/East corridor routed to Chennai Plant P01'),
        ('BR', NULL, 'P01', 50, '[SYNTHETIC ASSUMPTION] South/East corridor routed to Chennai Plant P01'),
        ('AS', NULL, 'P01', 50, '[SYNTHETIC ASSUMPTION] South/East corridor routed to Chennai Plant P01'),
        (NULL, 'Chennai', 'P01', 10, '[SYNTHETIC ASSUMPTION] City rule routed to Chennai Plant P01'),
        (NULL, 'Bengaluru', 'P01', 10, '[SYNTHETIC ASSUMPTION] City rule routed to Chennai Plant P01'),
        (NULL, 'Hyderabad', 'P01', 10, '[SYNTHETIC ASSUMPTION] City rule routed to Chennai Plant P01'),
        (NULL, 'Kochi', 'P01', 10, '[SYNTHETIC ASSUMPTION] City rule routed to Chennai Plant P01'),
        (NULL, 'Kolkata', 'P01', 10, '[SYNTHETIC ASSUMPTION] City rule routed to Chennai Plant P01'),
        -- North & West India -> Noida Plant P02
        ('UP', NULL, 'P02', 50, '[SYNTHETIC ASSUMPTION] North/West corridor routed to Noida Plant P02'),
        ('Uttar Pradesh', NULL, 'P02', 50, '[SYNTHETIC ASSUMPTION] North/West corridor routed to Noida Plant P02'),
        ('DL', NULL, 'P02', 50, '[SYNTHETIC ASSUMPTION] North/West corridor routed to Noida Plant P02'),
        ('Delhi', NULL, 'P02', 50, '[SYNTHETIC ASSUMPTION] North/West corridor routed to Noida Plant P02'),
        ('HR', NULL, 'P02', 50, '[SYNTHETIC ASSUMPTION] North/West corridor routed to Noida Plant P02'),
        ('Haryana', NULL, 'P02', 50, '[SYNTHETIC ASSUMPTION] North/West corridor routed to Noida Plant P02'),
        ('PB', NULL, 'P02', 50, '[SYNTHETIC ASSUMPTION] North/West corridor routed to Noida Plant P02'),
        ('RJ', NULL, 'P02', 50, '[SYNTHETIC ASSUMPTION] North/West corridor routed to Noida Plant P02'),
        ('MH', NULL, 'P02', 50, '[SYNTHETIC ASSUMPTION] North/West corridor routed to Noida Plant P02'),
        ('Maharashtra', NULL, 'P02', 50, '[SYNTHETIC ASSUMPTION] North/West corridor routed to Noida Plant P02'),
        ('GJ', NULL, 'P02', 50, '[SYNTHETIC ASSUMPTION] North/West corridor routed to Noida Plant P02'),
        ('Gujarat', NULL, 'P02', 50, '[SYNTHETIC ASSUMPTION] North/West corridor routed to Noida Plant P02'),
        (NULL, 'Noida', 'P02', 10, '[SYNTHETIC ASSUMPTION] City rule routed to Noida Plant P02'),
        (NULL, 'Gurugram', 'P02', 10, '[SYNTHETIC ASSUMPTION] City rule routed to Noida Plant P02'),
        (NULL, 'Mumbai', 'P02', 10, '[SYNTHETIC ASSUMPTION] City rule routed to Noida Plant P02'),
        (NULL, 'Pune', 'P02', 10, '[SYNTHETIC ASSUMPTION] City rule routed to Noida Plant P02'),
        (NULL, 'Ahmedabad', 'P02', 10, '[SYNTHETIC ASSUMPTION] City rule routed to Noida Plant P02'),
        (NULL, 'Jaipur', 'P02', 10, '[SYNTHETIC ASSUMPTION] City rule routed to Noida Plant P02'),
        (NULL, 'Lucknow', 'P02', 10, '[SYNTHETIC ASSUMPTION] City rule routed to Noida Plant P02')
)
INSERT INTO scm.plant_assignment_rules (dest_state, dest_city, plant_id, priority, is_active, notes)
SELECT s.dest_state, s.dest_city, s.plant_id, s.priority, TRUE, s.notes
FROM seed_rules s
WHERE NOT EXISTS (
    SELECT 1
    FROM scm.plant_assignment_rules r
    WHERE COALESCE(r.dest_state, '') = COALESCE(s.dest_state, '')
      AND COALESCE(r.dest_city, '') = COALESCE(s.dest_city, '')
);
