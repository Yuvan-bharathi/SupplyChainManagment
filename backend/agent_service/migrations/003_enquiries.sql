-- Migration 003: Add enquiries table and extend classification constraint
-- Idempotent migration for Enquiry handling

-- 1. Extend processed_emails.classification CHECK constraint to include 'enquiry'
ALTER TABLE processed_emails DROP CONSTRAINT IF EXISTS processed_emails_classification_check;
ALTER TABLE processed_emails ADD CONSTRAINT processed_emails_classification_check 
  CHECK (classification IN ('order', 'enquiry', 'not_order', 'needs_review', 'error'));

-- 2. Create enquiries table
CREATE TABLE IF NOT EXISTS enquiries (
  id                     BIGSERIAL PRIMARY KEY,
  email_message_id       TEXT NOT NULL UNIQUE REFERENCES processed_emails(message_id),
  client_name            TEXT,
  contact_email          TEXT NOT NULL,
  contact_phone          TEXT,
  enquiry_type           TEXT NOT NULL DEFAULT 'general'
                         CHECK (enquiry_type IN ('price_quote', 'availability', 'lead_time', 'bulk_purchase', 'general')),
  product                TEXT,
  quantity               INTEGER CHECK (quantity IS NULL OR quantity > 0),
  target_price           NUMERIC(14,2),
  currency               CHAR(3) NOT NULL DEFAULT 'INR',
  expected_delivery_date DATE,
  message_summary        TEXT NOT NULL,                                         -- 1-3 sentence neutral summary written by the agent
  missing_information    JSONB NOT NULL DEFAULT '[]'::jsonb,                    -- e.g. ["po_number","delivery_date"]
  status                 TEXT NOT NULL DEFAULT 'new'
                         CHECK (status IN ('new', 'quoted', 'converted_to_order', 'closed')),
  converted_order_id     BIGINT REFERENCES orders(id),
  confidence             NUMERIC(3,2) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  raw_extraction         JSONB NOT NULL,
  created_at             TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_enquiries_status  ON enquiries (status);
CREATE INDEX IF NOT EXISTS idx_enquiries_contact ON enquiries (contact_email);

-- 3. Grant least-privilege permissions to order_intake_service role
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'order_intake_service') THEN
        GRANT SELECT, INSERT, UPDATE ON TABLE enquiries TO order_intake_service;
        GRANT USAGE, SELECT ON SEQUENCE enquiries_id_seq TO order_intake_service;
        REVOKE DELETE, TRUNCATE ON TABLE enquiries FROM order_intake_service;
    END IF;
END
$$;
