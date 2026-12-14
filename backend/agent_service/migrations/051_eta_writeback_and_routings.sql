-- Migration 051: supplier ETA writeback to the PO system of record + product routings.
--
-- 1. scm.fn_record_supplier_eta(): the ONLY write path from the agent service into
--    public.supplier_delay_events (the PO system of record's ETA-change log). SECURITY DEFINER,
--    validated, idempotent per (po_id, source_message_id). The original promise in
--    public.purchase_order_lines.promised_date is deliberately NOT overwritten: supplier on-time
--    statistics measure slip against it. The existing AFTER INSERT trigger
--    (trg_supplier_delay_after_insert, migration 030) enqueues supplier_delay re-checks for every
--    material on the PO.
-- 2. scm.product_routings: ordered work-center steps per product (loaded from the routing master
--    file by scripts/load_routings.py). Used by the finite-capacity planner; products without
--    routings keep the previous all-work-centers assumption.
--
-- Idempotent; requires migration 050 (scm.supplier_updates).

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. ETA writeback
-- ---------------------------------------------------------------------------
ALTER TABLE scm.supplier_updates
    ADD COLUMN IF NOT EXISTS erp_writeback_ref    TEXT,
    ADD COLUMN IF NOT EXISTS erp_written_back_at  TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS erp_writeback_note   TEXT;

CREATE OR REPLACE FUNCTION scm.fn_record_supplier_eta(
    p_po_id             TEXT,
    p_supplier_id       TEXT,
    p_new_date          DATE,
    p_source_message_id TEXT
) RETURNS TABLE (event_id TEXT, old_date TEXT, outcome TEXT)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = scm, public
AS $$
DECLARE
    v_po       RECORD;
    v_old      TEXT;
    v_existing TEXT;
    v_id       TEXT;
BEGIN
    IF p_po_id IS NULL OR p_new_date IS NULL OR COALESCE(p_source_message_id, '') = '' THEN
        RAISE EXCEPTION 'po_id, new_date and source_message_id are required' USING ERRCODE = '22023';
    END IF;

    SELECT po.po_id, po.supplier_id, po.status, po.tenant_id, po.plant_id
      INTO v_po
      FROM public.purchase_orders po
     WHERE UPPER(po.po_id) = UPPER(p_po_id)
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Purchase order % not found', p_po_id USING ERRCODE = 'P0002';
    END IF;
    IF p_supplier_id IS NOT NULL AND v_po.supplier_id IS DISTINCT FROM p_supplier_id THEN
        RAISE EXCEPTION 'Purchase order % belongs to supplier %, not %', v_po.po_id, v_po.supplier_id, p_supplier_id
            USING ERRCODE = '42501';
    END IF;
    IF v_po.status NOT IN ('open', 'issued', 'in_transit', 'partially_received') THEN
        RAISE EXCEPTION 'Purchase order % is %, ETA cannot change', v_po.po_id, v_po.status USING ERRCODE = '55000';
    END IF;

    -- Idempotent per source message
    SELECT sde.event_id INTO v_existing
      FROM public.supplier_delay_events sde
     WHERE sde.po_id = v_po.po_id AND sde.source_message_id = p_source_message_id
     LIMIT 1;
    IF v_existing IS NOT NULL THEN
        RETURN QUERY SELECT v_existing, NULL::TEXT, 'already_recorded'::TEXT;
        RETURN;
    END IF;

    -- Current effective ETA: latest recorded change, else the earliest promised line date
    SELECT sde.new_date INTO v_old
      FROM public.supplier_delay_events sde
     WHERE sde.po_id = v_po.po_id
     ORDER BY sde.created_at DESC, sde.event_id DESC
     LIMIT 1;
    IF v_old IS NULL THEN
        SELECT MIN(pol.promised_date) INTO v_old FROM public.purchase_order_lines pol WHERE pol.po_id = v_po.po_id;
    END IF;
    IF v_old IS NOT NULL AND LEFT(v_old, 10) = p_new_date::TEXT THEN
        RETURN QUERY SELECT NULL::TEXT, v_old, 'unchanged'::TEXT;
        RETURN;
    END IF;

    v_id := 'SDE-A' || UPPER(SUBSTR(md5(random()::TEXT || clock_timestamp()::TEXT), 1, 10));
    INSERT INTO public.supplier_delay_events
        (event_id, po_id, old_date, new_date, source_message_id, tenant_id, plant_id, created_at, updated_at)
    VALUES
        (v_id, v_po.po_id, COALESCE(LEFT(v_old, 10), p_new_date::TEXT), p_new_date::TEXT, p_source_message_id,
         COALESCE(v_po.tenant_id, 'T001'), v_po.plant_id,
         to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'),
         to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'));
    RETURN QUERY SELECT v_id, v_old, 'recorded'::TEXT;
END;
$$;

REVOKE ALL ON FUNCTION scm.fn_record_supplier_eta(TEXT, TEXT, DATE, TEXT) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'inventory_agent_service') THEN
        GRANT EXECUTE ON FUNCTION scm.fn_record_supplier_eta(TEXT, TEXT, DATE, TEXT) TO inventory_agent_service;
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- 2. Product routings
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS scm.product_routings (
    product_id      TEXT NOT NULL,
    plant_id        TEXT NOT NULL,
    seq             INT  NOT NULL CHECK (seq > 0),
    work_center_id  TEXT NOT NULL,
    load_factor     NUMERIC(12, 4) NOT NULL DEFAULT 1 CHECK (load_factor > 0),  -- capacity units used per product unit
    lag_days        INT  NOT NULL DEFAULT 0 CHECK (lag_days BETWEEN 0 AND 60),  -- working days before next step may start
    operation_name  TEXT,
    source          TEXT NOT NULL DEFAULT 'routing_master_file',
    loaded_by       TEXT NOT NULL DEFAULT 'system',
    loaded_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (product_id, plant_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_product_routings_wc ON scm.product_routings (plant_id, work_center_id);

COMMENT ON TABLE scm.product_routings IS
    'Ordered work-center steps per product and plant. Loaded by scripts/load_routings.py; consumed by the finite-capacity planner.';

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'inventory_agent_service') THEN
        GRANT SELECT ON scm.product_routings TO inventory_agent_service;
    END IF;
END $$;

COMMIT;
