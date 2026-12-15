"""Load Redis with reference data (hybrid backend): manufacturing360 sync + deterministic synthetic seed.

Usage:
    python scripts/seed_redis.py                 # sync manufacturing360 (read-only), then seed synthetic tables
    python scripts/seed_redis.py --skip-sync     # re-seed from the reference data already in Redis
    python scripts/seed_redis.py --sync-only     # refresh from manufacturing360 only (drops synthetic supplier offers)
    python scripts/seed_redis.py --as-of 2026-12-10

Needs REDIS_URL, and MANUFACTURING_DATABASE_URL unless --skip-sync. manufacturing360 is only ever read.
Re-running is safe: the seed uses a fixed RNG seed (SEED_RNG_SEED) and replaces whole collections atomically.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import get_settings  # noqa: E402
from src.data import m360, refstore, seed  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skip-sync", action="store_true", help="do not read manufacturing360")
    ap.add_argument("--sync-only", action="store_true", help="only refresh manufacturing360 data")
    ap.add_argument("--as-of", type=date.fromisoformat, default=date.today(), help="reference date (default: today)")
    args = ap.parse_args()
    settings = get_settings()

    if not args.skip_sync:
        try:
            counts = m360.sync(as_of=args.as_of)
        except Exception as exc:  # noqa: BLE001
            print(f"manufacturing360 sync failed ({type(exc).__name__}); is the team server reachable?", file=sys.stderr)
            return 2
        print("manufacturing360 -> Redis:", ", ".join(f"{k}={v}" for k, v in counts.items()))
    if args.sync_only:
        return 0

    ref = {name: refstore.all_rows(name) for name in seed.REQUIRED}
    try:
        data = seed.build_seed(ref, args.as_of, settings.seed_rng_seed)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    counts = seed.store_seed(data)
    print("synthetic seed -> Redis:", ", ".join(f"{k}={v}" for k, v in counts.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
