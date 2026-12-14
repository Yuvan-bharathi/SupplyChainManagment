-- ============================================================================
-- Migration: 010_inventory_agent.sql
-- Description: Idempotent DDL for scm schema, dataset tables, finished goods
--              stock & reservations, plans, and audit runs.
-- ============================================================================

CREATE SCHEMA IF NOT EXISTS scm;

-- 1. Master & Organizational Data
CREATE TABLE IF NOT EXISTS scm.plants (
    plant_id    TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    state       TEXT,
    gstin       TEXT,
    tenant_id   TEXT NOT NULL DEFAULT 'T001',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.warehouses (
    warehouse_id TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    location     TEXT,
    tenant_id    TEXT NOT NULL DEFAULT 'T001',
    plant_id     TEXT REFERENCES scm.plants(plant_id),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.storage_locations (
    location_id  TEXT PRIMARY KEY,
    warehouse_id TEXT NOT NULL REFERENCES scm.warehouses(warehouse_id),
    zone         TEXT NOT NULL,
    bin          TEXT,
    capacity     NUMERIC,
    condition    TEXT,
    tenant_id    TEXT NOT NULL DEFAULT 'T001',
    plant_id     TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.products (
    product_id  TEXT PRIMARY KEY,
    sku         TEXT UNIQUE NOT NULL,
    name        TEXT NOT NULL,
    description TEXT,
    hsn_code    TEXT,
    tenant_id   TEXT NOT NULL DEFAULT 'T001',
    plant_id    TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.materials (
    material_id      TEXT PRIMARY KEY,
    code             TEXT NOT NULL,
    name             TEXT NOT NULL,
    unit_of_measure  TEXT NOT NULL,
    material_class   TEXT,
    tracking_level   TEXT NOT NULL DEFAULT 'none',
    shelf_life_days  NUMERIC,
    standard_cost    NUMERIC,
    currency_code    TEXT DEFAULT 'INR',
    hsn_code         TEXT,
    tenant_id        TEXT NOT NULL DEFAULT 'T001',
    plant_id         TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.uom_conversions (
    conversion_id TEXT PRIMARY KEY,
    material_id   TEXT NOT NULL REFERENCES scm.materials(material_id),
    from_uom      TEXT NOT NULL,
    to_uom        TEXT NOT NULL,
    factor        NUMERIC(14,6) NOT NULL,
    tenant_id     TEXT NOT NULL DEFAULT 'T001',
    plant_id      TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (material_id, from_uom, to_uom)
);

CREATE TABLE IF NOT EXISTS scm.bill_of_materials (
    bom_id      TEXT PRIMARY KEY,
    product_id  TEXT NOT NULL REFERENCES scm.products(product_id),
    version     TEXT NOT NULL,
    is_active   BOOLEAN NOT NULL DEFAULT true,
    valid_from  DATE,
    valid_to    DATE,
    tenant_id   TEXT NOT NULL DEFAULT 'T001',
    plant_id    TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.bom_items (
    bom_item_id  TEXT PRIMARY KEY,
    bom_id       TEXT NOT NULL REFERENCES scm.bill_of_materials(bom_id),
    material_id  TEXT NOT NULL REFERENCES scm.materials(material_id),
    quantity     NUMERIC(14,4) NOT NULL,
    scrap_factor NUMERIC(8,4) NOT NULL DEFAULT 0.0,
    tenant_id    TEXT NOT NULL DEFAULT 'T001',
    plant_id     TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (bom_id, material_id)
);

CREATE TABLE IF NOT EXISTS scm.material_policies (
    policy_id     TEXT PRIMARY KEY,
    material_id   TEXT NOT NULL REFERENCES scm.materials(material_id),
    safety_stock  NUMERIC(14,3) NOT NULL DEFAULT 0,
    max_stock     NUMERIC(14,3),
    reorder_point NUMERIC(14,3),
    tenant_id     TEXT NOT NULL DEFAULT 'T001',
    plant_id      TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (material_id, plant_id)
);

CREATE TABLE IF NOT EXISTS scm.material_lots (
    lot_id          TEXT PRIMARY KEY,
    material_id     TEXT NOT NULL REFERENCES scm.materials(material_id),
    supplier_lot_no TEXT,
    mfg_date        DATE,
    expiry_date     DATE,
    tenant_id       TEXT NOT NULL DEFAULT 'T001',
    plant_id        TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.business_calendars (
    calendar_id    TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    working_days   TEXT NOT NULL DEFAULT 'Mon-Sat',
    work_start     TEXT DEFAULT '09:00',
    work_end       TEXT DEFAULT '18:00',
    timezone       TEXT DEFAULT 'Asia/Kolkata',
    holiday_source TEXT,
    status         TEXT NOT NULL DEFAULT 'proposed_default_pending_owner_confirmation',
    tenant_id      TEXT NOT NULL DEFAULT 'T001',
    plant_id       TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.suppliers (
    supplier_id TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    email       TEXT,
    gstin       TEXT,
    country     TEXT,
    risk_tier   TEXT,
    tenant_id   TEXT NOT NULL DEFAULT 'T001',
    plant_id    TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.supplier_materials (
    sm_id          TEXT PRIMARY KEY,
    supplier_id    TEXT NOT NULL REFERENCES scm.suppliers(supplier_id),
    material_id    TEXT NOT NULL REFERENCES scm.materials(material_id),
    current_price  NUMERIC(14,2),
    currency_code  TEXT DEFAULT 'INR',
    avg_lead_time  NUMERIC,
    moq            NUMERIC,
    approved       BOOLEAN NOT NULL DEFAULT true,
    order_multiple NUMERIC,
    tenant_id      TEXT NOT NULL DEFAULT 'T001',
    plant_id       TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (supplier_id, material_id)
);

-- 2. Inventory Stock & Reservations
CREATE TABLE IF NOT EXISTS scm.inventory_stock (
    stock_id         TEXT PRIMARY KEY,
    location_id      TEXT NOT NULL REFERENCES scm.storage_locations(location_id),
    material_id      TEXT NOT NULL REFERENCES scm.materials(material_id),
    lot_id           TEXT,
    on_hand          NUMERIC(14,3) NOT NULL DEFAULT 0,
    allocated        NUMERIC(14,3) NOT NULL DEFAULT 0,
    reserved         NUMERIC(14,3) NOT NULL DEFAULT 0,
    damaged_rejected NUMERIC(14,3) NOT NULL DEFAULT 0,
    blocked          NUMERIC(14,3) NOT NULL DEFAULT 0,
    qc_hold          NUMERIC(14,3) NOT NULL DEFAULT 0,
    in_transit       NUMERIC(14,3) NOT NULL DEFAULT 0,
    tenant_id        TEXT NOT NULL DEFAULT 'T001',
    plant_id         TEXT NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (allocated + reserved + damaged_rejected + blocked + qc_hold <= on_hand)
);

CREATE TABLE IF NOT EXISTS scm.inventory_movements (
    movement_id   TEXT PRIMARY KEY,
    material_id   TEXT NOT NULL,
    location_id   TEXT NOT NULL,
    lot_id        TEXT,
    movement_type TEXT NOT NULL,
    quantity      NUMERIC(14,3) NOT NULL,
    reference     TEXT,
    tenant_id     TEXT NOT NULL DEFAULT 'T001',
    plant_id      TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.stock_reservations (
    reservation_id   TEXT PRIMARY KEY,
    order_id         TEXT NOT NULL,
    stock_id         TEXT NOT NULL REFERENCES scm.inventory_stock(stock_id),
    quantity         NUMERIC(14,3) NOT NULL CHECK (quantity > 0),
    expires_at       TIMESTAMPTZ NOT NULL,
    order_item_id    TEXT,
    bom_id           TEXT,
    reservation_type TEXT NOT NULL DEFAULT 'soft' CHECK (reservation_type IN ('soft', 'hard')),
    released_at      TIMESTAMPTZ,
    released_reason  TEXT,
    plan_id          TEXT,
    tenant_id        TEXT NOT NULL DEFAULT 'T001',
    plant_id         TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Ensure alteration columns exist on stock_reservations if table was pre-existing
ALTER TABLE scm.stock_reservations ADD COLUMN IF NOT EXISTS released_at TIMESTAMPTZ;
ALTER TABLE scm.stock_reservations ADD COLUMN IF NOT EXISTS released_reason TEXT;
ALTER TABLE scm.stock_reservations ADD COLUMN IF NOT EXISTS plan_id TEXT;

CREATE TABLE IF NOT EXISTS scm.inventory_projections (
    projection_id   TEXT PRIMARY KEY,
    material_id     TEXT NOT NULL,
    projection_date DATE NOT NULL,
    projected_qty   NUMERIC(14,3) NOT NULL,
    run_id          TEXT,
    tenant_id       TEXT NOT NULL DEFAULT 'T001',
    plant_id        TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.shortage_alerts (
    alert_id      TEXT PRIMARY KEY,
    material_id   TEXT NOT NULL REFERENCES scm.materials(material_id),
    order_id      TEXT,
    shortage_date DATE NOT NULL,
    qty_short     NUMERIC(14,3) NOT NULL,
    alert_type    TEXT NOT NULL DEFAULT 'shortage',
    status        TEXT NOT NULL DEFAULT 'open',
    run_id        TEXT,
    tenant_id     TEXT NOT NULL DEFAULT 'T001',
    plant_id      TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.shortage_impacts (
    impact_id             TEXT PRIMARY KEY,
    alert_id              TEXT NOT NULL REFERENCES scm.shortage_alerts(alert_id),
    workflow_id           TEXT,
    material_id           TEXT NOT NULL,
    qty_short             NUMERIC(14,3) NOT NULL,
    need_by               DATE,
    production_order_id   TEXT,
    customer_order_id     TEXT,
    earliest_impact_date  DATE,
    run_id                TEXT,
    tenant_id             TEXT NOT NULL DEFAULT 'T001',
    plant_id              TEXT,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.replenishment_proposals (
    proposal_id TEXT PRIMARY KEY,
    material_id TEXT NOT NULL REFERENCES scm.materials(material_id),
    qty_needed  NUMERIC(14,3) NOT NULL,
    rationale   TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'proposed',
    run_id      TEXT,
    tenant_id   TEXT NOT NULL DEFAULT 'T001',
    plant_id    TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.transfer_proposals (
    transfer_id TEXT PRIMARY KEY,
    material_id TEXT NOT NULL REFERENCES scm.materials(material_id),
    from_plant  TEXT NOT NULL,
    to_plant    TEXT NOT NULL,
    quantity    NUMERIC(14,3) NOT NULL,
    status      TEXT NOT NULL DEFAULT 'proposed',
    run_id      TEXT,
    tenant_id   TEXT NOT NULL DEFAULT 'T001',
    plant_id    TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.customer_orders (
    order_id           TEXT PRIMARY KEY,
    customer_id        TEXT NOT NULL,
    customer_po_no     TEXT,
    source_document_id TEXT,
    requested_date     DATE,
    promised_date      DATE,
    feasibility_status TEXT,
    total_amount       NUMERIC(14,2),
    currency_code      TEXT DEFAULT 'INR',
    status             TEXT,
    ship_to            TEXT,
    priority           TEXT,
    payment_terms      TEXT,
    tenant_id          TEXT NOT NULL DEFAULT 'T001',
    plant_id           TEXT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.customer_order_items (
    item_id     TEXT PRIMARY KEY,
    order_id    TEXT NOT NULL REFERENCES scm.customer_orders(order_id),
    product_id  TEXT NOT NULL REFERENCES scm.products(product_id),
    quantity    NUMERIC(14,3) NOT NULL,
    unit_price  NUMERIC(14,2),
    uom         TEXT DEFAULT 'PC',
    line_status TEXT,
    bom_id      TEXT,
    tenant_id   TEXT NOT NULL DEFAULT 'T001',
    plant_id    TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 3. Finished Goods & Agent Tables (Section 4.2 Spec)
CREATE TABLE IF NOT EXISTS scm.finished_goods_stock (
    fg_stock_id      BIGSERIAL PRIMARY KEY,
    product_id       TEXT NOT NULL REFERENCES scm.products(product_id),
    location_id      TEXT NOT NULL REFERENCES scm.storage_locations(location_id),
    plant_id         TEXT NOT NULL,
    on_hand          NUMERIC(14,3) NOT NULL DEFAULT 0,
    allocated        NUMERIC(14,3) NOT NULL DEFAULT 0,
    reserved         NUMERIC(14,3) NOT NULL DEFAULT 0,
    damaged_rejected NUMERIC(14,3) NOT NULL DEFAULT 0,
    blocked          NUMERIC(14,3) NOT NULL DEFAULT 0,
    qc_hold          NUMERIC(14,3) NOT NULL DEFAULT 0,
    in_transit       NUMERIC(14,3) NOT NULL DEFAULT 0,
    is_synthetic     BOOLEAN NOT NULL DEFAULT TRUE,
    tenant_id        TEXT NOT NULL DEFAULT 'T001',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (allocated + reserved + damaged_rejected + blocked + qc_hold <= on_hand),
    UNIQUE (product_id, location_id)
);

CREATE TABLE IF NOT EXISTS scm.fg_reservations (
    reservation_id   TEXT PRIMARY KEY,
    order_id         TEXT NOT NULL,
    order_item_id    TEXT,
    fg_stock_id      BIGINT NOT NULL REFERENCES scm.finished_goods_stock(fg_stock_id),
    quantity         NUMERIC(14,3) NOT NULL CHECK (quantity > 0),
    reservation_type TEXT NOT NULL DEFAULT 'soft' CHECK (reservation_type IN ('soft', 'hard')),
    expires_at       TIMESTAMPTZ NOT NULL,
    released_at      TIMESTAMPTZ,
    released_reason  TEXT,
    plan_id          TEXT,
    tenant_id        TEXT NOT NULL DEFAULT 'T001',
    plant_id         TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scm.inventory_check_plans (
    plan_id     TEXT PRIMARY KEY,
    request_id  TEXT NOT NULL,
    order_id    TEXT NOT NULL,
    payload     JSONB NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('draft', 'committed', 'superseded', 'expired', 'failed')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS scm.inventory_check_runs (
    run_id        TEXT PRIMARY KEY,
    request_id    TEXT UNIQUE NOT NULL,
    order_id      TEXT NOT NULL,
    trigger       TEXT NOT NULL,
    mode          TEXT NOT NULL CHECK (mode IN ('agent', 'deterministic')),
    overall_route TEXT,
    result        JSONB,
    tool_calls    JSONB,
    llm_calls     INT DEFAULT 0,
    llm_retries   INT DEFAULT 0,
    duration_ms   INT,
    error         TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Indexes for performance & concurrency
CREATE INDEX IF NOT EXISTS idx_scm_inv_stock_mat_loc ON scm.inventory_stock(material_id, location_id);
CREATE INDEX IF NOT EXISTS idx_scm_inv_stock_plant ON scm.inventory_stock(plant_id);
CREATE INDEX IF NOT EXISTS idx_scm_stock_res_order ON scm.stock_reservations(order_id);
CREATE INDEX IF NOT EXISTS idx_scm_stock_res_active ON scm.stock_reservations(stock_id) WHERE released_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_scm_fg_stock_prod ON scm.finished_goods_stock(product_id, location_id);
CREATE INDEX IF NOT EXISTS idx_scm_fg_res_active ON scm.fg_reservations(fg_stock_id) WHERE released_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_scm_bom_items_bom ON scm.bom_items(bom_id);
CREATE INDEX IF NOT EXISTS idx_scm_material_lots_exp ON scm.material_lots(material_id, expiry_date);
CREATE INDEX IF NOT EXISTS idx_scm_plans_req ON scm.inventory_check_plans(request_id);
