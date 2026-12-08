-- DRAFT MIGRATION 052: Tenant-neutral quarantine support on public.processed_emails
-- STATUS: DRAFT ONLY — DO NOT APPLY TO NEON WITHOUT ACCESS-CONTROL REVIEW AND APPROVAL.
-- ACCESS MODEL:
--   - public.processed_emails remains tenant-neutral (excluded from 003 RLS) so unmapped
--     intake messages can be quarantined without creating tenantless customer_orders.
--   - Runtime role `supply_chain_user` receives least-privilege SELECT, INSERT, UPDATE
--     (no DELETE) and must enforce mailbox/tenant authorization in `reclassify_email`.
--   - Only platform/intake administrators or authorized tenant reviewers (for their
--     mapped mailbox_user) may view/reclassify `unassigned_tenant` rows.

ALTER TABLE public.processed_emails
    ADD COLUMN IF NOT EXISTS tenant_id TEXT,
    ADD COLUMN IF NOT EXISTS mailbox_user TEXT,
    ADD COLUMN IF NOT EXISTS quarantine_reason TEXT;

ALTER TABLE public.processed_emails
    DROP CONSTRAINT IF EXISTS processed_emails_classification_check;

ALTER TABLE public.processed_emails
    ADD CONSTRAINT processed_emails_classification_check
    CHECK (classification = ANY (ARRAY[
        'order'::text,
        'enquiry'::text,
        'not_order'::text,
        'needs_review'::text,
        'error'::text,
        'order_change'::text,
        'supplier_update'::text,
        'unassigned_tenant'::text
    ]));

CREATE INDEX IF NOT EXISTS idx_processed_emails_quarantine
    ON public.processed_emails (classification, processed_at DESC)
    WHERE classification = 'unassigned_tenant';

GRANT SELECT, INSERT, UPDATE ON public.processed_emails TO supply_chain_user;
GRANT USAGE, SELECT ON SEQUENCE public.processed_emails_id_seq TO supply_chain_user;
