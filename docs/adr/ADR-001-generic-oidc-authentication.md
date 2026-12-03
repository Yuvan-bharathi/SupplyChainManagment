# ADR-001: Production Authentication — Provider-Neutral Generic OIDC / JWT

- **Status:** Accepted design · Phases 2B.1–2D completed · Phase 2E (Production deployment) pending
- **Date:** 2026-12-01
- **Scope:** FastAPI BFF (`backend/`), React SPA (`frontend/`), Agent/Worker Service Auth, Neon PostgreSQL `auth` Schema, CloudFront/Amplify/Elastic Beanstalk Routing

### Implementation Phase Tracker

| Phase | Scope | Status |
|---|---|---|
| 2B.1 | Provider-neutral OIDC/JWT core | **Completed** |
| 2B.2 | Neon PostgreSQL session persistence | **Completed** |
| 2B.3 | Live OIDC provider integration | **Completed** |
| 2C | Frontend authentication integration | **Completed** |
| 2D | End-to-end authentication validation | **Completed** |
| 2E | Production deployment | **Paused** (deferred to deployment) |

---

## 1. Decision Summary

The platform separates **authentication** (external OIDC Identity Provider + FastAPI verification) from **authorization** (internal platform `users_and_roles`, `user_plants`, `tenants`, `approval_delegations`, and `policy_rules`).

### Decision Table (Accepted, Pending, and Rejected)

| Category | Decision / Option | Status | Notes |
|---|---|---|---|
| **Authentication standard** | Provider-neutral Generic OIDC / JWT (RFC 9700, RFC 8725) | **Accepted** | Avoids vendor lock-in; integrates behind `IdentityVerifier` |
| **Browser authentication** | FastAPI Backend-for-Frontend (BFF) with Auth Code + PKCE (`S256`) | **Accepted** | Keeps access/refresh tokens server-side |
| **Session store** | Neon PostgreSQL, dedicated `auth` schema | **Accepted** | Shared persistent store; requires DBA schema/grants migration |
| **Identity mapping** | Administrator pre-provisioned `(issuer, subject)` key | **Accepted** | Primary external key in `auth.user_external_identities` |
| **Email auto-linking** | Automatic account linking by JWT `email` | **Rejected** | Prohibited to prevent account takeover |
| **Unmapped identities** | Reject with `403 USER_NOT_PROVISIONED` | **Accepted** | No permissive `"Supply Chain Manager"` default in production |
| **External role claims** | Authoritative JWT `role` / `groups` claims | **Rejected** | Internal `users_and_roles` remains sole authority |
| **Session idle timeout** | 30 minutes | **Accepted** | Enforced server-side via `last_seen_at` |
| **Absolute session lifetime** | 8 hours | **Accepted** | Hard cap regardless of refresh activity |
| **MFA** | Required and enforced via approved `acr`/`amr` assurance or trusted IdP MFA policy | **Accepted** | Configured allowlist (`OIDC_REQUIRED_ACR_VALUES` / `OIDC_REQUIRED_AMR_VALUES`) or attested provider-side MFA policy; merely having any `amr` claim is insufficient |
| **Logout** | Local session revocation + provider logout (`end_session_endpoint`) | **Accepted** | Immediate server-side revocation + cookie clearing |
| **Browser session cookie** | `__Host-scm_session` (`Secure`, `HttpOnly`, `SameSite=Lax`, `Path=/`, no `Domain`) | **Accepted** | Paired with CloudFront same-origin `/api/*` routing |
| **CSRF protection** | Required `X-CSRF-Token` on cookie-authenticated mutations | **Accepted** | Applies to `POST`, `PATCH`, `PUT`, `DELETE` |
| **Agent / worker auth** | Separate OAuth 2.0 Client Credentials Bearer JWT | **Accepted** | Never shares browser session path; never holds `approval.decide` or `system.all` |
| **Actual OIDC provider & config** | Provider, `OIDC_ISSUER_URL`, `OIDC_CLIENT_ID`, secret, `aud`, scopes, callback URL | **Pending** | Required before Phase 2B.3 end-to-end testing |
| **Direct SPA token storage** | Browser-managed OAuth tokens in JS memory/Web Storage | **Rejected** | Replaced by BFF + `__Host-` cookie |
| **Process-local session dicts** | In-memory Python dictionaries for BFF sessions / PKCE state | **Rejected** | Incompatible with restarts and multi-instance EB |

---

## 2. Target Architecture Diagram

```mermaid
flowchart LR
    Browser["React SPA (https://<public-origin>)"] -- "Same-Origin /api/* + __Host-scm_session + X-CSRF-Token" --> CF["CloudFront (Single Public Origin)"]
    CF -- "Static Assets (/*)" --> Amplify["AWS Amplify / S3"]
    CF -- "/api/*" --> FastAPI["FastAPI BFF & API (Elastic Beanstalk)"]
    FastAPI -- "Auth Code + PKCE (S256) + JWKS" --> IdP["External OIDC Provider (MFA Required)"]
    FastAPI -- "Sessions / PKCE State / Refresh Rotation" --> AuthDB["Neon PostgreSQL (dedicated auth schema)"]
    Agents["AI Agent Runtime & Workers"] -- "Client Credentials Bearer JWT" --> FastAPI
    FastAPI -- "BrowserSessionVerifier" --> Mapper["IdentityMapper: (issuer, subject) -> user_id"]
    FastAPI -- "ServiceJwtVerifier" --> SvcRegistry["Service Account Registry (Narrow Scopes)"]
    Mapper --> AuthZ["RequestContext (users_and_roles + user_plants + tenants + policy_rules)"]
    SvcRegistry --> AuthZ
```

---

## 3. Mandatory Architecture Safeguards

1. **Separate `BrowserSessionVerifier` and `ServiceJwtVerifier`:**
   - Human browser requests authenticate exclusively via `__Host-scm_session` + `X-CSRF-Token`.
   - Agent runtime and background workers authenticate exclusively via `Authorization: Bearer <jwt>` (Client Credentials).
   - A service token must never enter the browser session path, and a browser session cookie must never satisfy service-only routes.
2. **Explicit Endpoint Authentication Policies:**
   - Public endpoints: `/api/v1/health`, `/api/v1/auth/login`, `/api/v1/auth/callback`.
   - Browser-session + CSRF endpoints: `/api/v1/auth/logout`, `/api/v1/me`, and all human UI routes (including `POST /api/v1/approvals/{id}/decisions`).
   - Service-JWT-capable endpoints: explicitly allowlisted internal/agent endpoints only; service identities are barred from `approval.decide` and `system.all`.
3. **Stable `(issuer, subject)` Identity Mapping & Authoritative Internal RBAC:**
   - Map `(issuer, subject)` -> internal `user_id` via `auth.user_external_identities`.
   - Reject unmapped subjects with `403 USER_NOT_PROVISIONED`.
   - Ignore external JWT `role`/`groups` claims; derive `role`, `permissions`, `allowed_tenants`, and `allowed_plants` exclusively from `users_and_roles`, `user_plants`, `tenants`, and `approval_delegations`.
4. **Separate Token Validation & Distinct Token Profiles (RFC 8725):**
   - **ID Tokens are never accepted as API access tokens.** Validation is split into three explicit profiles:

   | Profile | Purpose | `iss` | `aud` | `typ` / Format | Permitted `alg` | Required Claims |
   |---|---|---|---|---|---|---|
   | **Browser OIDC ID Token** | Verifies user authentication at `/api/v1/auth/callback` | Exact `OIDC_ISSUER_URL` | Exact `OIDC_CLIENT_ID` | OIDC ID Token JWT | `OIDC_ALLOWED_ALGORITHMS` (`RS256`/`ES256`) | `sub`, `nonce` (exact match), `exp`, `iat`, and enforceable MFA (`OIDC_REQUIRED_ACR_VALUES` / `OIDC_REQUIRED_AMR_VALUES` or trusted IdP MFA policy attestation) |
   | **Browser OIDC Access Token** | Server-side BFF token validation & refresh/UserInfo | Exact `OIDC_ISSUER_URL` | Exact `OIDC_API_AUDIENCE` (for JWT profile) | Documented JWT (`at+jwt`/JWT) **or** Opaque token (via provider introspection / UserInfo; never decoded locally) | `OIDC_ALLOWED_ALGORITHMS` (JWT only) | `sub`, `exp`, `nbf` (if present), `scope` (JWT); active introspection / `sub` match (Opaque). **ID tokens rejected.** |
   | **Service JWT (`ServiceJwtVerifier`)** | Agent runtime & background worker Client Credentials auth | Exact `SERVICE_JWT_ISSUER` (or `OIDC_ISSUER_URL`) | Exact `OIDC_API_AUDIENCE` | `at+jwt` / `JWT` (service profile) | `OIDC_ALLOWED_ALGORITHMS` (`RS256`/`ES256`) | `sub` (service identity), `exp`, `nbf` (if present), `scope` (narrow service scopes) |

5. **CSRF Token Lifecycle:**
   - **Issuance:** When `auth.bff_sessions` is created at `/api/v1/auth/callback`, the BFF generates a cryptographically random CSRF secret, stores `SHA-256(csrf_token)` in `auth.bff_sessions.csrf_token_hash`, and delivers the token to the browser via a same-origin `__Host-scm_csrf` cookie (`Secure`, `SameSite=Lax`, `Path=/`, readable by SPA JS) and/or `GET /api/v1/me` response metadata.
   - **Binding & Validation:** All cookie-authenticated `POST`, `PATCH`, `PUT`, and `DELETE` requests must include `X-CSRF-Token`; the middleware hashes the header value and compares it in constant time against `auth.bff_sessions.csrf_token_hash` (`403 CSRF_VALIDATION_FAILED` on missing/mismatch).
   - **Rotation:** The CSRF token rotates on every new login and on every server-side refresh-token rotation (`refresh_generation` bump), updating `csrf_token_hash` and re-issuing `__Host-scm_csrf`.
   - **Invalidation:** On `POST /api/v1/auth/logout`, idle/absolute expiry, or refresh-replay revocation, the server invalidates the session (`revoked_at = NOW()`) and clears `__Host-scm_csrf` (`Max-Age=0`), making any cached CSRF token unusable.

6. **Transactional Session, Concurrent Refresh Protection & Replay Detection:**
   - `auth.oauth_login_states` consumes `state` atomically (`DELETE ... RETURNING *`) to prevent callback replay.
   - `auth.bff_sessions` tracks `refresh_generation` and `refresh_token_hash`; concurrent refreshes serialize per session row (`SELECT ... FOR UPDATE`), and presenting a previously rotated refresh token revokes the entire session family (`revoked_at = NOW()`).
7. **Server-Side Encryption & Least-Privilege Dedicated Schema:**
   - Refresh tokens, access tokens, and PKCE `code_verifier` values are encrypted at rest using a server-side `SESSION_ENCRYPTION_KEY`.
   - Authentication tables live in a dedicated Neon PostgreSQL `auth` schema created by a DBA; the application role (`supply_chain_user`) receives only `SELECT, INSERT, UPDATE, DELETE` on `auth.*` tables (no broad schema `CREATE` privileges).
8. **CloudFront Same-Origin Cookie & CORS Design:**
   - CloudFront serves `/*` (Amplify) and `/api/*` (Elastic Beanstalk) under one HTTPS origin.
   - `__Host-scm_session` omits `Domain`, sets `Path=/`, `Secure`, `HttpOnly`, `SameSite=Lax`.
   - Production CORS restricts `allow_origins` to the exact frontend origin with `allow_credentials=True` (no wildcard `*`).

---

## 4. Unresolved Decisions & Open Blockers

### Identity Provider (External)
- Actual OIDC provider selection
- `OIDC_ISSUER_URL`
- `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` (for confidential BFF client)
- `OIDC_API_AUDIENCE`
- `OIDC_REQUIRED_SCOPES`
- Registered callback URL (`https://<public-origin>/api/v1/auth/callback`)

### Infrastructure
- DBA-approved `auth` schema DDL migration (`auth.oauth_login_states`, `auth.bff_sessions`, `auth.user_external_identities`)
- Least-privilege `supply_chain_user` DML grants on `auth.*`
- Server-side `SESSION_ENCRYPTION_KEY` & secret management (AWS Secrets Manager / EB)
- CloudFront `/api/*` behavior routing & end-to-end HTTPS configuration
- Production `CORS_ALLOWED_ORIGINS`, cookie, and CSRF configuration

### Operations
- Administrator workflow/tooling for pre-provisioning `(issuer, subject)` -> `user_id`
- IdP MFA enforcement and assurance (`acr`/`amr`) policy
- Provider `end_session_endpoint` / token revocation verification
- Service identity registration and narrow permission scopes for teammate's agent runtime

---

## 5. Phase 2B Readiness Classification

| Classification | Items | Notes |
|---|---|---|
| **Phase 2B.1 — Provider-neutral core (Not approved yet; technically ready)** | None for core interfaces & unit tests | Builds `JwksKeyResolver`, `IdTokenValidator`, `AccessTokenValidator`, `ServiceJwtValidator`, `IdentityMapper`, `BrowserSessionVerifier`, `ServiceJwtVerifier`, CSRF lifecycle contracts, and fixture-based tests using configuration placeholders. **Does not deliver a functional end-to-end browser session flow** without Phase 2B.2 and Phase 2B.3. |
| **Blocking database persistence integration (Phase 2B.2)** | DBA `auth` schema creation + least-privilege grants + `SESSION_ENCRYPTION_KEY` format | Required to persist sessions/PKCE state in Neon rather than test doubles. |
| **Blocking provider integration & E2E testing (Phase 2B.3)** | Actual OIDC provider, `OIDC_ISSUER_URL`, `OIDC_CLIENT_ID`/`SECRET`, `OIDC_API_AUDIENCE`, scopes, registered callback URL, IdP MFA & logout endpoint | Required before live login/token exchange can be tested end-to-end. |
| **Blocking production deployment (Phase 2E)** | CloudFront `/api/*` same-origin routing, HTTPS, Secrets Manager, admin `(issuer, subject)` linking runbook, service identity provisioning | Required before production cutover. |

---

## 6. Dependencies & Owners

| Workstream | Dependency | Owner (Known / Placeholder) |
|---|---|---|
| OIDC Provider Registration & MFA Policy | Provider choice, issuer, client credentials, audience, scopes, callback URL | Platform / Security Owner |
| Neon `auth` Schema & Grants | Create `auth` schema + tables + grant DML to `supply_chain_user` | Database Administrator (DBA) |
| CloudFront + EB Routing & Secrets | Route `/api/*` under same origin, HTTPS, `SESSION_ENCRYPTION_KEY` | Cloud / Infrastructure Owner |
| Agent Service Identities | Define service `sub`s and scoped permissions for agent runtime | Backend + Agent Runtime Teammate |
| Phase 2B.1–2B.3 & 2C–2D Implementation | Backend OIDC/BFF, frontend `/login` & `/me` bootstrap, security test suite | Engineering (Pending Phase 2B Approval) |
