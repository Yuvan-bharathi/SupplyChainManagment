"""Human feedback capture and reuse: the agents' learning loop.

Every human decision on agent output (approve/reject, field correction, reclassification, date override,
alias mapping, draft edit) is stored as an ``(agent_value, human_value)`` pair in ``scm.agent_feedback``.

It is reused three ways:
1. :func:`few_shot_examples` - recent human corrections retrieved by similarity for prompt few-shot context.
2. :func:`disagreement_report` - where agents and humans disagree most (drives prompt/policy fixes).
3. :func:`calibration_report` - acceptance rate per confidence bucket (are confidence thresholds honest?).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Literal

from psycopg.rows import dict_row

from src.config import get_settings
from src.platform.db import connection, fetch_all, to_jsonable
from src.platform.events import emit_event

FeedbackType = Literal[
    "field_correction",
    "reclassification",
    "proposal_decision",
    "date_override",
    "alias_mapping",
    "draft_edit",
    "quote_edit",
    "rating",
]


@dataclass(frozen=True)
class FeedbackRecord:
    agent: str
    feedback_type: FeedbackType
    entity_type: str
    entity_id: str
    actor: str
    order_id: str | None = None
    field_name: str | None = None
    agent_value: Any = None
    human_value: Any = None
    agreed: bool | None = None
    reason: str | None = None
    agent_confidence: float | None = None
    context: dict[str, Any] | None = None


def record_feedback(rec: FeedbackRecord, cur: Any | None = None) -> int:
    """Persist one feedback row (optionally inside the caller's transaction). Returns feedback_id."""
    agreed = rec.agreed
    if agreed is None and rec.agent_value is not None and rec.human_value is not None:
        agreed = to_jsonable(rec.agent_value) == to_jsonable(rec.human_value)
    params = (
        rec.agent,
        rec.feedback_type,
        rec.entity_type,
        rec.entity_id,
        rec.order_id,
        rec.field_name,
        json.dumps(to_jsonable(rec.agent_value), default=str) if rec.agent_value is not None else None,
        json.dumps(to_jsonable(rec.human_value), default=str) if rec.human_value is not None else None,
        agreed,
        rec.reason,
        rec.agent_confidence,
        get_settings().prompt_policy_version,
        json.dumps(to_jsonable(rec.context or {}), default=str),
        rec.actor,
    )
    sql = """
        INSERT INTO scm.agent_feedback (
            agent, feedback_type, entity_type, entity_id, order_id, field_name, agent_value, human_value,
            agreed, reason, agent_confidence, policy_version, context, actor
        ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s::jsonb, %s)
        RETURNING feedback_id;
    """

    def _write(c: Any) -> int:
        c.execute(sql, params)
        fid = int(c.fetchone()[0])
        emit_event(
            c,
            event_type="feedback.recorded",
            entity_type=rec.entity_type,
            entity_id=rec.entity_id,
            order_id=rec.order_id,
            payload={"feedback_id": fid, "agent": rec.agent, "type": rec.feedback_type, "agreed": agreed},
            actor=rec.actor,
        )
        return fid

    if cur is not None:
        return _write(cur)
    with connection() as conn, conn.transaction(), conn.cursor() as c:
        return _write(c)


_WORD = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def similarity(a: str, b: str) -> float:
    """Blend of token Jaccard and character ratio; cheap, deterministic, no embedding service needed."""
    if not a or not b:
        return 0.0
    ta, tb = _tokens(a), _tokens(b)
    jacc = len(ta & tb) / len(ta | tb) if (ta or tb) else 0.0
    return 0.6 * jacc + 0.4 * SequenceMatcher(None, a.lower()[:2000], b.lower()[:2000]).ratio()


def rank_examples(query: str, candidates: list[dict[str, Any]], k: int) -> list[dict[str, Any]]:
    scored = []
    for c in candidates:
        ctx = c.get("context") or {}
        text = str(ctx.get("input_text") or ctx.get("summary") or "")
        scored.append((similarity(query, text), c))
    scored.sort(key=lambda t: t[0], reverse=True)
    return [c for s, c in scored[:k] if s > 0.15]


def few_shot_examples(agent: str, query_text: str, *, k: int = 3, pool: int = 200) -> list[dict[str, Any]]:
    """Return up to ``k`` past human corrections most similar to ``query_text`` (disagreements only)."""
    rows = fetch_all(
        """
        SELECT feedback_type, field_name, agent_value, human_value, reason, context
        FROM scm.agent_feedback
        WHERE agent = %s AND agreed IS FALSE AND context ? 'input_text'
        ORDER BY created_at DESC
        LIMIT %s;
        """,
        (agent, pool),
    )
    return rank_examples(query_text, rows, k)


def format_few_shot_block(examples: list[dict[str, Any]]) -> str:
    """Render examples as a compact prompt section (inputs truncated; values only, no PII expansion)."""
    if not examples:
        return ""
    parts = ["## Past human corrections (follow these precedents)"]
    for i, ex in enumerate(examples, 1):
        ctx = ex.get("context") or {}
        snippet = str(ctx.get("input_text") or "")[:400].replace("\n", " ")
        parts.append(
            f"{i}. Input: \"{snippet}\"\n   Field: {ex.get('field_name') or ex.get('feedback_type')} | "
            f"agent said: {json.dumps(ex.get('agent_value'))} | correct: {json.dumps(ex.get('human_value'))}"
            + (f" | why: {ex.get('reason')}" if ex.get("reason") else "")
        )
    return "\n".join(parts)


def disagreement_report(days: int = 30) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT agent, feedback_type, COALESCE(field_name, '-') AS field_name,
               COUNT(*) AS total,
               COUNT(*) FILTER (WHERE agreed IS FALSE) AS disagreements,
               ROUND(100.0 * COUNT(*) FILTER (WHERE agreed IS FALSE) / NULLIF(COUNT(*), 0), 1) AS disagreement_pct
        FROM scm.agent_feedback
        WHERE created_at >= now() - make_interval(days => %s)
        GROUP BY 1, 2, 3
        ORDER BY disagreements DESC, total DESC;
        """,
        (days,),
    )


def calibration_report(agent: str, days: int = 90) -> list[dict[str, Any]]:
    """Acceptance rate per agent-confidence decile. Well-calibrated agents show rising acceptance."""
    with connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT width_bucket(agent_confidence, 0, 1.0000001, 10) AS bucket,
                   COUNT(*) AS n,
                   ROUND(AVG(CASE WHEN agreed THEN 1.0 ELSE 0.0 END), 3) AS acceptance_rate
            FROM scm.agent_feedback
            WHERE agent = %s AND agent_confidence IS NOT NULL AND agreed IS NOT NULL
              AND created_at >= now() - make_interval(days => %s)
            GROUP BY 1 ORDER BY 1;
            """,
            (agent, days),
        )
        return [
            {
                "confidence_range": [round((int(r["bucket"]) - 1) / 10, 1), round(int(r["bucket"]) / 10, 1)],
                "n": int(r["n"]),
                "acceptance_rate": float(r["acceptance_rate"]),
            }
            for r in cur.fetchall()
        ]
