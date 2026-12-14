-- Migration 041: Connection-resilience idempotency constraints & MOQ overbuy threshold parameter.
-- Apply as neondb_owner via scripts/apply_migration_041.py.

INSERT INTO scm.date_parameters (param_key, value_text, value_num, description, is_assumption, updated_at)
VALUES (
    'OVERBUY_WARN_RATIO',
    '2.0',
    2.0,
    '[ASSUMPTION] Flag OVERBUY_MOQ when recommended MOQ order_qty / short_qty > OVERBUY_WARN_RATIO',
    TRUE,
    now()
)
ON CONFLICT (param_key) DO NOTHING;

-- Prevent duplicate agent_calls rows when retrying a unit of work for the same run/agent/lot/request_id
CREATE UNIQUE INDEX IF NOT EXISTS uq_scm_agent_calls_idemp
    ON scm.agent_calls (
        run_id,
        agent,
        COALESCE(lot_id, ''),
        COALESCE(request->>'request_id', request->'request'->>'request_id', '')
    )
    WHERE COALESCE(request->>'request_id', request->'request'->>'request_id', '') <> '';

-- Prevent duplicate held tentative capacity loads if planning retries
CREATE UNIQUE INDEX IF NOT EXISTS uq_scm_plan_tentative_load_idemp
    ON scm.planning_tentative_load (request_id, lot_id, work_center_id, load_date)
    WHERE status = 'held';

-- Prevent duplicate non-superseded date proposals per orchestration run
CREATE UNIQUE INDEX IF NOT EXISTS uq_scm_order_date_proposals_active_run
    ON scm.order_date_proposals (run_id)
    WHERE run_id IS NOT NULL AND status <> 'superseded';

-- Least-privilege UPDATE grant required for idempotent ON CONFLICT DO UPDATE on scm.agent_calls
GRANT UPDATE ON scm.agent_calls TO inventory_agent_service;

-- Least-privilege INSERT grant on scm.order_events + sequence usage for reject_order_date_proposal
GRANT INSERT ON scm.order_events TO inventory_agent_service;
GRANT USAGE, SELECT ON SEQUENCE scm.order_events_event_id_seq TO inventory_agent_service;
