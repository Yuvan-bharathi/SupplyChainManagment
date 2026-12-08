-- ============================================================================
-- DRAFT ONLY — DO NOT EXECUTE WITHOUT GATE 2 APPROVAL & PRE-EXECUTION SNAPSHOT.
-- Gate 2.3 Hardened Synthetic/Test Cleanup Script (59 Orders + 30 Events).
-- Excludes all 8 Gmail/UAT orders and events 394, 395, 396.
-- Default final statement is ROLLBACK.
-- ============================================================================

BEGIN;

CREATE SCHEMA IF NOT EXISTS archive;

CREATE TABLE IF NOT EXISTS archive.customer_orders_null_tenant (
    LIKE public.customer_orders INCLUDING DEFAULTS,
    archived_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    archive_reason TEXT NOT NULL,
    PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS archive.customer_order_items_null_tenant (
    LIKE public.customer_order_items INCLUDING DEFAULTS,
    archived_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    archive_reason TEXT NOT NULL,
    PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS archive.scm_order_events_null_tenant (
    LIKE scm.order_events INCLUDING DEFAULTS,
    archived_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    archive_reason TEXT NOT NULL,
    PRIMARY KEY (event_id)
);

-- Concurrency protection: block concurrent child/reservation/event inserts during cleanup
LOCK TABLE
    public.customer_orders,
    public.customer_order_items,
    scm.order_events,
    scm.fg_reservations,
    scm.stock_reservations,
    scm.order_date_proposals,
    scm.order_change_requests
IN SHARE ROW EXCLUSIVE MODE;

DO $$
DECLARE
    v_syn_orders TEXT[] := ARRAY[
        'SO-E02379', 'SO-E02378', 'SO-E02377', 'SO-E02376',
        'SO-EVTEST-B10AAA-AMD', 'SO-EVTEST-B10AAA-NR', 'SO-EVTEST-B10AAA-DUP',
        'SO-EVTEST-B10AAA-D1', 'SO-EVTEST-B10AAA-D2', 'SO-EVTEST-B10AAA-D3',
        'SO-EVTEST-B10AAA-B1', 'SO-EVTEST-B10AAA-B2', 'SO-EVTEST-B10AAA-B3',
        'SO-EVTEST-B10AAA-B4', 'SO-EVTEST-B10AAA-B5', 'SO-EVTEST-B10AAA-01',
        'SO-E02353', 'SO-E02352', 'SO-E02351', 'SO-E02341', 'SO-E02340',
        'SO-E02338', 'SO-E02337', 'SO-E02336', 'SO-E02334', 'SO-E02319',
        'SO-E02318', 'SO-E02316', 'SO-E02314', 'SO-E02312', 'SO-E02311',
        'SO-E02302', 'SO-E02301', 'SO-E02299', 'SO-E02282', 'SO-E02281',
        'SO-E02279', 'SO-E02006', 'SO-E02005', 'SO-E02004', 'SO-E02003',
        'SO-E02001', 'SO-E02000', 'SO-E00095', 'SO-E00094', 'SO-E00093',
        'SO-E00092', 'SO-E00091', 'SO-E00090', 'SO-E00089', 'SO-E00088',
        'SO-E00087', 'SO-E00085', 'SO-E00084', 'SO-E00083', 'SO-E00082',
        'SO-E00081', 'SO-INTAKE-SCEN-09', 'SO-SCEN-12'
    ];
    v_excluded_gmail TEXT[] := ARRAY[
        'SO-E02375', 'SO-E02333', 'SO-E02278', 'SO-E02277',
        'SO-E02276', 'SO-E00098', 'SO-E00097', 'SO-E00080'
    ];
    v_syn_events BIGINT[] := ARRAY[
        558, 557, 556, 555, 553, 552, 550, 549, 548, 547,
        546, 545, 544, 543, 542, 541, 522, 521, 507, 497,
        496, 495, 459, 452, 447, 438, 429, 428, 407, 397
    ];
    v_cnt INT;
    v_missing_cols INT;
    v_diff INT;
BEGIN
    -- 1. Validate existing archive schemas & primary keys (guards against pre-existing mismatched archive tables)
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'archive.customer_orders_null_tenant'::regclass AND contype = 'p')
       OR NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'archive.customer_order_items_null_tenant'::regclass AND contype = 'p')
       OR NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'archive.scm_order_events_null_tenant'::regclass AND contype = 'p') THEN
        RAISE EXCEPTION 'Archive table primary key missing';
    END IF;

    SELECT COUNT(*) INTO v_missing_cols
    FROM information_schema.columns s
    LEFT JOIN information_schema.columns a
      ON a.table_schema = 'archive'
     AND a.table_name = s.table_name || '_null_tenant'
     AND a.column_name = s.column_name
     AND a.data_type = s.data_type
    WHERE (s.table_schema = 'public' AND s.table_name IN ('customer_orders', 'customer_order_items'))
       OR (s.table_schema = 'scm' AND s.table_name = 'order_events')
      AND a.column_name IS NULL;
    IF v_missing_cols > 0 THEN
        RAISE EXCEPTION 'Archive schema mismatch: % source columns missing or type-mismatched', v_missing_cols;
    END IF;

    -- 2. Allowlist & exclusion checks
    IF v_syn_orders && v_excluded_gmail THEN
        RAISE EXCEPTION 'Allowlist overlap with excluded Gmail/UAT orders';
    END IF;

    SELECT COUNT(DISTINCT order_id) INTO v_cnt
    FROM public.customer_orders
    WHERE order_id = ANY(v_syn_orders) AND tenant_id IS NULL;
    IF v_cnt <> 59 THEN
        RAISE EXCEPTION 'Expected 59 distinct NULL-tenant synthetic orders, found %', v_cnt;
    END IF;

    -- 3. Verify all 30 events belong strictly to the 59 synthetic orders and none are active
    IF EXISTS (
        SELECT 1 FROM scm.order_events e
        WHERE e.event_id = ANY(v_syn_events)
          AND (e.order_id IS NULL OR NOT (e.order_id = ANY(v_syn_orders)) OR e.status IN ('pending', 'processing'))
    ) THEN
        RAISE EXCEPTION 'Aborting: event allowlist mismatch or active pending/processing event';
    END IF;
    IF (SELECT COUNT(DISTINCT event_id) FROM scm.order_events WHERE event_id = ANY(v_syn_events)) <> 30 THEN
        RAISE EXCEPTION 'Expected 30 distinct synthetic events';
    END IF;

    -- 4. Verify zero dependent reservations, workflows, feedback, or proposals
    IF EXISTS (SELECT 1 FROM scm.fg_reservations WHERE order_id = ANY(v_syn_orders))
       OR EXISTS (SELECT 1 FROM scm.stock_reservations WHERE order_id = ANY(v_syn_orders))
       OR EXISTS (SELECT 1 FROM scm.agent_feedback WHERE order_id = ANY(v_syn_orders))
       OR EXISTS (SELECT 1 FROM scm.order_date_proposals WHERE order_id = ANY(v_syn_orders))
       OR EXISTS (SELECT 1 FROM scm.order_change_requests WHERE order_id = ANY(v_syn_orders))
       OR EXISTS (SELECT 1 FROM public.workflows WHERE order_id = ANY(v_syn_orders)) THEN
        RAISE EXCEPTION 'Aborting: dependent rows found for synthetic orders';
    END IF;

    -- 5. Idempotent archival
    INSERT INTO archive.customer_orders_null_tenant
    SELECT co.*, now(), 'gate2_synthetic_test_cleanup'
    FROM public.customer_orders co
    WHERE co.order_id = ANY(v_syn_orders) AND co.tenant_id IS NULL
    ON CONFLICT (id) DO NOTHING;

    INSERT INTO archive.customer_order_items_null_tenant
    SELECT coi.*, now(), 'gate2_synthetic_test_cleanup'
    FROM public.customer_order_items coi
    JOIN public.customer_orders co ON co.id = coi.order_fk_id OR co.order_id = coi.order_id
    WHERE co.order_id = ANY(v_syn_orders) AND co.tenant_id IS NULL
    ON CONFLICT (id) DO NOTHING;

    INSERT INTO archive.scm_order_events_null_tenant
    SELECT e.*, now(), 'gate2_synthetic_test_cleanup'
    FROM scm.order_events e
    WHERE e.event_id = ANY(v_syn_events)
    ON CONFLICT (event_id) DO NOTHING;

    -- 6. Exact column-by-column source-to-archive correspondence (orders, items, events)
    SELECT COUNT(*) INTO v_diff FROM (
        SELECT co.id, co.order_id, co.email_message_id, co.client_name, co.po_number, co.customer_po_no,
               co.total_amount, co.status, co.tenant_id, co.plant_id, co.created_at
        FROM public.customer_orders co
        WHERE co.order_id = ANY(v_syn_orders) AND co.tenant_id IS NULL
        EXCEPT
        SELECT a.id, a.order_id, a.email_message_id, a.client_name, a.po_number, a.customer_po_no,
               a.total_amount, a.status, a.tenant_id, a.plant_id, a.created_at
        FROM archive.customer_orders_null_tenant a
        WHERE a.order_id = ANY(v_syn_orders)
    ) d;
    IF v_diff > 0 THEN
        RAISE EXCEPTION 'Source-to-archive order correspondence mismatch (% rows)', v_diff;
    END IF;

    SELECT COUNT(*) INTO v_diff FROM (
        SELECT coi.id, coi.item_id, coi.order_id, coi.order_fk_id, coi.product_id, coi.sku, coi.product, coi.quantity, coi.tenant_id
        FROM public.customer_order_items coi
        JOIN public.customer_orders co ON co.id = coi.order_fk_id OR co.order_id = coi.order_id
        WHERE co.order_id = ANY(v_syn_orders) AND co.tenant_id IS NULL
        EXCEPT
        SELECT a.id, a.item_id, a.order_id, a.order_fk_id, a.product_id, a.sku, a.product, a.quantity, a.tenant_id
        FROM archive.customer_order_items_null_tenant a
    ) d;
    IF v_diff > 0 THEN
        RAISE EXCEPTION 'Source-to-archive item correspondence mismatch (% rows)', v_diff;
    END IF;

    SELECT COUNT(*) INTO v_diff FROM (
        SELECT e.event_id, e.event_type, e.order_id, e.source, e.dedupe_key, e.status, e.attempts, e.created_at, e.processed_at
        FROM scm.order_events e
        WHERE e.event_id = ANY(v_syn_events)
        EXCEPT
        SELECT a.event_id, a.event_type, a.order_id, a.source, a.dedupe_key, a.status, a.attempts, a.created_at, a.processed_at
        FROM archive.scm_order_events_null_tenant a
        WHERE a.event_id = ANY(v_syn_events)
    ) d;
    IF v_diff > 0 THEN
        RAISE EXCEPTION 'Source-to-archive event correspondence mismatch (% rows)', v_diff;
    END IF;

    -- 7. Ordered cleanup (events -> items -> orders)
    DELETE FROM scm.order_events WHERE event_id = ANY(v_syn_events) AND status NOT IN ('pending', 'processing');
    DELETE FROM public.customer_order_items coi
    USING public.customer_orders co
    WHERE (coi.order_fk_id = co.id OR coi.order_id = co.order_id)
      AND co.order_id = ANY(v_syn_orders) AND co.tenant_id IS NULL;
    DELETE FROM public.customer_orders WHERE order_id = ANY(v_syn_orders) AND tenant_id IS NULL;

    -- 8. Post-cleanup assertions
    IF EXISTS (SELECT 1 FROM public.customer_orders WHERE order_id = ANY(v_syn_orders)) THEN
        RAISE EXCEPTION 'Post-cleanup check failed: synthetic orders remain';
    END IF;
    IF (SELECT COUNT(*) FROM public.customer_orders WHERE order_id = ANY(v_excluded_gmail)) <> 8 THEN
        RAISE EXCEPTION 'Post-cleanup check failed: excluded Gmail/UAT order count altered';
    END IF;
END $$;

ROLLBACK; -- Default ROLLBACK; switch to COMMIT only after Gate 2 approval + Neon snapshot.
