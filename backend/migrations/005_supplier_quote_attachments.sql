-- Supplier quote attachments (PDF / Excel), stored in PostgreSQL.
--
-- Written by the intake agent; read by the application. The application never
-- creates this table in PostgreSQL itself: apply this script deliberately.
-- Until it is applied, the UI reports that attachment storage is not set up.
--
-- Note: DB Schema Specification v1.2.1 places document binaries in object
-- storage. Keeping them in the database is a project decision; all access goes
-- through app/data/attachment_store.py so the storage can be swapped later.

CREATE TABLE IF NOT EXISTS public.supplier_quote_attachments (
    attachment_id     TEXT PRIMARY KEY,
    tenant_id         TEXT NOT NULL,
    plant_id          TEXT,
    rfq_id            TEXT NOT NULL,
    quote_id          TEXT NOT NULL,
    supplier_id       TEXT NOT NULL,
    file_name         TEXT NOT NULL,
    content_type      TEXT NOT NULL,
    size_bytes        BIGINT NOT NULL CHECK (size_bytes > 0 AND size_bytes <= 10485760),
    content           BYTEA NOT NULL,
    source_message_id TEXT,
    received_at       TEXT,
    created_at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_supplier_quote_attachments_quote
    ON public.supplier_quote_attachments (tenant_id, quote_id);
