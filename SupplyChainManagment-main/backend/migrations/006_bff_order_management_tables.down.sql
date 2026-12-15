-- Rollback for 006_bff_order_management_tables.sql
-- Drops ONLY the 13 newly introduced `public.*` BFF tables in reverse dependency order.
-- Does NOT touch any of the 31 manufacturing domain tables or `auth.*` / `scm_*` tables.

BEGIN;

DROP TABLE IF EXISTS public.approval_steps;
DROP TABLE IF EXISTS public.approval_requests;
DROP TABLE IF EXISTS public.customer_communications;
DROP TABLE IF EXISTS public.sales_po_inbox;
DROP TABLE IF EXISTS public.feasibility_plans;
DROP TABLE IF EXISTS public.order_status_history;
DROP TABLE IF EXISTS public.customer_order_items;
DROP TABLE IF EXISTS public.customer_orders;
DROP TABLE IF EXISTS public.customers;
DROP TABLE IF EXISTS public.user_plants;
DROP TABLE IF EXISTS public.users_and_roles;
DROP TABLE IF EXISTS public.plants;
DROP TABLE IF EXISTS public.tenants;

COMMIT;
