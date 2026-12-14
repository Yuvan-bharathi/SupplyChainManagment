# Stage 4 — Phase 2E Production Auth0 & Neon PostgreSQL Deployment Guide

## 1. Environment Variables & Secrets (Do Not Commit)
Configure the following in your production secret manager (never commit `.env` or secret values):

- **Database**
  - `DATABASE_URL`: Neon PostgreSQL connection string (`sslmode=require`).
  - `REQUIRE_POSTGRES_GOVERNANCE=true` (also enforced automatically when `NODE_ENV=production`, `APP_ENV=production`, or `SCM_ENV=production` so `PostgresPersistenceStore` fails closed instead of falling back to local SQLite).
- **Environment Mode**
  - `APP_ENV=production` (or `SCM_ENV=production` / `NODE_ENV=production`) — disables `X-Dev-User-Id` / `X-Dev-Role` header bypasses in `resolve_request_context`.
- **Auth0 / OIDC**
  - `AUTH0_DOMAIN`: Auth0 tenant domain.
  - `AUTH0_CLIENT_ID`: Auth0 Regular Web Application Client ID.
  - `AUTH0_CLIENT_SECRET`: Auth0 Regular Web Application Client Secret.
  - `AUTH0_SECRET`: 64-character hex encryption secret for `_a0_session` / `_a0_tx` cookies (`openssl rand -hex 32`).
  - `AUTH0_AUDIENCE`: Optional Auth0 API audience if issuing API access tokens.
  - `AUTH0_SCOPE`: Defaults to `openid profile email`.
  - `APP_BASE_URL`: Production backend origin (`https://...` — required for `Secure` cookies).
  - `FRONTEND_APP_URL`: Production frontend origin (`https://...` — added to CORS `allow_origins` and default post-login/logout redirect).
  - `AUTH0_REDIRECT_URI`: Optional explicit callback URL; defaults to `${APP_BASE_URL}/auth/callback`.

## 2. Auth0 Dashboard Callback & Logout Configuration
- **Allowed Callback URLs:** `${APP_BASE_URL}/auth/callback`
- **Allowed Logout URLs:** `${FRONTEND_APP_URL}`, `${APP_BASE_URL}`
- **Allowed Web Origins:** `${FRONTEND_APP_URL}`, `${APP_BASE_URL}`
- **MFA Policy:** Enforce MFA in Auth0 tenant / Post-Login Action for production users; `OidcSettings` validates `amr`/`acr` claims when `OIDC_TRUSTED_IDP_MFA` / OIDC validators are used.

## 3. Database Migrations (Apply Before Booting Production Workers)
1. [001_auth_schema.sql](file:///c:/Users/Global%20We%20Connect/Desktop/GWC/SupplChainManagment/backend/migrations/001_auth_schema.sql) — creates `auth.user_external_identities`, `auth.oauth_login_states`, and `auth.bff_sessions`.
2. [002_stage3_concurrency_hardening.sql](file:///c:/Users/Global%20We%20Connect/Desktop/GWC/SupplChainManagment/backend/migrations/002_stage3_concurrency_hardening.sql) — adds `requester_user_id` and `escalated_level` to `public.approval_requests`, and creates `public.scm_approval_escalations` and `public.scm_approval_metadata`.
3. Verify `public.scm_entity_versions`, `public.scm_idempotency_records`, `public.scm_mutation_audit_log`, `public.scm_approval_escalations`, `public.scm_approval_metadata`, and `auth.*` tables are accessible to the application DB role.
4. Pre-provision approved users in `auth.user_external_identities` (`(issuer, subject) -> user_id`) and `public.users_and_roles`.

## 4. Rollback Steps
1. **Application rollback:** Redeploy the previous backend container/revision; `002_stage3_concurrency_hardening.sql` only adds nullable columns and additive `scm_*` tables, so it is backward-compatible with prior revisions.
2. **Auth rollback / emergency session revocation:** Rotate `AUTH0_SECRET` to invalidate all `_a0_session` cookies immediately, or delete/revoke rows in `auth.bff_sessions` (`UPDATE auth.bff_sessions SET revoked_at = EXTRACT(EPOCH FROM NOW()) WHERE revoked_at IS NULL;`).
3. **Database schema rollback (if explicitly required):** Drop additive objects (`DROP TABLE IF EXISTS public.scm_approval_escalations, public.scm_approval_metadata;`) only after draining workers.
