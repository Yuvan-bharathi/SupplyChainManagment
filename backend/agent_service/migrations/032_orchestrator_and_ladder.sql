-- Migration 032: Order Orchestrator runs, agent call audit log, outbox allocation decision events & order_events NOTIFY.
-- Apply as neondb_owner.

-- 1. Extend scm.order_events with payload JSONB and allocation_approved / allocation_rejected event types
ALTER TABLE scm.order_events
    ADD COLUMN IF NOT EXISTS payload JSONB NOT NULL DEFAULT '{}'::jsonb;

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
            'allocation_rejected'
        )
    );

-- 2. Emit NOTIFY on BOTH 'order_events' and 'inventory_events' for backward & orchestrator compatibility
CREATE OR REPLACE FUNCTION scm.fn_enqueue_order_event(
    p_event_type  TEXT,
    p_order_id    TEXT,
    p_source      TEXT,
    p_material_id TEXT,
    p_plant_id    TEXT,
    p_dedupe_key  TEXT
) RETURNS BIGINT
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = scm, public
AS $$
DECLARE
    v_event_id BIGINT;
BEGIN
    INSERT INTO scm.order_events (
        event_type, order_id, source, material_id, plant_id, dedupe_key, payload
    )
    VALUES (
        p_event_type, p_order_id, COALESCE(NULLIF(p_source, ''), 'intake'),
        p_material_id, p_plant_id, p_dedupe_key, '{}'::jsonb
    )
    ON CONFLICT (dedupe_key) DO NOTHING
    RETURNING event_id INTO v_event_id;

    IF v_event_id IS NOT NULL THEN
        PERFORM pg_notify('order_events', v_event_id::text);
        PERFORM pg_notify('inventory_events', v_event_id::text);
    END IF;
    RETURN v_event_id;
END;
$$;

CREATE OR REPLACE FUNCTION scm.fn_enqueue_order_event_payload(
    p_event_type  TEXT,
    p_order_id    TEXT,
    p_source      TEXT,
    p_material_id TEXT,
    p_plant_id    TEXT,
    p_dedupe_key  TEXT,
    p_payload     JSONB
) RETURNS BIGINT
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = scm, public
AS $$
DECLARE
    v_event_id BIGINT;
BEGIN
    INSERT INTO scm.order_events (
        event_type, order_id, source, material_id, plant_id, dedupe_key, payload
    )
    VALUES (
        p_event_type, p_order_id, COALESCE(NULLIF(p_source, ''), 'intake'),
        p_material_id, p_plant_id, p_dedupe_key, COALESCE(p_payload, '{}'::jsonb)
    )
    ON CONFLICT (dedupe_key) DO NOTHING
    RETURNING event_id INTO v_event_id;

    IF v_event_id IS NOT NULL THEN
        PERFORM pg_notify('order_events', v_event_id::text);
        PERFORM pg_notify('inventory_events', v_event_id::text);
    END IF;
    RETURN v_event_id;
END;
$$;

-- 3. Trigger on scm.allocation_proposals when planner approves or rejects -> emit allocation_approved / allocation_rejected
CREATE OR REPLACE FUNCTION scm.fn_trg_proposal_decision_update() RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = scm, public
AS $$
DECLARE
    v_plant TEXT;
    v_mat TEXT;
    v_order_ids TEXT[];
    v_ev_type TEXT;
    v_oid TEXT;
    v_payload JSONB;
BEGIN
    IF OLD.status = 'pending_approval' AND NEW.status IN ('approved', 'rejected') THEN
        v_ev_type := CASE WHEN NEW.status = 'approved' THEN 'allocation_approved' ELSE 'allocation_rejected' END;

        SELECT plant_id, material_ids[1], order_ids
        INTO v_plant, v_mat, v_order_ids
        FROM scm.allocation_conflicts
        WHERE conflict_id = NEW.conflict_id;

        -- Prefer the target order attached to an awaiting orchestration run; otherwise first order in conflict
        SELECT r.order_id
        INTO v_oid
        FROM scm.order_orchestration_runs r
        WHERE r.state = 'awaiting_planner_approval'
          AND (
              (r.pending_proposal_ids ? NEW.proposal_id)
              OR (v_order_ids IS NOT NULL AND r.order_id = ANY(v_order_ids))
          )
        ORDER BY r.updated_at DESC
        LIMIT 1;

        IF v_oid IS NULL AND v_order_ids IS NOT NULL AND array_length(v_order_ids, 1) >= 1 THEN
            v_oid := v_order_ids[array_length(v_order_ids, 1)];
        END IF;

        v_payload := jsonb_build_object(
            'proposal_id', NEW.proposal_id,
            'conflict_id', NEW.conflict_id,
            'decision_option', NEW.decision_option,
            'decided_by', NEW.decided_by,
            'order_ids', COALESCE(to_jsonb(v_order_ids), '[]'::jsonb)
        );

        PERFORM scm.fn_enqueue_order_event_payload(
            v_ev_type,
            v_oid,
            'orchestrator',
            v_mat,
            COALESCE(NULLIF(v_plant, ''), 'P01'),
            v_ev_type || ':' || NEW.proposal_id,
            v_payload
        );
    END IF;
    RETURN NEW;
END;
$$;

-- 4. Order Orchestrator workflow runs table
CREATE TABLE IF NOT EXISTS scm.order_orchestration_runs (
    run_id               TEXT PRIMARY KEY,
    order_id             TEXT NOT NULL,
    event_id             BIGINT REFERENCES scm.order_events(event_id),
    plant_id             TEXT,
    state                TEXT NOT NULL CHECK (state IN (
                             'received',
                             'inventory_check',
                             'awaiting_planner_approval',
                             'inventory_resolved',
                             'pending_other_agents',
                             'failed'
                         )),
    inventory_result     JSONB,
    pending_agents       JSONB NOT NULL DEFAULT '[]'::jsonb,
    pending_proposal_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    skipped_steps        JSONB NOT NULL DEFAULT '[]'::jsonb,
    summary              TEXT,
    last_error           TEXT,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_scm_orch_runs_order
    ON scm.order_orchestration_runs(order_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_scm_orch_runs_state
    ON scm.order_orchestration_runs(state, updated_at DESC);

-- 5. Agent calls audit log inside each orchestration run
CREATE TABLE IF NOT EXISTS scm.agent_calls (
    call_id     BIGSERIAL PRIMARY KEY,
    run_id      TEXT NOT NULL REFERENCES scm.order_orchestration_runs(run_id) ON DELETE CASCADE,
    agent       TEXT NOT NULL,
    request     JSONB NOT NULL DEFAULT '{}'::jsonb,
    response    JSONB,
    status      TEXT NOT NULL,
    duration_ms INT,
    error       TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_scm_agent_calls_run
    ON scm.agent_calls(run_id, created_at ASC);

DROP TRIGGER IF EXISTS trg_allocation_proposals_after_decision ON scm.allocation_proposals;
CREATE TRIGGER trg_allocation_proposals_after_decision
    AFTER UPDATE ON scm.allocation_proposals
    FOR EACH ROW
    EXECUTE FUNCTION scm.fn_trg_proposal_decision_update();
