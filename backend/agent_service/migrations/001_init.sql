-- Migration 001: Initial schema for Email Order Intake Agent

CREATE TABLE IF NOT EXISTS processed_emails (
  id            BIGSERIAL PRIMARY KEY,
  message_id    TEXT UNIQUE NOT NULL,          -- RFC 5322 Message-ID, used for idempotency
  sender        TEXT NOT NULL,
  subject       TEXT,
  received_at   TIMESTAMPTZ,
  classification TEXT NOT NULL CHECK (classification IN ('order','not_order','needs_review','error')),
  processed_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS orders (
  id               BIGSERIAL PRIMARY KEY,
  email_message_id TEXT NOT NULL REFERENCES processed_emails(message_id),
  client_name      TEXT NOT NULL,
  po_number        TEXT,
  customer_tax_id  TEXT,
  currency         CHAR(3) NOT NULL DEFAULT 'INR',
  total_amount     NUMERIC(14,2),
  payment_terms    TEXT,
  ship_to_address  TEXT,
  status           TEXT NOT NULL DEFAULT 'extracted'
                   CHECK (status IN ('extracted','needs_review','approved','rejected')),
  confidence       NUMERIC(3,2) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  raw_extraction   JSONB NOT NULL,             -- full model output for audit
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (email_message_id)
);

CREATE TABLE IF NOT EXISTS order_items (
  id                     BIGSERIAL PRIMARY KEY,
  order_id               BIGINT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  sku                    TEXT,
  product                TEXT NOT NULL,
  quantity               INTEGER NOT NULL CHECK (quantity > 0),
  unit_price             NUMERIC(14,4),
  line_total             NUMERIC(14,2),
  expected_delivery_date DATE
);

CREATE INDEX IF NOT EXISTS idx_orders_client ON orders (client_name);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders (status);
