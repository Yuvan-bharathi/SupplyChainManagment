-- ADR-001: Dedicated Neon PostgreSQL `auth` schema for FastAPI BFF & Identity Mapping
-- FOR DBA REVIEW AND MANUAL EXECUTION ONLY.
-- Do NOT execute automatically from application startup.

CREATE SCHEMA IF NOT EXISTS auth;

-- 1. Administrator pre-provisioned external identity mapping: (issuer, subject) -> internal user_id
CREATE TABLE IF NOT EXISTS auth.user_external_identities (
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    user_id TEXT NOT NULL,
    linked_by TEXT NOT NULL,
    linked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (issuer, subject)
);
CREATE INDEX IF NOT EXISTS idx_auth_ext_identities_user_id
    ON auth.user_external_identities (user_id);

-- 2. Single-use PKCE login state & nonce storage
CREATE TABLE IF NOT EXISTS auth.oauth_login_states (
    state_hash TEXT PRIMARY KEY,
    nonce TEXT NOT NULL,
    code_verifier_enc TEXT NOT NULL,
    redirect_to TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auth_login_states_expires_at
    ON auth.oauth_login_states (expires_at);

-- 3. Server-side BFF sessions with encrypted tokens, CSRF hash, and refresh-token rotation
CREATE TABLE IF NOT EXISTS auth.bff_sessions (
    session_id_hash TEXT PRIMARY KEY,
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    user_id TEXT NOT NULL,
    csrf_token_hash TEXT NOT NULL,
    access_token_enc TEXT NOT NULL,
    refresh_token_enc TEXT,
    refresh_token_hash TEXT,
    refresh_generation INTEGER NOT NULL DEFAULT 1,
    created_at DOUBLE PRECISION NOT NULL,
    last_seen_at DOUBLE PRECISION NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    revoked_at DOUBLE PRECISION
);

CREATE INDEX IF NOT EXISTS idx_auth_bff_sessions_user_id
    ON auth.bff_sessions (user_id);

CREATE INDEX IF NOT EXISTS idx_auth_bff_sessions_expires_at
    ON auth.bff_sessions (expires_at);

-- 4. Least-privilege application grants (DBA to confirm target role name)
GRANT USAGE ON SCHEMA auth TO supply_chain_user;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA auth TO supply_chain_user;
