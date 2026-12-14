"""Bounded, thread-safe in-process TTL/LRU cache with strict tenant isolation.

Designed for self-hosted deployments without Redis or cloud-managed caches.
The relational database remains authoritative; cache entries are short-lived
read projections explicitly invalidated on mutations.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple


@dataclass
class _CacheEntry:
    value: Any
    expires_at: float


class TenantTTLCache:
    """Thread-safe bounded LRU + TTL cache keyed strictly by (tenant_id, namespace, key)."""

    def __init__(self, *, max_entries: int = 512, default_ttl_seconds: float = 30.0) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1.")
        if default_ttl_seconds <= 0:
            raise ValueError("default_ttl_seconds must be > 0.")
        self._max_entries = max_entries
        self._default_ttl = float(default_ttl_seconds)
        self._lock = threading.RLock()
        self._entries: OrderedDict[Tuple[str, str, str], _CacheEntry] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    @staticmethod
    def _validate_tenant(tenant_id: str) -> str:
        tid = (tenant_id or "").strip()
        if not tid or tid == "GLOBAL":
            raise PermissionError(f"Tenant context is required for cache access (got {tenant_id!r}).")
        return tid

    def get(self, tenant_id: str, namespace: str, key: str) -> Any:
        tid = self._validate_tenant(tenant_id)
        full_key = (tid, namespace, key)
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(full_key)
            if entry is None:
                self._misses += 1
                return None
            if entry.expires_at <= now:
                del self._entries[full_key]
                self._misses += 1
                return None
            self._entries.move_to_end(full_key)
            self._hits += 1
            return entry.value

    def set(
        self,
        tenant_id: str,
        namespace: str,
        key: str,
        value: Any,
        *,
        ttl_seconds: Optional[float] = None,
    ) -> None:
        tid = self._validate_tenant(tenant_id)
        ttl = float(ttl_seconds if ttl_seconds is not None else self._default_ttl)
        if ttl <= 0:
            return
        full_key = (tid, namespace, key)
        expires_at = time.monotonic() + ttl
        with self._lock:
            if full_key in self._entries:
                self._entries[full_key] = _CacheEntry(value=value, expires_at=expires_at)
                self._entries.move_to_end(full_key)
                return
            while len(self._entries) >= self._max_entries:
                self._entries.popitem(last=False)
                self._evictions += 1
            self._entries[full_key] = _CacheEntry(value=value, expires_at=expires_at)

    def get_or_load(
        self,
        tenant_id: str,
        namespace: str,
        key: str,
        loader: Callable[[], Any],
        *,
        ttl_seconds: Optional[float] = None,
    ) -> Any:
        cached = self.get(tenant_id, namespace, key)
        if cached is not None:
            return cached
        val = loader()
        self.set(tenant_id, namespace, key, val, ttl_seconds=ttl_seconds)
        return val

    def invalidate_namespace(self, tenant_id: str, namespace: str) -> int:
        tid = self._validate_tenant(tenant_id)
        removed = 0
        with self._lock:
            for k in list(self._entries.keys()):
                if k[0] == tid and k[1] == namespace:
                    del self._entries[k]
                    removed += 1
        return removed

    def invalidate_tenant(self, tenant_id: str) -> int:
        tid = self._validate_tenant(tenant_id)
        removed = 0
        with self._lock:
            for k in list(self._entries.keys()):
                if k[0] == tid:
                    del self._entries[k]
                    removed += 1
        return removed

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def stats(self) -> Dict[str, int]:
        with self._lock:
            return {
                "size": len(self._entries),
                "max_entries": self._max_entries,
                "hits": self._hits,
                "misses": self._misses,
                "evictions": self._evictions,
            }
