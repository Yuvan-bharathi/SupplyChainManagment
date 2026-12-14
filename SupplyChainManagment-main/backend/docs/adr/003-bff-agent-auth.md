# ADR 003: BFF-to-Agent-API Authentication

- **Status:** Proposed (Local HS256 active; Asymmetric JWKS for Production)
- **Date:** 2026-12-09

## Context

The Backend-for-Frontend (BFF, FastAPI on port 8000) mints short-lived JWTs per authenticated user when proxying requests to the Agent API (port 8100). Currently, local development uses `AUTH_MODE=hs256` with a shared symmetric secret (`AGENT_API_JWT_SECRET` in `backend/.env`, `AUTH_JWT_SECRET` in the agent service).

## Decision

1. **Local Development Only (`AUTH_MODE=hs256`):**
   - `AUTH_MODE=hs256` with a shared symmetric secret is **strictly for local development**.
   - Production deployments must never use a shared symmetric secret between the BFF and the Agent API.

2. **Production Design (Asymmetric Signing & JWKS):**
   - The BFF signs short-lived JWTs (e.g., 60–120s TTL) using an **asymmetric private key** (EdDSA / Ed25519 or RS256) with a `kid` (Key ID) header.
   - The BFF exposes (or publishes to a shared internal store) a **JWKS endpoint** (`/.well-known/jwks.json`) containing the corresponding public keys.
   - The Agent API (`AUTH_MODE=jwks`) fetches and caches the JWKS, verifying token signatures, `aud` (`scm-agent-api`), `iss`, `exp`, and `kid` without possessing any signing key.
   - **Key Rotation:**
     1. Generate a new key pair with a new `kid` and publish its public key in the JWKS alongside the current key.
     2. Wait for the JWKS cache TTL on the Agent API to expire.
     3. Switch the BFF to sign new tokens with the new `kid`.
     4. After the maximum token TTL has elapsed, remove the old public key from the JWKS.
