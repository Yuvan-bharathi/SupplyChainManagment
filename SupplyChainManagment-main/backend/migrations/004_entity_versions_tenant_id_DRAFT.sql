-- Migration: 004_entity_versions_tenant_id_DRAFT.sql
-- Status: DRAFT ONLY - NOT APPLIED TO NEON
-- Prerequisite: Must be applied by the table owner (e.g. neondb_owner) BEFORE
-- enabling strict RLS in 003_rls_tenant_policies_DRAFT.sql.
-- Adds tenant_id to public.scm_entity_versions and backfills existing rows.

ALTER TABLE IF EXISTS public.scm_entity_versions
    ADD COLUMN IF NOT EXISTS tenant_id TEXT;

CREATE INDEX IF NOT EXISTS idx_scm_entity_versions_tenant_id
    ON public.scm_entity_versions (tenant_id);

-- Backfill existing entity versions from their owning tenant tables
UPDATE public.scm_entity_versions v
SET tenant_id = o.tenant_id
FROM public.customer_orders o
WHERE v.tenant_id IS NULL
  AND v.entity_key = 'order:' || o.order_id;

UPDATE public.scm_entity_versions v
SET tenant_id = a.tenant_id
FROM public.approval_requests a
WHERE v.tenant_id IS NULL
  AND v.entity_key = 'approval:' || a.approval_id;

UPDATE public.scm_entity_versions v
SET tenant_id = t.tenant_id
FROM public.transfer_proposals t
WHERE v.tenant_id IS NULL
  AND v.entity_key = 'transfer:' || t.transfer_id;
