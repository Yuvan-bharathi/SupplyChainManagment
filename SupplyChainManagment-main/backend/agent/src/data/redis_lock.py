"""Named mutual-exclusion lock on Redis without Lua (replaces Postgres advisory locks).

``SET NX PX`` to acquire, compare-and-delete (WATCH/MULTI) to release. The lock expires after ``ttl_ms`` so a crashed worker can
never block a name forever, and acquiring raises TimeoutError instead of silently proceeding. redis-py's built-in Lock is not
used because it releases with a Lua script, which not every Redis-compatible server (or test double) supports.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from redis.exceptions import WatchError

from src.data.redis_client import get_redis, key


@contextmanager
def named_lock(name: str, *, wait_s: float = 120.0, ttl_ms: int = 120_000) -> Iterator[None]:
    r = get_redis()
    lock_key = key("lock", name)
    token = uuid.uuid4().hex
    deadline = time.monotonic() + wait_s
    while not r.set(lock_key, token, nx=True, px=ttl_ms):
        if time.monotonic() >= deadline:
            raise TimeoutError(f"could not acquire lock '{name}' within {wait_s:.0f}s")
        time.sleep(0.05)
    try:
        yield
    finally:
        with r.pipeline() as pipe:
            try:
                pipe.watch(lock_key)
                if pipe.get(lock_key) == token:
                    pipe.multi()
                    pipe.delete(lock_key)
                    pipe.execute()
                else:
                    pipe.unwatch()
            except WatchError:
                pass  # expired and re-acquired by someone else: not ours to delete
