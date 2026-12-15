"""Redis store for delivery-date proposals (replaces ``scm.order_date_proposals`` and its domain-event trigger).

Reproduced behaviour:
- at most one non-superseded proposal per orchestration run (the partial unique index): ``dp:run:<run_id>`` holds the active id;
- a new proposal emits ``date.proposed``; every status change emits ``date.<status>`` (trigger ``trg_date_proposal_domain_event``);
- superseding closes the order's ``ready_for_review`` / ``needs_planner_attention`` / ``provisional`` proposals.
Rows keep the old column names; dates are ISO strings, ``created_at`` / ``updated_at`` / ``decided_at`` are aware datetimes.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any

from src.data.redis_client import get_redis, key
from src.platform.db import to_jsonable

OPEN_STATUSES = ("ready_for_review", "needs_planner_attention", "provisional")


def _row(rec: dict[str, Any]) -> dict[str, Any]:
    out = dict(rec)
    for f in ("created_at", "updated_at", "decided_at"):
        if out.get(f) is not None:
            out[f] = datetime.fromtimestamp(float(out[f]), UTC)
    return out


class RedisDateProposalStore:
    def _load(self, ids: list[str]) -> list[dict[str, Any]]:
        r = get_redis()
        return [json.loads(x) for x in (r.mget([key("dp", "rec", i) for i in ids]) if ids else []) if x]

    def _save(self, rec: dict[str, Any]) -> None:
        r = get_redis()
        pipe = r.pipeline()
        pipe.set(key("dp", "rec", rec["proposal_id"]), json.dumps(rec, default=str))
        pipe.sadd(key("dp", "order", rec["order_id"]), rec["proposal_id"])
        pipe.execute()

    def _emit(self, event_type: str, rec: dict[str, Any], payload: dict[str, Any], actor: str = "system") -> None:
        from src.data.factory import get_domain_events

        get_domain_events().emit(event_type=event_type, entity_type="date_proposal", entity_id=rec["proposal_id"],
                                 order_id=rec["order_id"], payload=payload, actor=actor)

    # ---------------------------------------------------------------- reads
    def get(self, proposal_id: str) -> dict[str, Any] | None:
        recs = self._load([proposal_id])
        return _row(recs[0]) if recs else None

    def active_for_run(self, run_id: str) -> dict[str, Any] | None:
        pid = get_redis().get(key("dp", "run", run_id))
        rec = self.get(pid) if pid else None
        return rec if rec and rec["status"] != "superseded" else None

    def for_order(self, order_id: str) -> list[dict[str, Any]]:
        ids = list(get_redis().smembers(key("dp", "order", order_id)))
        return [_row(x) for x in sorted(self._load(ids), key=lambda x: x["created_at"], reverse=True)]

    def latest_for_order(self, order_id: str) -> dict[str, Any] | None:
        """Non-superseded first, then most recently updated (the ``ORDER BY CASE WHEN superseded`` query)."""
        rows = sorted(self.for_order(order_id), key=lambda x: (x["status"] == "superseded", -x["updated_at"].timestamp()))
        return rows[0] if rows else None

    def confirmable_for_order(self, order_id: str) -> dict[str, Any] | None:
        rows = [x for x in self.for_order(order_id) if x["status"] in OPEN_STATUSES]
        return rows[0] if rows else None  # for_order is newest first

    def recent(self, limit: int = 50, statuses: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
        r = get_redis()
        ids: set[str] = set()
        for oid in r.scan_iter(match=key("dp", "order", "*")):
            ids |= set(r.smembers(oid))
        rows = [_row(x) for x in self._load(sorted(ids))]
        if statuses:
            rows = [x for x in rows if x["status"] in statuses]
        return sorted(rows, key=lambda x: x["updated_at"], reverse=True)[:limit]

    # ---------------------------------------------------------------- writes
    def create(self, rec: dict[str, Any]) -> dict[str, Any] | None:
        """Insert a proposal for ``rec['run_id']``; returns the existing active proposal instead if the run already has one."""
        r = get_redis()
        run_id = rec.get("run_id")
        if run_id:
            existing = self.active_for_run(run_id)
            if existing:
                return existing
        self.supersede_for_order(rec["order_id"], reason="superseded_by_new_proposal")
        now = time.time()
        row = {**to_jsonable(rec), "created_at": now, "updated_at": now, "decided_by": None, "decided_at": None,
               "decision_note": None, "override_delivery_date": None, "override_reason": None}
        self._save(row)
        if run_id:
            r.set(key("dp", "run", run_id), row["proposal_id"])
        self._emit("date.proposed", row, {
            "status": row["status"], "complete_delivery_date": row.get("complete_delivery_date"),
            "first_delivery_date": row.get("first_delivery_date"), "meets_request": row.get("meets_request"),
            "days_late": row.get("days_late"), "confidence": row.get("confidence"), "critical_stage": row.get("critical_stage")})
        if run_id:
            from src.data.factory import get_run_store

            get_run_store().set_date_proposal(run_id, row["proposal_id"])
        return None

    def set_status(self, proposal_id: str, status: str, *, decided_by: str | None = None, note: str | None = None,
                   **extra: Any) -> dict[str, Any] | None:
        recs = self._load([proposal_id])
        if not recs:
            return None
        rec = recs[0]
        changed = rec["status"] != status
        now = time.time()
        rec.update(status=status, updated_at=now, **to_jsonable(extra))
        if decided_by is not None:
            rec.update(decided_by=decided_by, decided_at=now)
        if note is not None:
            rec["decision_note"] = note
        self._save(rec)
        if status == "superseded":
            r = get_redis()
            if rec.get("run_id") and r.get(key("dp", "run", rec["run_id"])) == proposal_id:
                r.delete(key("dp", "run", rec["run_id"]))
        if changed:
            self._emit(f"date.{status}", rec, {"status": status, "decided_by": rec.get("decided_by"),
                                              "complete_delivery_date": rec.get("complete_delivery_date")},
                       actor=rec.get("decided_by") or "system")
        return _row(rec)

    def supersede_for_order(self, order_id: str, reason: str = "superseded_by_rerun") -> int:
        n = 0
        for rec in self.for_order(order_id):
            if rec["status"] in OPEN_STATUSES:
                note = rec.get("decision_note") or reason
                self.set_status(rec["proposal_id"], "superseded", note=note)
                n += 1
        return n
