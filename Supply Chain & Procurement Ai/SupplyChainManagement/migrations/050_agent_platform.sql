-- Migration 050: Production agent platform.
--   * API idempotency store
--   * Domain event feed (UI / webhook source) + webhook subscriptions & deliveries
--   * LLM usage & policy-version columns on scm.agent_calls
--   * Human feedback capture (agent proposal vs. human decision)
--   * Customer/supplier communication drafts (human-approved outbound mail)
--   * Quotes (enquiry -> quote agent)
--   * Order change requests (amendments / cancellations)
--   * Risk alerts, supplier updates, simulations, copilot audit
--   * Customer account controls (credit hold / blocked)
--   * Order audit timeline view
-- Apply as the schema owner via scripts/apply_migration_050.py. Idempotent: safe to re-run.

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. API idempotency
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS scm.api_idempotency (
    scope_key     TEXT PRIMARY KEY,                 -- principal|route|Idempotency-Key
    fingerprint   TEXT NOT NULL,                    -- sha256 of the request body
    state         TEXT NOT NULL CHECK (state IN ('in_progress', 'done')),
    status_code   INT,
    body          JSONB,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at  TIMESTAMPTZ,
    expires_at    TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_api_idempotency_expires ON scm.api_idempotency (expires_at);

-- ---------------------------------------------------------------------------
-- 2. Domain event feed (versioned, append-only) + webhooks
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS scm.domain_events (
    event_id       BIGSERIAL PRIMARY KEY,
    event_type     TEXT NOT NULL,                   -- e.g. order.received, proposal.created, date.proposed
    schema_version INT NOT NULL DEFAULT 1,
    entity_type    TEXT NOT NULL,                   -- order | proposal | date_proposal | quote | draft | alert ...
    entity_id      TEXT NOT NULL,
    order_id       TEXT,
    plant_id       TEXT,
    payload        JSONB NOT NULL DEFAULT '{}'::jsonb,
    actor          TEXT NOT NULL DEFAULT 'system',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_domain_events_order ON scm.domain_events (order_id, event_id);
CREATE INDEX IF NOT EXISTS idx_domain_events_type ON scm.domain_events (event_type, event_id);
CREATE INDEX IF NOT EXISTS idx_domain_events_created ON scm.domain_events (created_at);

CREATE OR REPLACE FUNCTION scm.fn_emit_domain_event(
    p_event_type TEXT, p_entity_type TEXT, p_entity_id TEXT, p_order_id TEXT,
    p_plant_id TEXT, p_payload JSONB, p_actor TEXT DEFAULT 'system'
) RETURNS BIGINT
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = scm, public
AS $$
DECLARE
    v_id BIGINT;
BEGIN
    INSERT INTO scm.domain_events (event_type, entity_type, entity_id, order_id, plant_id, payload, actor)
    VALUES (p_event_type, p_entity_type, p_entity_id, p_order_id, p_plant_id, COALESCE(p_payload, '{}'::jsonb), COALESCE(p_actor, 'system'))
    RETURNING event_id INTO v_id;
    PERFORM pg_notify('domain_events', json_build_object('event_id', v_id, 'event_type', p_event_type, 'order_id', p_order_id)::text);
    RETURN v_id;
END;
$$;

-- Orchestration run state transitions -> order.* events (no change to legacy Python paths).
CREATE OR REPLACE FUNCTION scm.fn_trg_orch_run_domain_event() RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = scm, public
AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.state IS DISTINCT FROM OLD.state THEN
        PERFORM scm.fn_emit_domain_event(
            'order.' || NEW.state,
            'order',
            NEW.order_id,
            NEW.order_id,
            NEW.plant_id,
            jsonb_build_object(
                'run_id', NEW.run_id,
                'state', NEW.state,
                'previous_state', CASE WHEN TG_OP = 'UPDATE' THEN OLD.state END,
                'failed_stage', NEW.failed_stage,
                'summary', NEW.summary
            )
        );
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS trg_orch_run_domain_event ON scm.order_orchestration_runs;
CREATE TRIGGER trg_orch_run_domain_event
AFTER INSERT OR UPDATE OF state ON scm.order_orchestration_runs
FOR EACH ROW EXECUTE FUNCTION scm.fn_trg_orch_run_domain_event();

-- Allocation proposals -> proposal.* events.
CREATE OR REPLACE FUNCTION scm.fn_trg_alloc_proposal_domain_event() RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = scm, public
AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM scm.fn_emit_domain_event('proposal.created', 'proposal', NEW.proposal_id, NULL, NULL,
            jsonb_build_object('conflict_id', NEW.conflict_id, 'status', NEW.status, 'recommended_option', NEW.recommended_option, 'expires_at', NEW.expires_at));
    ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
        PERFORM scm.fn_emit_domain_event('proposal.' || NEW.status, 'proposal', NEW.proposal_id, NULL, NULL,
            jsonb_build_object('conflict_id', NEW.conflict_id, 'status', NEW.status, 'decided_by', NEW.decided_by, 'decision_option', NEW.decision_option),
            COALESCE(NEW.decided_by, 'system'));
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS trg_alloc_proposal_domain_event ON scm.allocation_proposals;
CREATE TRIGGER trg_alloc_proposal_domain_event
AFTER INSERT OR UPDATE OF status ON scm.allocation_proposals
FOR EACH ROW EXECUTE FUNCTION scm.fn_trg_alloc_proposal_domain_event();

-- Delivery date proposals -> date.* events.
CREATE OR REPLACE FUNCTION scm.fn_trg_date_proposal_domain_event() RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = scm, public
AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM scm.fn_emit_domain_event('date.proposed', 'date_proposal', NEW.proposal_id, NEW.order_id, NULL,
            jsonb_build_object('status', NEW.status, 'complete_delivery_date', NEW.complete_delivery_date,
                               'first_delivery_date', NEW.first_delivery_date, 'meets_request', NEW.meets_request,
                               'days_late', NEW.days_late, 'confidence', NEW.confidence, 'critical_stage', NEW.critical_stage));
    ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
        PERFORM scm.fn_emit_domain_event('date.' || NEW.status, 'date_proposal', NEW.proposal_id, NEW.order_id, NULL,
            jsonb_build_object('status', NEW.status, 'decided_by', NEW.decided_by, 'complete_delivery_date', NEW.complete_delivery_date),
            COALESCE(NEW.decided_by, 'system'));
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS trg_date_proposal_domain_event ON scm.order_date_proposals;
CREATE TRIGGER trg_date_proposal_domain_event
AFTER INSERT OR UPDATE OF status ON scm.order_date_proposals
FOR EACH ROW EXECUTE FUNCTION scm.fn_trg_date_proposal_domain_event();

CREATE TABLE IF NOT EXISTS scm.webhook_subscriptions (
    subscription_id  TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    target_url       TEXT NOT NULL CHECK (target_url ~ '^https://'),
    event_types      JSONB NOT NULL DEFAULT '["*"]'::jsonb,   -- exact types or prefix wildcards e.g. "order.*"
    is_active        BOOLEAN NOT NULL DEFAULT TRUE,
    last_event_id    BIGINT NOT NULL DEFAULT 0,               -- delivery cursor over scm.domain_events
    created_by       TEXT NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.webhook_deliveries (
    delivery_id      BIGSERIAL PRIMARY KEY,
    subscription_id  TEXT NOT NULL REFERENCES scm.webhook_subscriptions(subscription_id) ON DELETE CASCADE,
    event_id         BIGINT NOT NULL REFERENCES scm.domain_events(event_id) ON DELETE CASCADE,
    status           TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'delivered', 'failed', 'dead')),
    attempts         INT NOT NULL DEFAULT 0,
    next_attempt_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_status_code INT,
    last_error       TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    delivered_at     TIMESTAMPTZ,
    UNIQUE (subscription_id, event_id)
);
CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_due ON scm.webhook_deliveries (status, next_attempt_at);

-- ---------------------------------------------------------------------------
-- 3. LLM usage, cost & version stamping on every agent call
-- ---------------------------------------------------------------------------
ALTER TABLE scm.agent_calls
    ADD COLUMN IF NOT EXISTS llm_calls      INT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS input_tokens   INT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS output_tokens  INT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS cost_usd       NUMERIC(12, 6) NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS model_ids      JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS policy_version TEXT;
CREATE INDEX IF NOT EXISTS idx_agent_calls_created ON scm.agent_calls (created_at);

-- Planner date overrides are stored alongside (never instead of) the agent's proposed dates.
ALTER TABLE scm.order_date_proposals
    ADD COLUMN IF NOT EXISTS override_delivery_date DATE,
    ADD COLUMN IF NOT EXISTS override_reason TEXT;

-- Intake enrichment writes the matched customer master id (fuzzy match; NULL when unmatched).
ALTER TABLE public.customer_orders ADD COLUMN IF NOT EXISTS customer_id TEXT;

-- ---------------------------------------------------------------------------
-- 4. Human feedback (learning loop)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS scm.agent_feedback (
    feedback_id     BIGSERIAL PRIMARY KEY,
    agent           TEXT NOT NULL,          -- intake | inventory | allocation | rfq | date | quote | comms ...
    feedback_type   TEXT NOT NULL CHECK (feedback_type IN (
                        'field_correction', 'reclassification', 'proposal_decision',
                        'date_override', 'alias_mapping', 'draft_edit', 'quote_edit', 'rating')),
    entity_type     TEXT NOT NULL,
    entity_id       TEXT NOT NULL,
    order_id        TEXT,
    field_name      TEXT,
    agent_value     JSONB,
    human_value     JSONB,
    agreed          BOOLEAN,                -- TRUE when the human accepted the agent output unchanged
    reason          TEXT,
    agent_confidence NUMERIC(4, 3),
    policy_version  TEXT,
    context         JSONB NOT NULL DEFAULT '{}'::jsonb,  -- inputs needed to reuse as a few-shot example
    actor           TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_agent_feedback_agent ON scm.agent_feedback (agent, feedback_type, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_feedback_entity ON scm.agent_feedback (entity_type, entity_id);

-- ---------------------------------------------------------------------------
-- 5. Communication drafts (customer & supplier mail; never sent without approval)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS scm.communication_drafts (
    draft_id        TEXT PRIMARY KEY,
    kind            TEXT NOT NULL CHECK (kind IN (
                        'order_acknowledgement', 'delivery_promise', 'delay_alert',
                        'quote', 'change_confirmation', 'needs_information', 'supplier_rfq', 'supplier_followup')),
    audience        TEXT NOT NULL CHECK (audience IN ('customer', 'supplier')),
    order_id        TEXT,
    related_id      TEXT,                   -- quote_id / proposal_id / alert_id / rfq id
    to_address      TEXT NOT NULL,
    cc_addresses    JSONB NOT NULL DEFAULT '[]'::jsonb,
    subject         TEXT NOT NULL,
    body_text       TEXT NOT NULL,
    facts           JSONB NOT NULL DEFAULT '{}'::jsonb, -- grounded facts the draft was generated from
    generator       TEXT NOT NULL DEFAULT 'template' CHECK (generator IN ('template', 'llm')),
    status          TEXT NOT NULL DEFAULT 'pending_review'
                    CHECK (status IN ('pending_review', 'approved', 'sent', 'rejected', 'failed', 'superseded')),
    in_reply_to     TEXT,                   -- original email Message-ID for threading
    dedupe_key      TEXT UNIQUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    reviewed_by     TEXT,
    reviewed_at     TIMESTAMPTZ,
    sent_at         TIMESTAMPTZ,
    send_error      TEXT,
    provider_message_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_comm_drafts_status ON scm.communication_drafts (status, created_at);
CREATE INDEX IF NOT EXISTS idx_comm_drafts_order ON scm.communication_drafts (order_id);

-- ---------------------------------------------------------------------------
-- 6. Quotes
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS scm.quotes (
    quote_id            TEXT PRIMARY KEY,
    enquiry_id          BIGINT,
    customer_id         TEXT,
    contact_email       TEXT,
    plant_id            TEXT,
    currency            TEXT NOT NULL DEFAULT 'INR',
    lines               JSONB NOT NULL,            -- [{product_id, qty, unit_price, availability, lead_time_days, ...}]
    total_amount        NUMERIC(16, 2),
    earliest_delivery   DATE,
    confidence          TEXT,
    assumptions         JSONB NOT NULL DEFAULT '[]'::jsonb,
    flags               JSONB NOT NULL DEFAULT '[]'::jsonb,
    valid_until         DATE NOT NULL,
    status              TEXT NOT NULL DEFAULT 'draft'
                        CHECK (status IN ('draft', 'approved', 'sent', 'accepted', 'expired', 'rejected', 'superseded')),
    converted_order_id  TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by          TEXT,
    decided_at          TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_quotes_enquiry ON scm.quotes (enquiry_id);
CREATE INDEX IF NOT EXISTS idx_quotes_status ON scm.quotes (status);

-- ---------------------------------------------------------------------------
-- 7. Order change requests (amendment / cancellation)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS scm.order_change_requests (
    change_id        TEXT PRIMARY KEY,
    order_id         TEXT,                     -- NULL until matched
    source           TEXT NOT NULL DEFAULT 'email' CHECK (source IN ('email', 'api', 'ui')),
    email_message_id TEXT UNIQUE,
    change_type      TEXT NOT NULL CHECK (change_type IN ('quantity_change', 'date_change', 'line_add', 'line_remove', 'cancel', 'address_change', 'other')),
    po_number        TEXT,
    requested_changes JSONB NOT NULL,          -- [{item_id?, product, field, old, new}]
    impact           JSONB,                    -- reservations to release / re-check, risk notes
    match_confidence NUMERIC(4, 3),
    status           TEXT NOT NULL DEFAULT 'pending_review'
                     CHECK (status IN ('pending_review', 'approved', 'applied', 'rejected', 'unmatched', 'failed')),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by       TEXT,
    decided_at       TIMESTAMPTZ,
    applied_at       TIMESTAMPTZ,
    decision_note    TEXT,
    error            TEXT
);
CREATE INDEX IF NOT EXISTS idx_order_changes_status ON scm.order_change_requests (status, created_at);
CREATE INDEX IF NOT EXISTS idx_order_changes_order ON scm.order_change_requests (order_id);

-- Allow 'cancelled' on order status checks (keeps every status already in use), and new email classes.
DO $$
DECLARE
    r RECORD;
    v_allowed TEXT;
BEGIN
    FOR r IN
        SELECT c.conname, n.nspname, t.relname
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE c.contype = 'c'
          AND ((n.nspname = 'public' AND t.relname = 'customer_orders') OR (n.nspname = 'scm' AND t.relname = 'customer_orders'))
          AND pg_get_constraintdef(c.oid) ILIKE '%status%'
          AND pg_get_constraintdef(c.oid) NOT ILIKE '%cancelled%'
    LOOP
        EXECUTE format(
            'SELECT string_agg(DISTINCT quote_literal(s), '','') FROM (
                 SELECT status AS s FROM %I.%I WHERE status IS NOT NULL
                 UNION SELECT unnest(ARRAY[''extracted'',''needs_review'',''approved'',''rejected'',''confirmed'',''promised'',''cancelled''])
             ) x', r.nspname, r.relname)
        INTO v_allowed;
        EXECUTE format('ALTER TABLE %I.%I DROP CONSTRAINT %I', r.nspname, r.relname, r.conname);
        EXECUTE format('ALTER TABLE %I.%I ADD CONSTRAINT %I CHECK (status IS NULL OR status IN (%s))',
                       r.nspname, r.relname, r.conname, v_allowed);
    END LOOP;
END
$$;

ALTER TABLE public.processed_emails DROP CONSTRAINT IF EXISTS processed_emails_classification_check;
ALTER TABLE public.processed_emails ADD CONSTRAINT processed_emails_classification_check
  CHECK (classification IN ('order', 'enquiry', 'not_order', 'needs_review', 'error', 'order_change', 'supplier_update'));

-- ---------------------------------------------------------------------------
-- 8. Risk alerts, supplier updates, simulations, copilot audit
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS scm.risk_alerts (
    alert_id         TEXT PRIMARY KEY,
    alert_type       TEXT NOT NULL CHECK (alert_type IN (
                        'order_at_risk', 'material_shortage', 'supplier_degrading', 'promise_breach', 'stuck_run')),
    severity         TEXT NOT NULL CHECK (severity IN ('low', 'medium', 'high', 'critical')),
    order_id         TEXT,
    material_id      TEXT,
    supplier_id      TEXT,
    plant_id         TEXT,
    title            TEXT NOT NULL,
    causes           JSONB NOT NULL DEFAULT '[]'::jsonb,
    suggested_actions JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence         JSONB NOT NULL DEFAULT '{}'::jsonb,
    dedupe_key       TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'acknowledged', 'resolved', 'dismissed')),
    first_seen_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    acknowledged_at  TIMESTAMPTZ,
    acknowledged_by  TEXT,
    note             TEXT,
    resolved_at      TIMESTAMPTZ,
    resolved_by      TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_risk_alerts_open_dedupe ON scm.risk_alerts (dedupe_key) WHERE status IN ('open', 'acknowledged');
CREATE INDEX IF NOT EXISTS idx_risk_alerts_status ON scm.risk_alerts (status, severity);

CREATE TABLE IF NOT EXISTS scm.supplier_updates (
    update_id         TEXT PRIMARY KEY,
    email_message_id  TEXT UNIQUE,
    supplier_id       TEXT,
    po_number         TEXT,
    material_id       TEXT,
    update_type       TEXT NOT NULL CHECK (update_type IN ('quote', 'eta_update', 'delay', 'confirmation', 'other')),
    quoted_unit_price NUMERIC(14, 4),
    currency          TEXT,
    quantity          NUMERIC(14, 3),
    new_eta           DATE,
    previous_eta      DATE,
    extracted         JSONB NOT NULL,
    confidence        NUMERIC(4, 3),
    status            TEXT NOT NULL DEFAULT 'pending_review' CHECK (status IN ('pending_review', 'applied', 'rejected')),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_by        TEXT,
    decided_at        TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS scm.simulation_runs (
    simulation_id  TEXT PRIMARY KEY,
    scenario       JSONB NOT NULL,
    result         JSONB NOT NULL,
    requested_by   TEXT NOT NULL,
    duration_ms    INT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.copilot_queries (
    query_id      TEXT PRIMARY KEY,
    asked_by      TEXT NOT NULL,
    question      TEXT NOT NULL,
    answer        TEXT,
    citations     JSONB NOT NULL DEFAULT '[]'::jsonb,
    tool_trace    JSONB NOT NULL DEFAULT '[]'::jsonb,
    mode          TEXT NOT NULL,          -- llm | deterministic
    rating        SMALLINT CHECK (rating BETWEEN -1 AND 1),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Durable cursors for event-driven background agents (comms drafter, risk monitor ...).
CREATE TABLE IF NOT EXISTS scm.worker_cursors (
    worker         TEXT PRIMARY KEY,
    last_event_id  BIGINT NOT NULL DEFAULT 0,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- 9. Customer account controls (credit hold / blocked accounts)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS scm.customer_account_controls (
    customer_id   TEXT PRIMARY KEY,
    credit_hold   BOOLEAN NOT NULL DEFAULT FALSE,
    blocked       BOOLEAN NOT NULL DEFAULT FALSE,
    credit_limit  NUMERIC(16, 2),
    reason        TEXT,
    updated_by    TEXT NOT NULL DEFAULT 'system',
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- 10. Order audit timeline (who/what decided, when, on which evidence)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW scm.v_order_audit_timeline AS
SELECT de.order_id, de.created_at AS at, 'event' AS source, de.event_type AS action,
       de.actor, de.entity_type, de.entity_id, de.payload AS details, NULL::TEXT AS policy_version
FROM scm.domain_events de
WHERE de.order_id IS NOT NULL
UNION ALL
SELECT r.order_id, ac.created_at, 'agent_call', ac.agent || ':' || ac.status,
       'agent:' || ac.agent, 'agent_call', ac.call_id::TEXT,
       jsonb_build_object('lot_id', ac.lot_id, 'duration_ms', ac.duration_ms, 'error', ac.error,
                          'llm_calls', ac.llm_calls, 'input_tokens', ac.input_tokens,
                          'output_tokens', ac.output_tokens, 'cost_usd', ac.cost_usd, 'models', ac.model_ids),
       ac.policy_version
FROM scm.agent_calls ac
JOIN scm.order_orchestration_runs r ON r.run_id = ac.run_id
UNION ALL
SELECT f.order_id, f.created_at, 'human_feedback', f.feedback_type, f.actor, f.entity_type, f.entity_id,
       jsonb_build_object('field', f.field_name, 'agent_value', f.agent_value, 'human_value', f.human_value, 'reason', f.reason),
       f.policy_version
FROM scm.agent_feedback f
WHERE f.order_id IS NOT NULL;

-- ---------------------------------------------------------------------------
-- 11. Unified order read model (dataset scm.customer_orders + email intake public.customer_orders)
--     One stable shape for the API; hides legacy text-typed columns and the SO-E id convention.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW scm.v_orders_unified AS
SELECT co.order_id,
       'dataset'::TEXT                          AS source,
       co.customer_id,
       NULL::TEXT                               AS client_name,
       co.customer_po_no                        AS po_number,
       co.requested_date::TEXT                  AS requested_date,
       co.total_amount,
       co.currency_code                         AS currency,
       co.status,
       COALESCE(NULLIF(TRIM(co.priority), ''), 'normal') AS priority,
       co.plant_id,
       co.created_at::TEXT                      AS created_at,
       NULL::TEXT                               AS email_message_id,
       NULL::NUMERIC                            AS extraction_confidence
FROM scm.customer_orders co
UNION ALL
SELECT COALESCE(NULLIF(po.order_id, ''), 'SO-E' || LPAD(po.id::TEXT, 5, '0')),
       'intake',
       NULLIF(TRIM(po.customer_id::TEXT), ''),
       po.client_name,
       COALESCE(NULLIF(po.customer_po_no, ''), po.po_number),
       po.requested_date::TEXT,
       po.total_amount,
       COALESCE(NULLIF(po.currency_code::TEXT, ''), po.currency::TEXT),
       po.status,
       COALESCE(NULLIF(TRIM(po.priority::TEXT), ''), 'normal'),
       po.plant_id,
       po.created_at::TEXT,
       po.email_message_id,
       po.confidence
FROM public.customer_orders po
WHERE po.email_message_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM scm.customer_orders s
      WHERE s.order_id = COALESCE(NULLIF(po.order_id, ''), 'SO-E' || LPAD(po.id::TEXT, 5, '0'))
  );

CREATE OR REPLACE VIEW scm.v_order_overview AS
SELECT o.*,
       r.run_id,
       r.state            AS workflow_state,
       r.failed_stage,
       r.summary          AS workflow_summary,
       r.updated_at       AS workflow_updated_at,
       dp.proposal_id     AS date_proposal_id,
       dp.status          AS date_proposal_status,
       dp.first_delivery_date,
       dp.complete_delivery_date,
       dp.meets_request,
       dp.days_late,
       dp.confidence      AS date_confidence,
       dp.critical_stage,
       (SELECT COUNT(*) FROM scm.risk_alerts ra WHERE ra.order_id = o.order_id AND ra.status IN ('open', 'acknowledged')) AS open_risk_alerts
FROM scm.v_orders_unified o
LEFT JOIN LATERAL (
    SELECT run_id, state, failed_stage, summary, updated_at
    FROM scm.order_orchestration_runs rr
    WHERE rr.order_id = o.order_id
    ORDER BY rr.updated_at DESC
    LIMIT 1
) r ON TRUE
LEFT JOIN LATERAL (
    SELECT proposal_id, status, first_delivery_date, complete_delivery_date, meets_request, days_late, confidence, critical_stage
    FROM scm.order_date_proposals d
    WHERE d.order_id = o.order_id AND d.status <> 'superseded'
    ORDER BY d.created_at DESC
    LIMIT 1
) dp ON TRUE;

-- ---------------------------------------------------------------------------
-- 12. Least-privilege grants for the agent service role
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'inventory_agent_service') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON scm.api_idempotency TO inventory_agent_service;
        GRANT SELECT, INSERT ON scm.domain_events TO inventory_agent_service;
        GRANT SELECT, INSERT, UPDATE ON scm.webhook_subscriptions, scm.webhook_deliveries TO inventory_agent_service;
        GRANT SELECT, INSERT ON scm.agent_feedback TO inventory_agent_service;
        GRANT SELECT, INSERT, UPDATE ON scm.communication_drafts, scm.quotes, scm.order_change_requests,
              scm.risk_alerts, scm.supplier_updates, scm.customer_account_controls TO inventory_agent_service;
        GRANT SELECT, INSERT ON scm.simulation_runs TO inventory_agent_service;
        GRANT SELECT, INSERT, UPDATE ON scm.worker_cursors TO inventory_agent_service;
        GRANT SELECT, INSERT, UPDATE ON scm.copilot_queries TO inventory_agent_service;
        GRANT SELECT ON scm.v_order_audit_timeline, scm.v_orders_unified, scm.v_order_overview TO inventory_agent_service;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA scm TO inventory_agent_service;
        GRANT EXECUTE ON FUNCTION scm.fn_emit_domain_event(TEXT, TEXT, TEXT, TEXT, TEXT, JSONB, TEXT) TO inventory_agent_service;
        -- Intake queues read by the v1 API (needs_review inbox, enquiries -> quotes).
        GRANT SELECT ON public.processed_emails, public.enquiries TO inventory_agent_service;
        GRANT UPDATE (status) ON public.enquiries TO inventory_agent_service;
        GRANT UPDATE (classification) ON public.processed_emails TO inventory_agent_service;
        -- Human field corrections / approval on intake orders (column-scoped; triggers enqueue re-runs).
        GRANT SELECT, UPDATE (client_name, customer_po_no, po_number, requested_date, total_amount, ship_to_address,
                              payment_terms, currency_code, status) ON public.customer_orders TO inventory_agent_service;
        GRANT SELECT, UPDATE (quantity, product, sku, unit_price, expected_delivery_date) ON public.customer_order_items TO inventory_agent_service;
        GRANT UPDATE (status, requested_date, updated_at) ON scm.customer_orders TO inventory_agent_service;
        GRANT UPDATE (quantity, updated_at) ON scm.customer_order_items TO inventory_agent_service;
        GRANT INSERT ON public.processed_emails TO inventory_agent_service;
    END IF;
END
$$;

COMMIT;
