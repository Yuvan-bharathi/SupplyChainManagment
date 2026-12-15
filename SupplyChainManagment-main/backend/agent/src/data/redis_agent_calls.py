"""Redis implementation of the agent-call log (replaces ``scm.agent_calls``).

Layout (keys under REDIS_KEY_PREFIX):
- ``agent_call:seq``                    counter -> call_id (ordered, like the bigserial)
- ``agent_call:<call_id>``              JSON row
- ``agent_call:run:<run_id>``           sorted set (score = call_id) -> rows of one run, in order
- ``agent_call:by_time``                sorted set (score = created epoch) -> windowed ops statistics
- ``agent_call:uniq:<run>|<agent>|<lot>|<request_id>``  -> call_id, only when the request carries a request_id

Same replay safety as the Postgres unique index: a second ``record_call`` with the same (run, agent, lot, request_id)
updates the existing row (response kept if the new one is empty) instead of adding a new one.
Known deviation (to optimise later): the two-step reserve (SET NX then update) is not one atomic script, and a lost race
burns one call_id, so ids can have gaps.
"""

from __future__ import annotations

import json
import math
import time
from datetime import UTC, datetime
from typing import Any

from src.data.redis_client import get_redis, key

_LIGHT = ("call_id", "lot_id", "agent", "request", "status", "duration_ms", "error", "created_at")
_FULL = ("call_id", "lot_id", "agent", "request", "response", "status", "duration_ms", "error", "created_at")


def _request_id(request: Any) -> str:
    if not isinstance(request, dict):
        return ""
    rid = request.get("request_id")
    if not rid and isinstance(request.get("request"), dict):
        rid = request["request"].get("request_id")
    return str(rid or "")


def _row_out(rec: dict[str, Any], columns: tuple[str, ...]) -> dict[str, Any]:
    out = {c: rec.get(c) for c in columns}
    if "created_at" in out and out["created_at"] is not None:
        out["created_at"] = datetime.fromtimestamp(float(out["created_at"]), UTC)
    return out


class RedisAgentCallRepository:
    def record_call(
        self,
        *,
        run_id: str,
        agent: str,
        request: dict[str, Any],
        response: dict[str, Any] | None,
        status: str,
        duration_ms: int,
        error: str | None = None,
        lot_id: str | None = None,
        usage: dict[str, Any] | None = None,
        policy_version: str | None = None,
    ) -> int:
        r = get_redis()
        usage = usage or {}
        fields = {
            "status": status,
            "duration_ms": duration_ms,
            "error": error,
            "llm_calls": int(usage.get("llm_calls") or 0),
            "input_tokens": int(usage.get("input_tokens") or 0),
            "output_tokens": int(usage.get("output_tokens") or 0),
            "cost_usd": float(usage.get("cost_usd") or 0),
            "model_ids": list(usage.get("models") or []),
            "policy_version": policy_version,
        }
        rid = _request_id(request)
        call_id = int(r.incr(key("agent_call", "seq")))
        if rid:
            uniq = key("agent_call", "uniq", f"{run_id}|{agent}|{lot_id or ''}|{rid}")
            if not r.set(uniq, call_id, nx=True):
                existing_id = int(r.get(uniq))
                raw = r.get(key("agent_call", existing_id))
                rec = json.loads(raw) if raw else {"call_id": existing_id}
                new_response = response if response is not None else rec.get("response")
                rec.update(fields, response=new_response)
                r.set(key("agent_call", existing_id), json.dumps(rec, default=str))
                return existing_id
        now = time.time()
        rec = {
            "call_id": call_id,
            "run_id": run_id,
            "lot_id": lot_id,
            "agent": agent,
            "request": request,
            "response": response,
            "created_at": now,
            **fields,
        }
        pipe = r.pipeline()
        pipe.set(key("agent_call", call_id), json.dumps(rec, default=str))
        pipe.zadd(key("agent_call", "run", run_id), {str(call_id): call_id})
        pipe.zadd(key("agent_call", "by_time"), {str(call_id): now})
        pipe.execute()
        return call_id

    def _rows_for_run(self, run_id: str) -> list[dict[str, Any]]:
        r = get_redis()
        ids = r.zrange(key("agent_call", "run", run_id), 0, -1)
        if not ids:
            return []
        raws = r.mget([key("agent_call", i) for i in ids])
        return [json.loads(x) for x in raws if x]

    def list_for_run(self, run_id: str, *, with_response: bool = False) -> list[dict[str, Any]]:
        cols = _FULL if with_response else _LIGHT
        return [_row_out(rec, cols) for rec in self._rows_for_run(run_id)]

    def prior_lot_calls(self, run_id: str) -> list[dict[str, Any]]:
        """Rows (lot_id, agent, request, response) for lot-level calls that did not error, oldest first."""
        return [
            {k: rec.get(k) for k in ("lot_id", "agent", "request", "response")}
            for rec in self._rows_for_run(run_id)
            if rec.get("lot_id") is not None and rec.get("status") != "error"
        ]

    def first_inventory_source(self, run_id: str) -> str | None:
        for rec in self._rows_for_run(run_id):
            if rec.get("agent") == "inventory":
                req = rec.get("request")
                src = req.get("source") if isinstance(req, dict) else None
                return str(src) if src else None
        return None

    def stats(self, hours: int) -> dict[str, Any]:
        """Per-agent aggregates over the last ``hours`` (same columns as the ops dashboard query) and total cost."""
        r = get_redis()
        since = time.time() - hours * 3600
        ids = r.zrangebyscore(key("agent_call", "by_time"), since, "+inf")
        recs = [json.loads(x) for x in (r.mget([key("agent_call", i) for i in ids]) if ids else []) if x]
        by_agent: dict[str, list[dict[str, Any]]] = {}
        for rec in recs:
            by_agent.setdefault(str(rec.get("agent")), []).append(rec)
        agents = []
        for name in sorted(by_agent):
            rows = by_agent[name]
            durs = sorted(float(x.get("duration_ms") or 0) for x in rows)
            agents.append(
                {
                    "agent": name,
                    "calls": len(rows),
                    "errors": sum(1 for x in rows if x.get("status") in ("error", "failed")),
                    "avg_ms": round(sum(durs) / len(durs)),
                    "p95_ms": _percentile(durs, 0.95),
                    "llm_calls": sum(int(x.get("llm_calls") or 0) for x in rows),
                    "input_tokens": sum(int(x.get("input_tokens") or 0) for x in rows),
                    "output_tokens": sum(int(x.get("output_tokens") or 0) for x in rows),
                    "cost_usd": sum(float(x.get("cost_usd") or 0) for x in rows),
                }
            )
        return {"agents": agents, "total_cost_usd": sum(a["cost_usd"] for a in agents)}


def _percentile(sorted_values: list[float], q: float) -> float:
    """Linear-interpolated percentile, equal to Postgres PERCENTILE_CONT."""
    if not sorted_values:
        return 0.0
    pos = (len(sorted_values) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)
