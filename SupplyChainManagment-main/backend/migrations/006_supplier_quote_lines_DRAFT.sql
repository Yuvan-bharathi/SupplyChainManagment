-- Draft Migration 006: Multi-line supplier quote pricing support
-- Status: DRAFT (not auto-applied to production)

CREATE TABLE IF NOT EXISTS public.supplier_quote_lines (
    quote_line_id TEXT PRIMARY KEY,
    quote_id      TEXT NOT NULL,
    rfq_id        TEXT NOT NULL,
    material_id   TEXT NOT NULL,
    quantity      NUMERIC(18, 4) NOT NULL CHECK (quantity > 0),
    unit_price    NUMERIC(18, 4) NOT NULL CHECK (unit_price > 0),
    freight       NUMERIC(18, 4) NOT NULL DEFAULT 0 CHECK (freight >= 0),
    duty_tax      NUMERIC(18, 4) NOT NULL DEFAULT 0 CHECK (duty_tax >= 0),
    landed_cost   NUMERIC(18, 4) NOT NULL CHECK (landed_cost > 0),
    tenant_id     TEXT NOT NULL,
    plant_id      TEXT NOT NULL DEFAULT '',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_supplier_quote_lines_quote_id
    ON public.supplier_quote_lines (quote_id);

CREATE INDEX IF NOT EXISTS idx_supplier_quote_lines_rfq_tenant
    ON public.supplier_quote_lines (rfq_id, tenant_id);
