"""Persistence and lifecycle for generated documents (``scm.documents``, migration 052).

* ``save_document`` is idempotent on the facts: when the latest live version was built from identical facts
  and the same template version, it is returned unchanged; otherwise a new version is stored and older
  drafts are marked ``superseded``.
* A document with blocking issues can be stored for review but never approved.
* Every state change emits a ``document.*`` domain event in the same transaction.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from psycopg.rows import dict_row

from src.agents.documents.common import Check, blocking_count
from src.data.backend import is_hybrid
from src.platform.db import connection, fetch_all, fetch_one, to_jsonable
from src.platform.errors import AppError, ErrorCode
from src.platform.events import emit_event

_META_COLUMNS = (
    "document_id, doc_type, entity_type, entity_id, order_id, version, status, title, file_name, mime_type, "
    "content_sha256, facts_sha256, checks, blocking_issues, template_version, created_by, created_at, updated_at, "
    "reviewed_by, reviewed_at, review_note, issued_at"
)


def _row(row: dict[str, Any] | None) -> dict[str, Any]:
    if row is None:  # the row was written or locked in this same transaction
        raise AppError(ErrorCode.INTERNAL_ERROR, "Document row vanished inside its own transaction.")
    return dict(row)


_META_FIELDS = tuple(c.strip() for c in _META_COLUMNS.split(","))


def _doc_out(rec: dict[str, Any], with_facts: bool = False) -> dict[str, Any]:
    """Document metadata as the API shows it (no content bytes); epoch times become ISO strings."""
    from datetime import UTC, datetime

    out = {f: rec.get(f) for f in _META_FIELDS}
    if with_facts:
        out["facts"] = rec.get("facts")
    for f in ("created_at", "updated_at", "reviewed_at", "issued_at"):
        if out.get(f) is not None:
            out[f] = datetime.fromtimestamp(float(out[f]), UTC).isoformat()
    return out


def _docs() -> Any:
    from src.data.factory import get_doc_store

    return get_doc_store("documents")


def _save_document_redis(*, doc_type: str, entity_type: str, entity_id: str, order_id: str | None, title: str,
                         file_name: str, mime_type: str, content: bytes, facts: dict[str, Any], checks: list[Check],
                         template_version: str, actor: str) -> dict[str, Any]:
    import base64

    from src.data.redis_lock import named_lock

    f_hash = facts_hash(facts)
    store = _docs()
    with named_lock(f"doc:{doc_type}:{entity_id}", wait_s=30):  # serialise generators for the same entity
        same = [d for d in store.by_index("entity_id", entity_id) if d["doc_type"] == doc_type]
        latest = max(same, key=lambda d: d["version"]) if same else None
        if (latest and latest["facts_sha256"] == f_hash and latest["template_version"] == template_version
                and latest["status"] not in ("rejected", "superseded")):
            return _doc_out(latest) | {"reused": True}
        version = (latest["version"] + 1) if latest else 1
        document_id = f"DOC-{uuid.uuid4().hex[:12].upper()}"
        blocking = blocking_count(checks)
        for d in same:
            if d["status"] == "draft":
                store.update(d["document_id"], status="superseded")
        store.put(document_id, {
            "document_id": document_id, "doc_type": doc_type, "entity_type": entity_type, "entity_id": entity_id,
            "order_id": order_id, "version": version, "status": "draft", "title": title, "file_name": file_name,
            "mime_type": mime_type, "content_b64": base64.b64encode(content).decode("ascii"),
            "content_sha256": hashlib.sha256(content).hexdigest(), "facts": to_jsonable(facts), "facts_sha256": f_hash,
            "checks": [c.to_dict() for c in checks], "blocking_issues": blocking, "template_version": template_version,
            "created_by": actor, "reviewed_by": None, "reviewed_at": None, "review_note": None, "issued_at": None})
        emit_event(None, event_type="document.created", entity_type="document", entity_id=document_id, order_id=order_id,
                   payload={"doc_type": doc_type, "entity_id": entity_id, "version": version, "blocking_issues": blocking},
                   actor=actor)
        return _doc_out(store.get(document_id)) | {"reused": False}  # type: ignore[arg-type]


def _transition_redis(document_id: str, *, to: str, allowed_from: tuple[str, ...], actor: str, note: str | None) -> dict[str, Any]:
    import time

    from src.data.redis_lock import named_lock

    store = _docs()
    with named_lock(f"docstate:{document_id}", wait_s=30):
        doc = store.get(document_id)
        if not doc:
            raise AppError(ErrorCode.NOT_FOUND, f"Document '{document_id}' not found.")
        if doc["status"] == to:
            return _doc_out(doc)
        if doc["status"] not in allowed_from:
            raise AppError(ErrorCode.INVALID_STATE, f"Document is '{doc['status']}' and cannot become '{to}'.",
                           details={"document_id": document_id})
        if to == "approved" and doc["blocking_issues"] > 0:
            raise AppError(ErrorCode.INVALID_STATE, "Document has blocking issues; fix the data and regenerate it.",
                           details={"document_id": document_id, "checks": doc["checks"]})
        changes: dict[str, Any] = {"status": to}
        if to == "issued":
            changes["issued_at"] = time.time()
        else:
            changes.update(reviewed_by=actor, reviewed_at=time.time(), review_note=note)
        out = store.update(document_id, **changes)
    emit_event(None, event_type=f"document.{to}", entity_type="document", entity_id=document_id, order_id=doc["order_id"],
               payload={"doc_type": doc["doc_type"], "entity_id": doc["entity_id"], "version": doc["version"], "note": note},
               actor=actor)
    return _doc_out(out)  # type: ignore[arg-type]


def facts_hash(facts: dict[str, Any]) -> str:
    canonical = json.dumps(to_jsonable(facts), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def save_document(
    *,
    doc_type: str,
    entity_type: str,
    entity_id: str,
    order_id: str | None,
    title: str,
    file_name: str,
    mime_type: str,
    content: bytes,
    facts: dict[str, Any],
    checks: list[Check],
    template_version: str,
    actor: str = "agent:documents",
) -> dict[str, Any]:
    """Store a new version unless the latest live one was built from the same facts. Returns its metadata."""
    if is_hybrid():
        return _save_document_redis(doc_type=doc_type, entity_type=entity_type, entity_id=entity_id, order_id=order_id,
                                    title=title, file_name=file_name, mime_type=mime_type, content=content, facts=facts,
                                    checks=checks, template_version=template_version, actor=actor)
    f_hash = facts_hash(facts)
    with connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        # Serialise generators for the same entity so two workers cannot both create version N+1.
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s));", (f"doc:{doc_type}:{entity_id}",))
        cur.execute(
            f"SELECT {_META_COLUMNS} FROM scm.documents WHERE doc_type = %s AND entity_id = %s "
            "ORDER BY version DESC LIMIT 1;",
            (doc_type, entity_id),
        )
        latest = cur.fetchone()
        if (
            latest
            and latest["facts_sha256"] == f_hash
            and latest["template_version"] == template_version
            and latest["status"] not in ("rejected", "superseded")
        ):
            return to_jsonable(dict(latest)) | {"reused": True}
        version = (latest["version"] + 1) if latest else 1
        document_id = f"DOC-{uuid.uuid4().hex[:12].upper()}"
        blocking = blocking_count(checks)
        cur.execute(
            "UPDATE scm.documents SET status = 'superseded', updated_at = now() "
            "WHERE doc_type = %s AND entity_id = %s AND status = 'draft';",
            (doc_type, entity_id),
        )
        cur.execute(
            """
            INSERT INTO scm.documents (
                document_id, doc_type, entity_type, entity_id, order_id, version, title, file_name, mime_type,
                content, content_sha256, facts, facts_sha256, checks, blocking_issues, template_version, created_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s, %s, %s);
            """,
            (
                document_id, doc_type, entity_type, entity_id, order_id, version, title, file_name, mime_type,
                content, hashlib.sha256(content).hexdigest(), json.dumps(to_jsonable(facts), default=str), f_hash,
                json.dumps([c.to_dict() for c in checks]), blocking, template_version, actor,
            ),
        )
        emit_event(cur, event_type="document.created", entity_type="document", entity_id=document_id,
                   order_id=order_id, payload={"doc_type": doc_type, "entity_id": entity_id, "version": version,
                                               "blocking_issues": blocking}, actor=actor)
        cur.execute(f"SELECT {_META_COLUMNS} FROM scm.documents WHERE document_id = %s;", (document_id,))
        return to_jsonable(_row(cur.fetchone())) | {"reused": False}


def get_document(document_id: str, *, with_facts: bool = False) -> dict[str, Any]:
    if is_hybrid():
        rec = _docs().get(document_id)
        if not rec:
            raise AppError(ErrorCode.NOT_FOUND, f"Document '{document_id}' not found.")
        return _doc_out(rec, with_facts)
    cols = _META_COLUMNS + (", facts" if with_facts else "")
    doc = fetch_one(f"SELECT {cols} FROM scm.documents WHERE document_id = %s;", (document_id,))
    if not doc:
        raise AppError(ErrorCode.NOT_FOUND, f"Document '{document_id}' not found.")
    return doc


def get_document_file(document_id: str) -> tuple[bytes, str, str]:
    """Return (content, mime_type, file_name)."""
    if is_hybrid():
        import base64

        rec = _docs().get(document_id)
        if not rec:
            raise AppError(ErrorCode.NOT_FOUND, f"Document '{document_id}' not found.")
        return base64.b64decode(rec["content_b64"]), rec["mime_type"], rec["file_name"]
    with connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT content, mime_type, file_name FROM scm.documents WHERE document_id = %s;", (document_id,))
        row = cur.fetchone()
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, f"Document '{document_id}' not found.")
    return bytes(row["content"]), row["mime_type"], row["file_name"]


def list_documents(
    *, doc_type: str | None = None, status: str | None = None, entity_id: str | None = None,
    order_id: str | None = None, limit: int = 50, offset: int = 0,
) -> list[dict[str, Any]]:
    if is_hybrid():
        wanted = {"doc_type": doc_type, "status": status, "entity_id": entity_id, "order_id": order_id}
        rows = [d for d in _docs().all() if all(v is None or d.get(k) == v for k, v in wanted.items())]
        rows.sort(key=lambda d: (d["created_at"], d["version"]), reverse=True)
        return [_doc_out(d) for d in rows[offset:offset + limit]]
    clauses, params = ["TRUE"], []
    for col, val in (("doc_type", doc_type), ("status", status), ("entity_id", entity_id), ("order_id", order_id)):
        if val:
            clauses.append(f"{col} = %s")
            params.append(val)
    return fetch_all(
        f"SELECT {_META_COLUMNS} FROM scm.documents WHERE {' AND '.join(clauses)} "
        "ORDER BY created_at DESC, version DESC LIMIT %s OFFSET %s;",
        [*params, limit, offset],
    )


def _transition(document_id: str, *, to: str, allowed_from: tuple[str, ...], actor: str, note: str | None) -> dict[str, Any]:
    if is_hybrid():
        return _transition_redis(document_id, to=to, allowed_from=allowed_from, actor=actor, note=note)
    with connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute(f"SELECT {_META_COLUMNS} FROM scm.documents WHERE document_id = %s FOR UPDATE;", (document_id,))
        doc = cur.fetchone()
        if not doc:
            raise AppError(ErrorCode.NOT_FOUND, f"Document '{document_id}' not found.")
        if doc["status"] == to:
            return to_jsonable(dict(doc))
        if doc["status"] not in allowed_from:
            raise AppError(ErrorCode.INVALID_STATE, f"Document is '{doc['status']}' and cannot become '{to}'.",
                           details={"document_id": document_id})
        if to == "approved" and doc["blocking_issues"] > 0:
            raise AppError(ErrorCode.INVALID_STATE, "Document has blocking issues; fix the data and regenerate it.",
                           details={"document_id": document_id, "checks": doc["checks"]})
        if to == "issued":
            cur.execute("UPDATE scm.documents SET status = 'issued', issued_at = now(), updated_at = now() "
                        "WHERE document_id = %s;", (document_id,))
        else:
            cur.execute("UPDATE scm.documents SET status = %s, reviewed_by = %s, reviewed_at = now(), review_note = %s, "
                        "updated_at = now() WHERE document_id = %s;", (to, actor, note, document_id))
        emit_event(cur, event_type=f"document.{to}", entity_type="document", entity_id=document_id,
                   order_id=doc["order_id"], payload={"doc_type": doc["doc_type"], "entity_id": doc["entity_id"],
                                                      "version": doc["version"], "note": note}, actor=actor)
        cur.execute(f"SELECT {_META_COLUMNS} FROM scm.documents WHERE document_id = %s;", (document_id,))
        return to_jsonable(_row(cur.fetchone()))


def approve_document(document_id: str, *, actor: str, note: str | None = None) -> dict[str, Any]:
    return _transition(document_id, to="approved", allowed_from=("draft",), actor=actor, note=note)


def reject_document(document_id: str, *, actor: str, reason: str) -> dict[str, Any]:
    return _transition(document_id, to="rejected", allowed_from=("draft", "approved"), actor=actor, note=reason)


def mark_issued(document_id: str, *, actor: str) -> dict[str, Any]:
    return _transition(document_id, to="issued", allowed_from=("approved",), actor=actor, note=None)
