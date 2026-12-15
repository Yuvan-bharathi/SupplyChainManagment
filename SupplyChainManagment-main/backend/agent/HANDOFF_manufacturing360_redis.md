# Handoff: manufacturing360 + Redis migration

Branch: `manufacturing360-redis` (the full history is not included in this zip; ask for a git bundle if you want it).

## What changed
The agents no longer use the Neon Postgres schema. With `DATA_BACKEND=hybrid`:
- **manufacturing360** (team Postgres) is **read only**: a read-only session runs plain `SELECT`s and copies the reference data into Redis (`src/data/m360.py`). Nothing writes to it, and guards plus tests (`tests/test_manufacturing360_never_written.py`) enforce this.
- **Redis** holds everything the agents create: orders, runs, reservations, proposals, drafts, alerts and so on. Tables with no source in manufacturing360 get deterministic synthetic data flagged `is_synthetic` (`src/data/seed.py`).
- All code for the new backend is in `src/data/`. Legacy modules branch with `if is_hybrid():`, and the legacy SQL is still there for `DATA_BACKEND=postgres`.
- Design notes: `agent_architecture_analysis/10_schema_migration_mapping.md`, `11_table_categorisation.md`, `12_migration_decisions_and_plan.md`.

## Setup
1. Python 3.13, `pip install -r requirements.txt`.
2. A local Redis 7 with AOF on (we used Memurai on Windows).
3. Copy `.env.example` to `.env` and set:
   - `DATA_BACKEND=hybrid`
   - `MANUFACTURING_DATABASE_URL` (a read-only account is recommended)
   - `REDIS_URL`, `REDIS_KEY_PREFIX`
   - `DEFAULT_PLANT_ID`: a real manufacturing360 plant id
   - optionally `PLANNING_PROVIDER=finite_capacity` for the capacity-based planner
4. Load the data: `python scripts/seed_redis.py` (manufacturing360 snapshot plus the synthetic seed).

## Tests
`pytest -m offline` runs everything without a database or LLM (in-memory Redis). The last run gave 390 passed and 5 skipped.

## Not done yet
- Never run against the live manufacturing360 server, which was unreachable from our machine. The mapping was built from the captured table structure. Check `scripts/seed_redis.py` output first.
- manufacturing360 suppliers have no email addresses, so supplier-email recognition and PO follow-up drafts need contacts from somewhere.
- Pre-existing behaviour kept as is: when an order is re-run, the stock check still counts the order's own soft reservations as taken.
