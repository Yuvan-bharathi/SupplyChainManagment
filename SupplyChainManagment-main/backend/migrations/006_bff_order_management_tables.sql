-- Migration: 006_bff_order_management_tables.sql
-- Purpose: Create missing BFF operational tables in `public` schema for Order Manager & Plant Head workflows.
-- Safeguards: Uses CREATE TABLE IF NOT EXISTS only; preserves all 31 existing manufacturing domain tables.

BEGIN;

CREATE TABLE IF NOT EXISTS public.tenants (
    tenant_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.plants (
    plant_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES public.tenants(tenant_id),
    name TEXT NOT NULL,
    code TEXT,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE INDEX IF NOT EXISTS idx_public_plants_tenant ON public.plants (tenant_id);

CREATE TABLE IF NOT EXISTS public.users_and_roles (
    user_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES public.tenants(tenant_id),
    name TEXT NOT NULL,
    email TEXT,
    role TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE INDEX IF NOT EXISTS idx_public_users_tenant ON public.users_and_roles (tenant_id);

CREATE TABLE IF NOT EXISTS public.user_plants (
    user_id TEXT NOT NULL REFERENCES public.users_and_roles(user_id),
    plant_id TEXT NOT NULL REFERENCES public.plants(plant_id),
    tenant_id TEXT NOT NULL REFERENCES public.tenants(tenant_id),
    PRIMARY KEY (user_id, plant_id, tenant_id)
);

CREATE TABLE IF NOT EXISTS public.customers (
    customer_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES public.tenants(tenant_id),
    name TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'OEM',
    gstin TEXT,
    contact TEXT,
    email TEXT,
    phone TEXT,
    payment_terms TEXT DEFAULT 'Net 30',
    status TEXT NOT NULL DEFAULT 'Active',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_public_customers_tenant ON public.customers (tenant_id);

CREATE TABLE IF NOT EXISTS public.customer_orders (
    order_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES public.tenants(tenant_id),
    plant_id TEXT REFERENCES public.plants(plant_id),
    customer_id TEXT REFERENCES public.customers(customer_id),
    po_number TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'NEW',
    priority TEXT NOT NULL DEFAULT 'Normal',
    requested_date DATE,
    promised_date DATE,
    total_amount NUMERIC(14, 2) NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'INR',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_public_orders_tenant_status ON public.customer_orders (tenant_id, status);
CREATE INDEX IF NOT EXISTS idx_public_orders_plant ON public.customer_orders (plant_id);

CREATE TABLE IF NOT EXISTS public.customer_order_items (
    order_item_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES public.customer_orders(order_id) ON DELETE CASCADE,
    tenant_id TEXT NOT NULL REFERENCES public.tenants(tenant_id),
    product_id TEXT,
    material_code TEXT NOT NULL,
    description TEXT,
    quantity NUMERIC(12, 2) NOT NULL CHECK (quantity > 0),
    unit_price NUMERIC(12, 2) NOT NULL DEFAULT 0,
    uom TEXT NOT NULL DEFAULT 'PCS'
);
CREATE INDEX IF NOT EXISTS idx_public_order_items_order ON public.customer_order_items (order_id);

CREATE TABLE IF NOT EXISTS public.order_status_history (
    history_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES public.customer_orders(order_id) ON DELETE CASCADE,
    tenant_id TEXT NOT NULL REFERENCES public.tenants(tenant_id),
    from_status TEXT,
    to_status TEXT NOT NULL,
    changed_by TEXT,
    comment TEXT,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_public_order_history_order ON public.order_status_history (order_id);

CREATE TABLE IF NOT EXISTS public.feasibility_plans (
    plan_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES public.customer_orders(order_id) ON DELETE CASCADE,
    tenant_id TEXT NOT NULL REFERENCES public.tenants(tenant_id),
    plant_id TEXT REFERENCES public.plants(plant_id),
    earliest_feasible DATE,
    proposed_commitment DATE,
    status TEXT NOT NULL DEFAULT 'Pending',
    risk TEXT NOT NULL DEFAULT 'Low',
    confidence INTEGER NOT NULL DEFAULT 80,
    delay_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_public_feasibility_order ON public.feasibility_plans (order_id);

CREATE TABLE IF NOT EXISTS public.sales_po_inbox (
    email_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES public.tenants(tenant_id),
    sender TEXT NOT NULL,
    subject TEXT NOT NULL,
    attachment TEXT,
    received_date TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    customer_name TEXT,
    po_number TEXT,
    extraction_status TEXT NOT NULL DEFAULT 'Pending',
    confidence NUMERIC(4, 2) DEFAULT 0.00
);
CREATE INDEX IF NOT EXISTS idx_public_po_inbox_tenant ON public.sales_po_inbox (tenant_id);

CREATE TABLE IF NOT EXISTS public.customer_communications (
    comm_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES public.tenants(tenant_id),
    order_id TEXT REFERENCES public.customer_orders(order_id) ON DELETE SET NULL,
    customer_name TEXT NOT NULL,
    comm_type TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT 'Agent',
    status TEXT NOT NULL DEFAULT 'Draft',
    created_date TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_public_comms_tenant ON public.customer_communications (tenant_id);

CREATE TABLE IF NOT EXISTS public.approval_requests (
    approval_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES public.tenants(tenant_id),
    plant_id TEXT REFERENCES public.plants(plant_id),
    order_id TEXT REFERENCES public.customer_orders(order_id) ON DELETE CASCADE,
    task_id TEXT,
    entity_type TEXT NOT NULL DEFAULT 'order_commitment',
    entity_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    requested_by TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_public_approvals_tenant_status ON public.approval_requests (tenant_id, status);

CREATE TABLE IF NOT EXISTS public.approval_steps (
    approval_step_id TEXT PRIMARY KEY,
    approval_id TEXT NOT NULL REFERENCES public.approval_requests(approval_id) ON DELETE CASCADE,
    tenant_id TEXT NOT NULL REFERENCES public.tenants(tenant_id),
    step_order INTEGER NOT NULL DEFAULT 1,
    approver_role TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    decision_by TEXT,
    decision_at TIMESTAMPTZ,
    comments TEXT
);
CREATE INDEX IF NOT EXISTS idx_public_approval_steps_apr ON public.approval_steps (approval_id);

COMMIT;
