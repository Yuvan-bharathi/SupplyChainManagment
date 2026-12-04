# Role Password Rotation Runbook (`inventory_agent_service`)

Use this runbook to rotate the PostgreSQL password for `inventory_agent_service` (and, if needed, other roles whose credentials appeared in earlier scripts or commit `12057b6`).

> [!CAUTION]
> Because `neondb_owner` credentials previously appeared in committed scripts/tests (commit `12057b6`), you should rotate **both** `inventory_agent_service` and `neondb_owner` (via the Neon Console), as well as `supply_chain_user`, and purge any exposed secrets from git history if sharing this repository externally.

---

## Step 1 — Generate a Strong New Password

Generate a 32-character URL-safe password (no unescaped `#` or `@` characters that break PostgreSQL URI parsing):

```powershell
python -c "import secrets; print(secrets.token_urlsafe(24))"
```

Keep the generated value in your password manager and paste it **only** when prompted or into `.env` (never commit `.env`).

---

## Step 2 — Connect as Database Owner (`neondb_owner`)

Using `psql` (or Neon SQL Editor in the Neon Dashboard):

```powershell
# Do NOT put passwords in shell history permanently; pass via temporary session variable
$env:ADMIN_DATABASE_URL = Read-Host "Paste current neondb_owner connection string" -AsSecureString |
  ForEach-Object { [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($_)) }
psql $env:ADMIN_DATABASE_URL
```

---

## Step 3 — Rotate the Role Password in PostgreSQL

Inside `psql` (or Neon SQL Editor), run:

```sql
ALTER ROLE inventory_agent_service WITH PASSWORD '<NEW_GENERATED_PASSWORD>';
```

Verify the role remains `LOGIN` and non-superuser with no destructive privileges:

```sql
SELECT rolname, rolsuper, rolcreaterole, rolcreatedb, rolcanlogin
FROM pg_roles
WHERE rolname = 'inventory_agent_service';
```

---

## Step 4 — Update `.env` and Runtime Secret Stores

1. Open `.env` (gitignored) and set `INVENTORY_DATABASE_URL`:

   ```dotenv
   INVENTORY_DATABASE_URL=postgresql://inventory_agent_service:<NEW_GENERATED_PASSWORD>@<NEON_HOST>/supply_chain_management?sslmode=require
   ```

2. If your password contains special URL characters (e.g. `+`, `/`, `=`, `?`, `#`), URL-encode them with `urllib.parse.quote(pw, safe="")` before placing into the URI.
3. Update `INVENTORY_DATABASE_URL` in any CI/CD, Docker Compose env files, or deployment secret manager.
4. Clear temporary shell variables: `Remove-Item Env:ADMIN_DATABASE_URL -ErrorAction SilentlyContinue`.

---

## Step 5 — Verify Connectivity & Least Privilege Before Restarting Services

Run a read-only connection check with the new `.env`:

```powershell
python -c "import psycopg; from src.config import get_settings; conn = psycopg.connect(get_settings().effective_inventory_db_url); cur = conn.cursor(); cur.execute('SELECT current_user, COUNT(*) FROM scm.products'); print(cur.fetchone()); conn.close()"
```

Expected output: `('inventory_agent_service', <count>)`.

Confirm `DELETE` is still denied:

```powershell
python -c "import psycopg; from src.config import get_settings; conn = psycopg.connect(get_settings().effective_inventory_db_url); conn.execute('DELETE FROM scm.products WHERE 1=0')"
```

Expected: `psycopg.errors.InsufficientPrivilege`.

---

## Step 6 — Restart Services & Verify `/healthz`

1. Stop any running processes (`inventory-api`, `order-orchestrator`, `inventory-scheduler`).
2. Start services cleanly:

   ```powershell
   .\scripts\run_services.ps1 -NoLlmDispatcher
   ```

3. Verify HTTP health endpoint:

   ```powershell
   Invoke-RestMethod http://localhost:8000/healthz
   ```

Expected: `"status": "ok"` (or active `orchestrator` / `dispatcher` heartbeat with zero `401`/`FATAL password authentication failed` errors in logs).

---

## Advisory Checklist for Other Exposed Credentials in Repo Scripts

The repository audit found hard-coded `neondb_owner` and role credentials in older helper scripts/tests (`scripts/apply_migration_*.py`, `scripts/load_dataset.py`, `scripts/seed_*.py`, `scripts/run_evals*.py`, `scripts/setup_*.py`, `tests/test_allocation_scenarios.py`, `tests/test_event_driven.py`, `tests/test_inventory_scenarios.py`, `tests/test_orchestrator_and_ladder.py`, `tests/test_reservation_cleaner.py`), including one committed occurrence in `12057b6`. Before any shared deployment:
1. Rotate `neondb_owner` in the Neon Console.
2. Rotate `supply_chain_user` and `order_intake_service` via `ALTER ROLE`.
3. Remove `Admin`/`Owner` connection literals from any remaining helper scripts or move them to `ADMIN_DATABASE_URL` in `.env`.
