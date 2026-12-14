-- Migration 030: Transactional Event Outbox, Triggers (Customer Orders & Supplier Delays), Heartbeats, and Run Latency Columns
-- NOTE: Apply as neondb_owner. The scm.inventory_stock trigger lives in 031_stock_status_trigger.sql.

-- 1. Outbox table (source of truth; pg_notify is only a wake-up signal)
CREATE TABLE IF NOT EXISTS scm.order_events (
    event_id        BIGSERIAL PRIMARY KEY,
    event_type      TEXT NOT NULL CHECK (event_type IN (
                        'order_created', 'order_approved', 'order_amended',
                        'supplier_delay', 'stock_status_changed', 'proposal_expired'
                    )),
    order_id        TEXT,
    source          TEXT NOT NULL DEFAULT 'intake',
    material_id     TEXT,
    plant_id        TEXT,
    dedupe_key      TEXT UNIQUE NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'processing', 'done', 'failed')),
    attempts        INT NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_error      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    processed_at    TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_scm_order_events_pending
    ON scm.order_events(status, next_attempt_at, event_id)
    WHERE status IN ('pending', 'processing');

CREATE INDEX IF NOT EXISTS idx_scm_order_events_order
    ON scm.order_events(order_id);

-- 2. Service heartbeat table for /healthz
CREATE TABLE IF NOT EXISTS scm.service_heartbeats (
    service_name      TEXT PRIMARY KEY,
    status            TEXT NOT NULL DEFAULT 'running',
    last_heartbeat_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    details           JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 3. Plant resolution & end-to-end latency columns on scm.inventory_check_runs
ALTER TABLE scm.inventory_check_runs
    ADD COLUMN IF NOT EXISTS plant_id TEXT,
    ADD COLUMN IF NOT EXISTS plant_source TEXT,
    ADD COLUMN IF NOT EXISTS order_to_check_ms INT;

-- 4. Helper to enqueue idempotent outbox event + emit NOTIFY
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
        event_type, order_id, source, material_id, plant_id, dedupe_key
    )
    VALUES (
        p_event_type, p_order_id, COALESCE(NULLIF(p_source, ''), 'intake'),
        p_material_id, p_plant_id, p_dedupe_key
    )
    ON CONFLICT (dedupe_key) DO NOTHING
    RETURNING event_id INTO v_event_id;

    IF v_event_id IS NOT NULL THEN
        PERFORM pg_notify('inventory_events', v_event_id::text);
    END IF;
    RETURN v_event_id;
END;
$$;

-- 5. AFTER INSERT on public.customer_orders (eligible email orders with status = 'extracted' only)
CREATE OR REPLACE FUNCTION scm.fn_trg_customer_orders_insert() RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = scm, public
AS $$
DECLARE
    v_oid TEXT;
BEGIN
    IF NEW.email_message_id IS NOT NULL AND NEW.status = 'extracted' THEN
        v_oid := COALESCE(NULLIF(NEW.order_id, ''), 'SO-E' || LPAD(NEW.id::text, 5, '0'));
        PERFORM scm.fn_enqueue_order_event(
            'order_created',
            v_oid,
            'intake',
            NULL,
            NEW.plant_id,
            'order_created:' || v_oid
        );
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_customer_orders_after_insert ON public.customer_orders;
CREATE TRIGGER trg_customer_orders_after_insert
    AFTER INSERT ON public.customer_orders
    FOR EACH ROW
    EXECUTE FUNCTION scm.fn_trg_customer_orders_insert();

-- 6. AFTER UPDATE on public.customer_orders (needs_review -> approved/extracted, or active order date/amount change)
CREATE OR REPLACE FUNCTION scm.fn_trg_customer_orders_update() RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = scm, public
AS $$
DECLARE
    v_oid TEXT;
    v_ver TEXT;
BEGIN
    IF NEW.email_message_id IS NULL THEN
        RETURN NEW;
    END IF;

    v_oid := COALESCE(NULLIF(NEW.order_id, ''), 'SO-E' || LPAD(NEW.id::text, 5, '0'));

    -- Case A: needs_review -> approved or extracted
    IF COALESCE(OLD.status, '') = 'needs_review' AND NEW.status IN ('approved', 'extracted') THEN
        v_ver := COALESCE(NULLIF(NEW.updated_at, ''), txid_current()::text);
        PERFORM scm.fn_enqueue_order_event(
            'order_approved',
            v_oid,
            'intake',
            NULL,
            NEW.plant_id,
            'order_approved:' || v_oid || ':' || v_ver
        );
        RETURN NEW;
    END IF;

    -- Case B: active order metadata change (ignore initial save_order order_id backfill)
    IF COALESCE(OLD.status, '') IN ('extracted', 'approved', 'confirmed', 'promised')
       AND NEW.status IN ('extracted', 'approved', 'confirmed', 'promised')
       AND (
           NEW.requested_date IS DISTINCT FROM OLD.requested_date
           OR NEW.total_amount IS DISTINCT FROM OLD.total_amount
       ) THEN
        v_ver := COALESCE(NULLIF(NEW.updated_at, ''), txid_current()::text)
                 || ':' || md5(COALESCE(NEW.requested_date, '') || '|' || COALESCE(NEW.total_amount::text, ''));
        PERFORM scm.fn_enqueue_order_event(
            'order_amended',
            v_oid,
            'intake',
            NULL,
            NEW.plant_id,
            'order_amended:' || v_oid || ':' || v_ver
        );
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_customer_orders_after_update ON public.customer_orders;
CREATE TRIGGER trg_customer_orders_after_update
    AFTER UPDATE ON public.customer_orders
    FOR EACH ROW
    EXECUTE FUNCTION scm.fn_trg_customer_orders_update();

-- 7. AFTER INSERT/UPDATE on public.customer_order_items (amendments to quantity, product, sku, delivery date)
CREATE OR REPLACE FUNCTION scm.fn_trg_customer_order_items_change() RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = scm, public
AS $$
DECLARE
    v_ord RECORD;
    v_oid TEXT;
    v_ver TEXT;
BEGIN
    SELECT id, order_id, email_message_id, status, plant_id
    INTO v_ord
    FROM public.customer_orders
    WHERE (NEW.order_fk_id IS NOT NULL AND id = NEW.order_fk_id)
       OR (NEW.order_fk_id IS NULL AND order_id = NEW.order_id)
    LIMIT 1;

    IF NOT FOUND OR v_ord.email_message_id IS NULL THEN
        RETURN NEW;
    END IF;
    IF COALESCE(v_ord.status, '') NOT IN ('extracted', 'approved', 'confirmed', 'promised') THEN
        RETURN NEW;
    END IF;

    v_oid := COALESCE(NULLIF(v_ord.order_id, ''), 'SO-E' || LPAD(v_ord.id::text, 5, '0'));

    IF TG_OP = 'UPDATE' THEN
        IF NEW.quantity IS DISTINCT FROM OLD.quantity
           OR NEW.product_id IS DISTINCT FROM OLD.product_id
           OR NEW.sku IS DISTINCT FROM OLD.sku
           OR NEW.product IS DISTINCT FROM OLD.product
           OR NEW.expected_delivery_date IS DISTINCT FROM OLD.expected_delivery_date THEN
            v_ver := COALESCE(NULLIF(NEW.updated_at, ''), txid_current()::text)
                     || ':itm:' || NEW.id::text || ':' || COALESCE(NEW.quantity::text, '')
                     || ':' || COALESCE(NEW.expected_delivery_date::text, '');
            PERFORM scm.fn_enqueue_order_event(
                'order_amended',
                v_oid,
                'intake',
                NULL,
                v_ord.plant_id,
                'order_amended:' || v_oid || ':' || v_ver
            );
        END IF;
    ELSIF TG_OP = 'INSERT' THEN
        -- Only emit order_amended on late item additions after initial order creation check completed
        IF EXISTS (
            SELECT 1 FROM scm.order_events
            WHERE order_id = v_oid
              AND event_type IN ('order_created', 'order_approved')
              AND status = 'done'
        ) THEN
            v_ver := 'ins:' || NEW.id::text || ':' || txid_current()::text;
            PERFORM scm.fn_enqueue_order_event(
                'order_amended',
                v_oid,
                'intake',
                NULL,
                v_ord.plant_id,
                'order_amended:' || v_oid || ':' || v_ver
            );
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_customer_order_items_after_change ON public.customer_order_items;
CREATE TRIGGER trg_customer_order_items_after_change
    AFTER INSERT OR UPDATE ON public.customer_order_items
    FOR EACH ROW
    EXECUTE FUNCTION scm.fn_trg_customer_order_items_change();

-- 8. AFTER INSERT on public.supplier_delay_events -> emit supplier_delay per affected material
CREATE OR REPLACE FUNCTION scm.fn_trg_supplier_delay_insert() RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = scm, public
AS $$
DECLARE
    v_mat TEXT;
    v_found BOOLEAN := FALSE;
BEGIN
    FOR v_mat IN
        SELECT DISTINCT pol.material_id
        FROM public.purchase_order_lines pol
        WHERE pol.po_id = NEW.po_id AND pol.material_id IS NOT NULL
    LOOP
        v_found := TRUE;
        PERFORM scm.fn_enqueue_order_event(
            'supplier_delay',
            NULL,
            'dataset',
            v_mat,
            COALESCE(NULLIF(NEW.plant_id, ''), 'P01'),
            'supplier_delay:' || NEW.event_id || ':' || v_mat
        );
    END LOOP;

    IF NOT v_found THEN
        PERFORM scm.fn_enqueue_order_event(
            'supplier_delay',
            NULL,
            'dataset',
            NULL,
            COALESCE(NULLIF(NEW.plant_id, ''), 'P01'),
            'supplier_delay:' || NEW.event_id || ':ALL'
        );
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_supplier_delay_after_insert ON public.supplier_delay_events;
CREATE TRIGGER trg_supplier_delay_after_insert
    AFTER INSERT ON public.supplier_delay_events
    FOR EACH ROW
    EXECUTE FUNCTION scm.fn_trg_supplier_delay_insert();

-- 9. AFTER UPDATE on scm.allocation_proposals (pending_approval -> expired) -> emit proposal_expired
CREATE OR REPLACE FUNCTION scm.fn_trg_proposal_expired_update() RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = scm, public
AS $$
DECLARE
    v_plant TEXT;
    v_mat TEXT;
BEGIN
    IF OLD.status = 'pending_approval' AND NEW.status = 'expired' THEN
        SELECT plant_id, material_ids[1]
        INTO v_plant, v_mat
        FROM scm.allocation_conflicts
        WHERE conflict_id = NEW.conflict_id;

        PERFORM scm.fn_enqueue_order_event(
            'proposal_expired',
            NEW.conflict_id,
            'dataset',
            v_mat,
            COALESCE(NULLIF(v_plant, ''), 'P01'),
            'proposal_expired:' || NEW.proposal_id
        );
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_allocation_proposals_after_expired ON scm.allocation_proposals;
CREATE TRIGGER trg_allocation_proposals_after_expired
    AFTER UPDATE ON scm.allocation_proposals
    FOR EACH ROW
    EXECUTE FUNCTION scm.fn_trg_proposal_expired_update();
