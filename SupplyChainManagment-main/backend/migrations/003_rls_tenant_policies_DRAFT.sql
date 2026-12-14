-- ============================================================================
-- REVIEW DRAFT ONLY — DO NOT APPLY TO NEON YET
-- File: 003_rls_tenant_policies_DRAFT.sql
-- Prerequisites:
--   1. Run as table owner (e.g. neondb_owner); `supply_chain_user` owns only 5/101
--      public tables and has `rolbypassrls = false`.
--   2. Apply 004_entity_versions_tenant_id_DRAFT.sql (including tenant_id backfill)
--      BEFORE applying this file so existing scm_entity_versions rows have tenant_id.
-- ============================================================================

-- 1. Pre-tenant user scope lookup policies for authentication/context resolution
--    (`load_user_scope` sets transaction-local `app.lookup_user_id` before tenant_id is known).
ALTER TABLE public.users_and_roles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.users_and_roles FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS user_scope_lookup_select ON public.users_and_roles;
CREATE POLICY user_scope_lookup_select ON public.users_and_roles FOR SELECT
    USING (
        tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
        OR user_id = NULLIF(current_setting('app.lookup_user_id', true), '')
    );

ALTER TABLE public.user_plants ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_plants FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS user_plants_lookup_select ON public.user_plants;
CREATE POLICY user_plants_lookup_select ON public.user_plants FOR SELECT
    USING (
        tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
        OR user_id = NULLIF(current_setting('app.lookup_user_id', true), '')
    );

ALTER TABLE public.tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tenants FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenants_lookup_select ON public.tenants;
CREATE POLICY tenants_lookup_select ON public.tenants FOR SELECT
    USING (
        tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
        OR EXISTS (
            SELECT 1 FROM public.users_and_roles u
            WHERE u.tenant_id = public.tenants.tenant_id
              AND u.user_id = NULLIF(current_setting('app.lookup_user_id', true), '')
        )
    );

-- 2. Global Reference Tables (read-only GLOBAL + tenant-owned rows; writes strictly tenant-scoped)
DO $$
DECLARE
    tbl TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY['currencies', 'uom_conversions']
    LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', tbl);
        EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY;', tbl);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_select ON public.%I;', tbl);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_write ON public.%I;', tbl);
        EXECUTE format(
            'CREATE POLICY tenant_isolation_select ON public.%I FOR SELECT '
            'USING (tenant_id = ''GLOBAL'' OR tenant_id = NULLIF(current_setting(''app.tenant_id'', true), ''''));',
            tbl
        );
        EXECUTE format(
            'CREATE POLICY tenant_isolation_write ON public.%I FOR INSERT '
            'WITH CHECK (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), ''''));',
            tbl
        );
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_update ON public.%I;', tbl);
        EXECUTE format(
            'CREATE POLICY tenant_isolation_update ON public.%I FOR UPDATE '
            'USING (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), '''')) '
            'WITH CHECK (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), ''''));',
            tbl
        );
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_delete ON public.%I;', tbl);
        EXECUTE format(
            'CREATE POLICY tenant_isolation_delete ON public.%I FOR DELETE '
            'USING (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), ''''));',
            tbl
        );
    END LOOP;
END $$;

-- 3. Strict Tenant Isolation for all other public.* tables with `tenant_id`
-- Note: Never allows an unset/empty `app.tenant_id` to access tenant rows.
DO $$
DECLARE
    rec RECORD;
BEGIN
    FOR rec IN
        SELECT c.table_name
        FROM information_schema.columns c
        JOIN information_schema.tables t
          ON t.table_schema = c.table_schema AND t.table_name = c.table_name
        WHERE c.table_schema = 'public'
          AND t.table_type = 'BASE TABLE'
          AND c.column_name = 'tenant_id'
          AND c.table_name NOT IN ('currencies', 'uom_conversions')
        ORDER BY c.table_name
    LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', rec.table_name);
        EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY;', rec.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_policy ON public.%I;', rec.table_name);
        EXECUTE format(
            'CREATE POLICY tenant_isolation_policy ON public.%I FOR ALL '
            'USING (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), '''')) '
            'WITH CHECK (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), ''''));',
            rec.table_name
        );
    END LOOP;
END $$;

-- 4. Tables intentionally excluded from tenant_id RLS:
--    - auth.bff_sessions, auth.oauth_login_states, auth.user_external_identities:
--      Pre-tenant identity & session storage; isolated by (issuer, subject) and session_id_hash.
--    - public.enquiries, public.processed_emails:
--      Legacy/external intake tables unused by FastAPI; require tenant_id classification if activated.
