-- Migration: 005_returns_rma_debit_notes_DRAFT.sql
-- Status: DRAFT ONLY - NOT APPLIED TO NEON
-- Creates tenant-scoped Returns/RMA and Debit Notes tables.
-- Must be applied by the table owner BEFORE 003_rls_tenant_policies_DRAFT.sql
-- so Section 3 of 003 automatically enables strict RLS on all 4 tables.

CREATE TABLE IF NOT EXISTS public.return_authorizations (
    rma_id TEXT PRIMARY KEY,
    return_type TEXT NOT NULL,
    order_id TEXT,
    shipment_id TEXT,
    po_id TEXT,
    grn_id TEXT,
    customer_id TEXT,
    supplier_id TEXT,
    reason_code TEXT NOT NULL,
    reason_notes TEXT,
    status TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    authorized_by TEXT,
    tenant_id TEXT NOT NULL,
    plant_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_return_auth_tenant_plant
    ON public.return_authorizations (tenant_id, plant_id);
CREATE INDEX IF NOT EXISTS idx_return_auth_tenant_order
    ON public.return_authorizations (tenant_id, order_id);
CREATE INDEX IF NOT EXISTS idx_return_auth_tenant_po_grn
    ON public.return_authorizations (tenant_id, po_id, grn_id);

CREATE TABLE IF NOT EXISTS public.return_items (
    return_item_id TEXT PRIMARY KEY,
    rma_id TEXT NOT NULL REFERENCES public.return_authorizations(rma_id) ON DELETE RESTRICT,
    order_item_id TEXT,
    po_line_id TEXT,
    grn_line_id TEXT,
    product_id TEXT,
    material_id TEXT,
    lot_id TEXT,
    requested_qty DOUBLE PRECISION NOT NULL,
    received_qty DOUBLE PRECISION NOT NULL DEFAULT 0,
    unit_price DOUBLE PRECISION NOT NULL,
    currency_code TEXT NOT NULL,
    disposition TEXT,
    qc_inspection_id TEXT,
    dispatch_ref TEXT,
    dispatched_at TEXT,
    tenant_id TEXT NOT NULL,
    plant_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_return_items_tenant_rma
    ON public.return_items (tenant_id, rma_id);
CREATE INDEX IF NOT EXISTS idx_return_items_tenant_sources
    ON public.return_items (tenant_id, order_item_id, grn_line_id);

CREATE TABLE IF NOT EXISTS public.debit_notes (
    debit_note_id TEXT PRIMARY KEY,
    rma_id TEXT NOT NULL REFERENCES public.return_authorizations(rma_id),
    po_id TEXT,
    grn_id TEXT,
    supplier_id TEXT NOT NULL,
    currency_code TEXT NOT NULL,
    subtotal_amount DOUBLE PRECISION NOT NULL,
    tax_amount DOUBLE PRECISION NOT NULL DEFAULT 0,
    tax_breakdown_json TEXT,
    freight_amount DOUBLE PRECISION NOT NULL DEFAULT 0,
    deductions_amount DOUBLE PRECISION NOT NULL DEFAULT 0,
    total_amount DOUBLE PRECISION NOT NULL,
    approval_id TEXT,
    finance_request_id TEXT,
    finance_handoff_ref TEXT,
    status TEXT NOT NULL,
    issued_at TEXT,
    settled_at TEXT,
    tenant_id TEXT NOT NULL,
    plant_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_debit_notes_tenant_plant
    ON public.debit_notes (tenant_id, plant_id);
CREATE INDEX IF NOT EXISTS idx_debit_notes_tenant_rma
    ON public.debit_notes (tenant_id, rma_id);
CREATE INDEX IF NOT EXISTS idx_debit_notes_tenant_approval
    ON public.debit_notes (tenant_id, approval_id);

CREATE TABLE IF NOT EXISTS public.debit_note_adjustments (
    adjustment_id TEXT PRIMARY KEY,
    debit_note_id TEXT NOT NULL REFERENCES public.debit_notes(debit_note_id) ON DELETE RESTRICT,
    adjustment_type TEXT NOT NULL,
    description TEXT NOT NULL,
    rate_pct DOUBLE PRECISION,
    amount DOUBLE PRECISION NOT NULL,
    tenant_id TEXT NOT NULL,
    plant_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_dn_adjustments_tenant_dn
    ON public.debit_note_adjustments (tenant_id, debit_note_id);
