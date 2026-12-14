"""LangGraph-backed deterministic Order Orchestrator state machine.

Workflow states:
  received -> inventory_check -> (awaiting_planner_approval ->) inventory_resolved -> pending_other_agents
Downstream agents (procurement_rfq, production_planning, transport) are invoked through the
registry (``src.orchestrator.registry``); production planning is pluggable via ``PLANNING_PROVIDER``
(dummy | finite_capacity). Every agent call is recorded in ``scm.agent_calls`` with duration,
status, LLM call count, token usage, cost and prompt policy version (requires migration 050).
State transitions are published to UI consumers as ``order.<state>`` domain events by DB trigger.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from psycopg.rows import dict_row

from src.agents.transport.agent import _load_order_destination_fallback
from src.config import get_settings
from src.data.backend import is_hybrid
from src.data.factory import get_agent_call_repo, get_run_store
from src.db.resilience import run_with_operror_retry
from src.engine.calendar_utils import (
    DEFAULT_DATE_PARAMETERS,
    add_working_days,
    load_date_parameters,
    next_working_day,
)
from src.engine.inventory_engine import current_plant_date, parse_date, subtract_working_days
from src.engine.plant_resolver import resolve_plant
from src.logging_setup import setup_logger
from src.mcp_servers.inventory_server import get_inv_connection, reset_inv_pool
from src.orchestrator.date_proposal import (
    build_and_persist_order_date_proposal,
    load_item_requested_dates,
)
from src.orchestrator.progress import emit_progress, notify_pg_progress
from src.orchestrator.registry import invoke_registered_agent
from src.platform.llm import current_usage

logger = setup_logger("order_orchestrator")


class OrchestrationState(TypedDict, total=False):
    run_id: str
    order_id: str
    event_id: int | None
    event_type: str
    source: str
    plant_id: str | None
    plant_source: str | None
    request_plant_id: str | None
    dedupe_key: str
    trigger: str
    as_of: str | None
    no_llm: bool
    force: bool
    state: str
    failed_stage: str | None
    date_proposal_id: str | None
    date_proposal: dict[str, Any] | None
    inventory_result: dict[str, Any] | None
    pending_agents: list[str]
    pending_proposal_ids: list[str]
    skipped_steps: list[str]
    summary: str
    last_error: str | None


def _derive_pending_agents(
    inventory_result: dict[str, Any],
    *,
    include_waiting_lots: bool = True,
) -> list[str]:
    """Derive unique ordered downstream agents from lots[] (or legacy handoffs fallback)."""
    lots = inventory_result.get("lots") or []
    agents: list[str] = []
    if lots:
        seen: set[str] = set()
        for lot in lots:
            if not include_waiting_lots and lot.get("status") == "pending_planner_approval":
                continue
            if float(lot.get("qty") or 0) <= 0:
                continue
            for ag in lot.get("next_agents") or []:
                ag_str = str(ag).strip()
                if ag_str and ag_str not in seen:
                    seen.add(ag_str)
                    agents.append(ag_str)
        return agents

    handoffs = inventory_result.get("handoffs") or {}
    if handoffs.get("rfq"):
        agents.append("rfq")
    if handoffs.get("production_planning"):
        agents.append("production_planning")
    # Fix legacy FG == 0 bug: manufacturing / RFQ orders still require downstream transport
    if handoffs.get("logistics") or handoffs.get("production_planning") or handoffs.get("rfq"):
        agents.append("transport")
    return agents


def _extract_pending_proposals(inventory_result: dict[str, Any], extra_proposals: list[str] | None = None) -> list[str]:
    pids: list[str] = []
    for rec in inventory_result.get("pending_reallocations") or []:
        pid = rec.get("proposal_id")
        if pid and str(pid) not in pids:
            pids.append(str(pid))
    for pid in extra_proposals or []:
        if pid and str(pid) not in pids:
            pids.append(str(pid))
    return pids


def _build_plain_summary(state: OrchestrationState, no_llm: bool = True) -> str:
    inv = state.get("inventory_result") or {}
    oid = state.get("order_id", "")
    route = inv.get("overall_route", "unknown")
    plant = inv.get("plant_id") or state.get("plant_id") or "P01"
    pending_props = state.get("pending_proposal_ids") or []
    pending_agents = state.get("pending_agents") or []

    if state.get("state") == "awaiting_planner_approval":
        return (
            f"Order {oid} (plant {plant}) paused awaiting planner approval on proposal(s) "
            f"{', '.join(pending_props) if pending_props else 'pending'} (route={route})."
        )

    downstream_txt = ", ".join(pending_agents) if pending_agents else "none"
    base = (
        f"Order {oid} evaluated at plant {plant} with inventory route '{route}'. "
        f"Pending downstream placeholder agents: {downstream_txt}."
    )
    if no_llm:
        return base

    try:
        from langchain_core.messages import HumanMessage

        from src.agent.domo_llm import DomoChatModel
        from src.config import get_settings

        settings = get_settings()
        if not settings.domo_developer_token.get_secret_value():
            return base
        client = DomoChatModel(
            domo_instance=settings.domo_instance,
            domo_developer_token=settings.domo_developer_token,
            domo_model_id=settings.domo_model_id or None,
            temperature=0.0,
        )
        prompt = (
            "Write 1-2 plain factual sentences summarizing this order orchestration state without inventing any numbers or dates. "
            f"Order={oid}, Plant={plant}, Route={route}, DownstreamPending={downstream_txt}, Proposals={pending_props}."
        )
        reply = client.invoke([HumanMessage(content=prompt)])
        txt = str(getattr(reply, "content", reply) or "").strip()
        if txt and len(txt) <= 400:
            return txt
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"Optional orchestrator LLM summary skipped ({exc}); using deterministic summary.")
    return base


def _upsert_orchestration_run(state: OrchestrationState) -> None:
    if is_hybrid():  # Redis run store (also upserts the lots and emits the order.<state> domain event)
        get_run_store().upsert(dict(state))
        notify_pg_progress(
            None,
            emit_progress(
                event="run_state", order_id=str(state["order_id"]), run_id=str(state["run_id"]),
                stage=str(state.get("failed_stage") or state["state"]), status=str(state["state"]),
                message=state.get("summary"), meta={"plant_id": state.get("plant_id")},
            ),
        )
        return

    def _op() -> None:
        with get_inv_connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO scm.order_orchestration_runs (
                    run_id, order_id, event_id, plant_id, plant_source, state,
                    failed_stage, date_proposal_id,
                    inventory_result, pending_agents, pending_proposal_ids,
                    skipped_steps, summary, last_error, created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, %s, %s, now(), now())
                ON CONFLICT (run_id) DO UPDATE
                SET plant_id = COALESCE(EXCLUDED.plant_id, scm.order_orchestration_runs.plant_id),
                    plant_source = COALESCE(EXCLUDED.plant_source, scm.order_orchestration_runs.plant_source),
                    state = EXCLUDED.state,
                    failed_stage = EXCLUDED.failed_stage,
                    date_proposal_id = COALESCE(EXCLUDED.date_proposal_id, scm.order_orchestration_runs.date_proposal_id),
                    inventory_result = COALESCE(EXCLUDED.inventory_result, scm.order_orchestration_runs.inventory_result),
                    pending_agents = EXCLUDED.pending_agents,
                    pending_proposal_ids = EXCLUDED.pending_proposal_ids,
                    skipped_steps = EXCLUDED.skipped_steps,
                    summary = COALESCE(EXCLUDED.summary, scm.order_orchestration_runs.summary),
                    last_error = EXCLUDED.last_error,
                    updated_at = now();
                """,
                (
                    state["run_id"],
                    state["order_id"],
                    state.get("event_id"),
                    state.get("plant_id"),
                    state.get("plant_source"),
                    state["state"],
                    state.get("failed_stage"),
                    state.get("date_proposal_id"),
                    json.dumps(state.get("inventory_result"), default=str) if state.get("inventory_result") is not None else None,
                    json.dumps(state.get("pending_agents") or []),
                    json.dumps(state.get("pending_proposal_ids") or []),
                    json.dumps(state.get("skipped_steps") or []),
                    state.get("summary"),
                    state.get("last_error"),
                ),
            )
            inv_res = state.get("inventory_result") or {}
            for lot in inv_res.get("lots") or []:
                cur.execute(
                    """
                    INSERT INTO scm.inventory_lots (
                        lot_id, run_id, order_id, order_item_id, product_id, qty,
                        source, status, fg_origin_warehouse_id, bom_id,
                        reserved_refs, donor_orders, proposal_id, shortfalls, next_agents, flags,
                        created_at, updated_at
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s::jsonb, %s::jsonb, %s, %s::jsonb, %s::jsonb, %s::jsonb,
                        now(), now()
                    )
                    ON CONFLICT (lot_id) DO UPDATE
                    SET run_id = EXCLUDED.run_id,
                        qty = EXCLUDED.qty,
                        status = EXCLUDED.status,
                        fg_origin_warehouse_id = EXCLUDED.fg_origin_warehouse_id,
                        bom_id = EXCLUDED.bom_id,
                        reserved_refs = EXCLUDED.reserved_refs,
                        donor_orders = EXCLUDED.donor_orders,
                        proposal_id = EXCLUDED.proposal_id,
                        shortfalls = EXCLUDED.shortfalls,
                        next_agents = EXCLUDED.next_agents,
                        flags = EXCLUDED.flags,
                        updated_at = now();
                    """,
                    (
                        lot["lot_id"],
                        state["run_id"],
                        state["order_id"],
                        lot["order_item_id"],
                        lot["product_id"],
                        float(lot["qty"]),
                        lot["source"],
                        lot["status"],
                        lot.get("fg_origin_warehouse_id"),
                        lot.get("bom_id"),
                        json.dumps(lot.get("reserved_refs") or []),
                        json.dumps(lot.get("donor_orders") or []),
                        lot.get("proposal_id"),
                        json.dumps(lot.get("shortfalls") or []),
                        json.dumps(lot.get("next_agents") or []),
                        json.dumps(lot.get("flags") or []),
                    ),
                )
            ev_payload = emit_progress(
                event="run_state",
                order_id=str(state["order_id"]),
                run_id=str(state["run_id"]),
                stage=str(state.get("failed_stage") or state["state"]),
                status=str(state["state"]),
                message=state.get("summary"),
                meta={"plant_id": state.get("plant_id")},
            )
            notify_pg_progress(cur, ev_payload)

    run_with_operror_retry(_op, op_name=f"upsert_run:{state['run_id']}", reset_fn=reset_inv_pool)


def _record_agent_call(
    run_id: str,
    agent: str,
    request_payload: dict[str, Any],
    response_payload: dict[str, Any] | None,
    status_val: str,
    duration_ms: int,
    error: str | None = None,
    lot_id: str | None = None,
) -> None:
    req_json = json.dumps(request_payload, default=str)
    resp_json = json.dumps(response_payload, default=str) if response_payload is not None else None
    usage = current_usage()
    usage_d = usage.as_dict() if usage is not None else {}
    _settings = get_settings()

    if is_hybrid():  # Redis agent-call log + Redis pub/sub bell; no Postgres connection
        get_agent_call_repo().record_call(
            run_id=run_id,
            agent=agent,
            request=request_payload,
            response=response_payload,
            status=status_val,
            duration_ms=duration_ms,
            error=error,
            lot_id=lot_id,
            usage=usage_d,
            policy_version=_settings.prompt_policy_version,
        )
        _oid = str(request_payload.get("order_id") or "") if isinstance(request_payload, dict) else None
        notify_pg_progress(
            None,
            emit_progress(
                event="stage_failed" if status_val in ("error", "failed") else "stage_completed",
                order_id=_oid or None,
                run_id=run_id,
                lot_id=lot_id,
                stage=agent,
                status=status_val,
                duration_ms=duration_ms,
                message=error,
            ),
        )
        return

    def _op() -> None:
        with get_inv_connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO scm.agent_calls (
                    run_id, lot_id, agent, request, response, status, duration_ms, error,
                    llm_calls, input_tokens, output_tokens, cost_usd, model_ids, policy_version
                )
                VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                ON CONFLICT (
                    run_id,
                    agent,
                    COALESCE(lot_id, ''),
                    COALESCE(request->>'request_id', request->'request'->>'request_id', '')
                )
                WHERE COALESCE(request->>'request_id', request->'request'->>'request_id', '') <> ''
                DO UPDATE
                SET response = COALESCE(EXCLUDED.response, scm.agent_calls.response),
                    status = EXCLUDED.status,
                    duration_ms = EXCLUDED.duration_ms,
                    error = EXCLUDED.error,
                    llm_calls = EXCLUDED.llm_calls,
                    input_tokens = EXCLUDED.input_tokens,
                    output_tokens = EXCLUDED.output_tokens,
                    cost_usd = EXCLUDED.cost_usd,
                    model_ids = EXCLUDED.model_ids,
                    policy_version = EXCLUDED.policy_version;
                """,
                (
                    run_id, lot_id, agent, req_json, resp_json, status_val, duration_ms, error,
                    int(usage_d.get("llm_calls") or 0),
                    int(usage_d.get("input_tokens") or 0),
                    int(usage_d.get("output_tokens") or 0),
                    usage_d.get("cost_usd") or 0,
                    json.dumps(usage_d.get("models") or []),
                    _settings.prompt_policy_version,
                ),
            )
            oid_hint = str(request_payload.get("order_id") or "") if isinstance(request_payload, dict) else None
            ev_payload = emit_progress(
                event="stage_failed" if status_val in ("error", "failed") else "stage_completed",
                order_id=oid_hint or None,
                run_id=run_id,
                lot_id=lot_id,
                stage=agent,
                status=status_val,
                duration_ms=duration_ms,
                message=error,
            )
            notify_pg_progress(cur, ev_payload)

    run_with_operror_retry(_op, op_name=f"record_call:{run_id}:{agent}", reset_fn=reset_inv_pool)


def _node_received(state: OrchestrationState) -> OrchestrationState:
    nxt = dict(state)
    nxt["state"] = "received"
    if not nxt.get("plant_id") or not nxt.get("plant_source"):
        if is_hybrid():
            pid, psrc = resolve_plant(
                None, order_id=str(nxt["order_id"]), source=str(nxt.get("source") or "intake"),
                request_plant_id=nxt.get("request_plant_id"))
        else:
            with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
                pid, psrc = resolve_plant(
                    cur,
                    order_id=str(nxt["order_id"]),
                    source=str(nxt.get("source") or "intake"),
                    request_plant_id=nxt.get("request_plant_id"),
                )
        nxt["plant_id"] = pid
        nxt["plant_source"] = psrc
    _upsert_orchestration_run(nxt)  # type: ignore[arg-type]
    return nxt  # type: ignore[return-value]


def _node_inventory_check(state: OrchestrationState) -> OrchestrationState:
    nxt = dict(state)
    nxt["state"] = "inventory_check"
    _upsert_orchestration_run(nxt)  # type: ignore[arg-type]

    req_payload = {
        "request_id": state["dedupe_key"],
        "order_id": state["order_id"],
        "source": "intake" if (state.get("source") or "intake") == "intake" else "dataset",
        "plant_id": state.get("request_plant_id"),
        "trigger": state.get("trigger") or "new_order",
        "as_of": state.get("as_of"),
        "dry_run": False,
        "no_llm": bool(state.get("no_llm", False)),
        "skip_ladder_steps": list(state.get("skipped_steps") or []),
    }
    t0 = time.perf_counter()
    emit_progress(
        event="stage_started",
        order_id=str(state["order_id"]),
        run_id=str(state["run_id"]),
        stage="inventory",
        status="running",
        message="Running 5-step allocation ladder & stock check",
    )
    try:
        inv_res = invoke_registered_agent(
            "inventory",
            {"request": req_payload, "no_llm": bool(state.get("no_llm", False)), "force": bool(state.get("force", False))},
        )
        dur = int((time.perf_counter() - t0) * 1000)
        pending_props = _extract_pending_proposals(inv_res, state.get("pending_proposal_ids"))
        call_status = "pending_approval" if pending_props else "ok"
        _record_agent_call(state["run_id"], "inventory", req_payload, inv_res, call_status, dur)
        nxt["inventory_result"] = inv_res
        nxt["plant_id"] = inv_res.get("plant_id") or state.get("plant_id")
        nxt["plant_source"] = inv_res.get("plant_source") or state.get("plant_source")
        nxt["pending_proposal_ids"] = pending_props
        return nxt  # type: ignore[return-value]
    except Exception as exc:
        dur = int((time.perf_counter() - t0) * 1000)
        _record_agent_call(state["run_id"], "inventory", req_payload, None, "error", dur, error=str(exc)[:1000])
        nxt["state"] = "failed"
        nxt["last_error"] = str(exc)[:1000]
        _upsert_orchestration_run(nxt)  # type: ignore[arg-type]
        raise


def _has_unmapped_product_exception(inv: dict[str, Any]) -> bool:
    for it in inv.get("items") or []:
        if it.get("product_id") == "UNMAPPED":
            return True
        for exc in it.get("exceptions") or []:
            if "product_unmapped" in str(exc):
                return True
    return False


def _route_after_inventory(state: OrchestrationState) -> str:
    inv = state.get("inventory_result") or {}
    if _has_unmapped_product_exception(inv):
        return "needs_planner_attention"
    if state.get("pending_proposal_ids") or inv.get("overall_route") == "allocated_pending_approval":
        return "awaiting_planner_approval"
    return "inventory_resolved"


def _node_needs_planner_attention(state: OrchestrationState) -> OrchestrationState:
    nxt: OrchestrationState = {**state}
    inv: dict[str, Any] = nxt.get("inventory_result") or {}
    nxt["state"] = "needs_planner_attention"
    nxt["pending_agents"] = []
    unmapped = [
        str(it.get("sku") or it.get("order_item_id"))
        for it in (inv.get("items") or [])
        if it.get("product_id") == "UNMAPPED" or any("product_unmapped" in str(e) for e in (it.get("exceptions") or []))
    ]
    nxt["summary"] = (
        f"Order {nxt.get('order_id')} paused in needs_planner_attention due to unmapped product(s): "
        f"{', '.join(unmapped) if unmapped else 'product_unmapped'}. Map via scm.unmapped_product_queue / `map-product` CLI."
    )
    _upsert_orchestration_run(nxt)
    return nxt


def _lookup_run_source(run_id: str, order_id: str) -> str:
    """Where this run's order came from: the first inventory call's request source, else intake vs dataset."""
    if is_hybrid():
        # Known deviation: with no Neon dataset orders every order enters via Intake, so "intake" is the default.
        return get_agent_call_repo().first_inventory_source(run_id) or "intake"
    with get_inv_connection() as sconn, sconn.cursor(row_factory=dict_row) as scur:
        scur.execute(
            """
            SELECT request->>'source' AS req_source
            FROM scm.agent_calls
            WHERE run_id = %s AND agent = 'inventory'
            ORDER BY call_id ASC LIMIT 1;
            """,
            (run_id,),
        )
        ac_row = scur.fetchone()
        if ac_row and ac_row.get("req_source"):
            return str(ac_row["req_source"])
        scur.execute("SELECT 1 FROM public.customer_orders WHERE order_id = %s LIMIT 1;", (order_id,))
        return "intake" if scur.fetchone() else "dataset"


def _load_prior_lot_calls(run_id: str) -> dict[tuple[str, str, str], dict[str, Any]]:
    prior: dict[tuple[str, str, str], dict[str, Any]] = {}
    if is_hybrid():
        rows: list[dict[str, Any]] = get_agent_call_repo().prior_lot_calls(run_id)
    else:
        with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT lot_id, agent, request, response
                FROM scm.agent_calls
                WHERE run_id = %s AND lot_id IS NOT NULL AND status <> 'error'
                ORDER BY call_id ASC;
                """,
                (run_id,),
            )
            rows = list(cur.fetchall())
    for row in rows:
        lid = str(row["lot_id"] or "")
        ag = str(row["agent"] or "")
        req = row.get("request") or {}
        if isinstance(req, str):
            req = json.loads(req)
        resp = row.get("response") or {}
        if isinstance(resp, str):
            resp = json.loads(resp)
        mode_tag = str(req.get("mode") or "") if isinstance(req, dict) and ag == "transport" else ""
        if lid and ag:
            prior[(lid, ag, mode_tag)] = resp if isinstance(resp, dict) else {}
    return prior


def _load_chain_context(order_id: str, plant_id: str, items: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, str], str]:
    params = dict(DEFAULT_DATE_PARAMETERS)
    req_dates: dict[str, str] = {
        str(it.get("order_item_id") or ""): str(it.get("requested_date") or "")
        for it in items
        if it.get("requested_date")
    }
    dest = ""
    try:
        if is_hybrid():
            from src.agents.transport.agent import _destination_from_order_redis

            params = load_date_parameters(None)
            req_dates.update(load_item_requested_dates(None, order_id, items))
            dest = _destination_from_order_redis(order_id)
            return params, req_dates, dest
        with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            params = load_date_parameters(cur)
            db_req = load_item_requested_dates(cur, order_id, items)
            req_dates.update(db_req)
            dest = _load_order_destination_fallback(cur, order_id)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"Using fallback chain context for {order_id}: {exc}")
    return params, req_dates, dest


def _call_lot_stage(
    *,
    run_id: str,
    lot_id: str,
    agent_name: str,
    req_payload: dict[str, Any],
    prior_calls: dict[tuple[str, str, str], dict[str, Any]],
    mode_tag: str = "",
) -> dict[str, Any]:
    prev = prior_calls.get((lot_id, agent_name, mode_tag))
    if prev is not None:
        return prev
    stage_lbl = f"{agent_name}:{mode_tag}" if mode_tag else agent_name
    emit_progress(
        event="stage_started",
        order_id=str(req_payload.get("order_id") or "") or None,
        run_id=run_id,
        lot_id=lot_id,
        stage=stage_lbl,
        status="running",
        message=f"Executing {stage_lbl} for {lot_id}",
    )
    t0 = time.perf_counter()
    try:
        resp = invoke_registered_agent(agent_name, req_payload)
        dur = int((time.perf_counter() - t0) * 1000)
        st = str(resp.get("status") or "ok")
        _record_agent_call(run_id, agent_name, req_payload, resp, st, dur, lot_id=lot_id)
        if st == "failed":
            raise RuntimeError(str(resp.get("rationale") or f"{agent_name} returned status=failed"))
        prior_calls[(lot_id, agent_name, mode_tag)] = resp
        return resp
    except Exception as exc:
        dur = int((time.perf_counter() - t0) * 1000)
        _record_agent_call(run_id, agent_name, req_payload, None, "error", dur, error=str(exc)[:1000], lot_id=lot_id)
        raise


def _dispatch_runnable_lots(state: OrchestrationState) -> tuple[list[dict[str, Any]], str | None, str | None]:
    """Execute each non-waiting lot's chain (RFQ -> Transport estimate -> Planning -> Transport plan)."""
    inv: dict[str, Any] = state.get("inventory_result") or {}
    lots = inv.get("lots") or []
    items = inv.get("items") or []
    run_id = str(state["run_id"])
    order_id = str(state["order_id"])
    plant_id = str(state.get("plant_id") or inv.get("plant_id") or "P01").strip().upper()
    eval_date = parse_date(state.get("as_of") or inv.get("as_of")) or current_plant_date(plant_id)
    as_of_iso = eval_date.isoformat()
    base_req_id = str(state.get("dedupe_key") or run_id)
    no_llm = bool(state.get("no_llm", False))

    prior_calls = _load_prior_lot_calls(run_id)
    params, req_dates, dest = _load_chain_context(order_id, plant_id, items)
    fg_handling_days = int(params.get("FG_HANDLING_DAYS", 1))
    post_prod_days = int(params.get("POST_PROD_DAYS", 1))

    lots_eval: list[dict[str, Any]] = []
    first_failed_stage: str | None = None
    first_failed_err: str | None = None

    for lot in lots:
        lot_eval = dict(lot)
        lot_id = str(lot["lot_id"])
        src = str(lot.get("source") or "")
        qty = float(lot.get("qty") or 0)
        if lot.get("status") == "pending_planner_approval" or qty <= 0:
            lots_eval.append(lot_eval)
            continue

        item_req_iso = req_dates.get(str(lot.get("order_item_id") or ""))
        item_req_dt = parse_date(item_req_iso) if item_req_iso else None
        current_stage = "init"

        try:
            # S1 / S2: Finished Goods -> dispatch after FG_HANDLING_DAYS -> Transport(plan)
            if src in ("S1_free_fg", "S2_fg_reallocation"):
                current_stage = "transport"
                ready_dt = add_working_days(eval_date, fg_handling_days)
                origin = str(lot.get("fg_origin_warehouse_id") or plant_id)
                tr_req = {
                    "request_id": f"{base_req_id}:{lot_id}:transport:plan",
                    "order_id": order_id,
                    "lot_id": lot_id,
                    "origin": origin,
                    "destination": dest,
                    "ready_to_ship_date": ready_dt.isoformat(),
                    "qty": qty,
                    "mode": "plan",
                    "need_by_date": item_req_iso,
                    "as_of": as_of_iso,
                }
                tr_resp = _call_lot_stage(
                    run_id=run_id, lot_id=lot_id, agent_name="transport", req_payload=tr_req, prior_calls=prior_calls, mode_tag="plan"
                )
                lot_eval["ready_to_ship_date"] = ready_dt.isoformat()
                lot_eval["transport_plan"] = tr_resp
                lot_eval["delivery_date"] = tr_resp.get("delivery_date")
                lot_eval["achievable"] = True
                lots_eval.append(lot_eval)
                continue

            # S5: Purchase shortfalls -> RFQ -> INBOUND_QC_DAYS -> Transport(estimate) -> Planning -> Transport(plan)
            if src == "S5_purchase":
                lot_eval["assumes_purchase_approval"] = True
                flags_l = list(lot_eval.get("flags") or [])
                if "provisional" not in flags_l:
                    flags_l.append("provisional")
                lot_eval["flags"] = flags_l

                current_stage = "rfq"
                rfq_req = {
                    "request_id": f"{base_req_id}:{lot_id}:rfq",
                    "order_id": order_id,
                    "lot_id": lot_id,
                    "plant_id": plant_id,
                    "shortfalls": lot.get("shortfalls") or [],
                    "as_of": as_of_iso,
                    "no_llm": no_llm,
                }
                rfq_resp = _call_lot_stage(
                    run_id=run_id, lot_id=lot_id, agent_name="rfq", req_payload=rfq_req, prior_calls=prior_calls
                )
                lot_eval["rfq_result"] = rfq_resp
                if rfq_resp.get("status") != "proposed" or not rfq_resp.get("material_ready_date"):
                    lot_eval["achievable"] = False
                    lot_eval["material_ready_date"] = None
                    lot_eval["delivery_date"] = None
                    lots_eval.append(lot_eval)
                    continue
                mat_ready_dt = parse_date(rfq_resp["material_ready_date"]) or next_working_day(eval_date)
            else:
                # S3 / S4: Free/Reallocated RM available on today working day
                mat_ready_dt = next_working_day(eval_date)

            mat_ready_iso = mat_ready_dt.isoformat()
            lot_eval["material_ready_date"] = mat_ready_iso
            lot_eval["planning_material_ready_date"] = mat_ready_iso

            # Step 2 (manufacturing): preliminary transit days estimate
            current_stage = "transport_estimate"
            est_req = {
                "request_id": f"{base_req_id}:{lot_id}:transport:estimate",
                "order_id": order_id,
                "lot_id": lot_id,
                "origin": plant_id,
                "destination": dest,
                "qty": qty,
                "mode": "estimate",
                "as_of": as_of_iso,
            }
            est_resp = _call_lot_stage(
                run_id=run_id, lot_id=lot_id, agent_name="transport", req_payload=est_req, prior_calls=prior_calls, mode_tag="estimate"
            )
            prelim_days = int(est_resp.get("transit_days_used") or 3)
            target_fin_dt = subtract_working_days(item_req_dt, prelim_days + post_prod_days) if item_req_dt else None

            # Step 3: Dummy Production Planning with material_ready_date & target_finish_date
            current_stage = "production_planning"
            pl_req = {
                "request_id": f"{base_req_id}:{lot_id}:production_planning",
                "order_id": order_id,
                "plant_id": plant_id,
                "lots": [{
                    "lot_id": lot_id,
                    "product_id": str(lot.get("product_id") or ""),
                    "bom_id": lot.get("bom_id"),
                    "qty": qty,
                    "material_ready_date": mat_ready_iso,
                    "target_finish_date": target_fin_dt.isoformat() if target_fin_dt else None,
                }],
                "as_of": as_of_iso,
            }
            pl_resp = _call_lot_stage(
                run_id=run_id, lot_id=lot_id, agent_name="production_planning", req_payload=pl_req, prior_calls=prior_calls
            )
            pl_lot_res = (pl_resp.get("results") or [{}])[0]
            lot_eval["planning_result"] = pl_lot_res
            lot_eval["achievable"] = (pl_lot_res.get("status") == "achievable")

            fin_iso = pl_lot_res.get("planned_finish_date") or pl_lot_res.get("earliest_feasible_finish_date")
            fin_dt = parse_date(fin_iso) if fin_iso else None
            if fin_dt is not None:
                current_stage = "transport"
                rts_dt = add_working_days(fin_dt, post_prod_days)
                tr_req = {
                    "request_id": f"{base_req_id}:{lot_id}:transport:plan",
                    "order_id": order_id,
                    "lot_id": lot_id,
                    "origin": plant_id,
                    "destination": dest,
                    "ready_to_ship_date": rts_dt.isoformat(),
                    "qty": qty,
                    "mode": "plan",
                    "need_by_date": item_req_iso,
                    "as_of": as_of_iso,
                }
                tr_resp = _call_lot_stage(
                    run_id=run_id, lot_id=lot_id, agent_name="transport", req_payload=tr_req, prior_calls=prior_calls, mode_tag="plan"
                )
                lot_eval["ready_to_ship_date"] = rts_dt.isoformat()
                lot_eval["transport_plan"] = tr_resp
                lot_eval["delivery_date"] = tr_resp.get("delivery_date")
            else:
                lot_eval["delivery_date"] = None
            lots_eval.append(lot_eval)
        except Exception as exc:  # noqa: BLE001
            err_msg = str(exc)[:500]
            lot_eval["failed_stage"] = current_stage
            lot_eval["error"] = err_msg
            lot_eval["delivery_date"] = None
            lot_eval["achievable"] = False
            lots_eval.append(lot_eval)
            if first_failed_stage is None:
                first_failed_stage = current_stage
                first_failed_err = err_msg

    return lots_eval, first_failed_stage, first_failed_err


def _node_awaiting_approval(state: OrchestrationState) -> OrchestrationState:
    nxt: OrchestrationState = {**state}
    inv: dict[str, Any] = nxt.get("inventory_result") or {}
    nxt["state"] = "awaiting_planner_approval"
    nxt["pending_agents"] = _derive_pending_agents(inv, include_waiting_lots=True)
    nxt["summary"] = _build_plain_summary(nxt, no_llm=bool(nxt.get("no_llm", True)))
    _upsert_orchestration_run(nxt)
    # Non-waiting allocated/shortfall lots start downstream chains immediately while pending_planner_approval lots wait
    if inv.get("lots"):
        _dispatch_runnable_lots(nxt)
    return nxt


def _node_inventory_resolved(state: OrchestrationState) -> OrchestrationState:
    nxt: OrchestrationState = {**state}
    inv: dict[str, Any] = nxt.get("inventory_result") or {}
    nxt["state"] = "inventory_resolved"
    nxt["pending_agents"] = _derive_pending_agents(inv, include_waiting_lots=False)
    _upsert_orchestration_run(nxt)
    return nxt


def _node_pending_other_agents(state: OrchestrationState) -> OrchestrationState:
    nxt: OrchestrationState = {**state}
    inv: dict[str, Any] = nxt.get("inventory_result") or {}
    lots = inv.get("lots") or []
    agents = _derive_pending_agents(inv, include_waiting_lots=False) if lots else list(
        nxt.get("pending_agents") or _derive_pending_agents(inv, include_waiting_lots=False)
    )
    nxt["pending_agents"] = agents
    run_id = str(nxt["run_id"])

    if lots:
        lots_eval, failed_stage, failed_err = _dispatch_runnable_lots(nxt)
        if failed_stage:
            nxt["state"] = "failed"
            nxt["failed_stage"] = failed_stage
            nxt["last_error"] = failed_err
            nxt["summary"] = f"Order {nxt['order_id']} failed at stage '{failed_stage}': {failed_err}"
            _upsert_orchestration_run(nxt)
            raise RuntimeError(f"Order {nxt['order_id']} failed at stage '{failed_stage}': {failed_err}")

        plant_id = str(nxt.get("plant_id") or inv.get("plant_id") or "P01").strip().upper()
        as_of_d = parse_date(nxt.get("as_of") or inv.get("as_of")) or current_plant_date(plant_id)
        emit_progress(
            event="stage_started",
            order_id=str(nxt["order_id"]),
            run_id=run_id,
            stage="date_proposal",
            status="running",
            message="Validating 6 date rules and building order date proposal",
        )
        try:
            dp = build_and_persist_order_date_proposal(
                run_id=run_id,
                order_id=str(nxt["order_id"]),
                plant_id=plant_id,
                inv_result=inv,
                lots_eval=lots_eval,
                as_of_date=as_of_d,
                no_llm=bool(nxt.get("no_llm", True)),
            )
            nxt["date_proposal_id"] = dp["proposal_id"]
            nxt["date_proposal"] = dp
            emit_progress(
                event="proposal_ready",
                order_id=str(nxt["order_id"]),
                run_id=run_id,
                stage="date_proposal",
                status=str(dp.get("status")),
                message=f"Proposal {dp.get('proposal_id')} ready (complete={dp.get('complete_delivery_date')})",
            )
        except Exception as dp_exc:  # noqa: BLE001
            logger.debug(f"Date proposal persistence skipped ({dp_exc})")
            dp = None

        if dp and dp.get("status") == "needs_planner_attention":
            nxt["state"] = "needs_planner_attention"
        elif dp and dp.get("status") == "provisional":
            nxt["state"] = "provisional"
        elif dp and dp.get("status") == "ready_for_review":
            nxt["state"] = "ready_for_review"
        else:
            nxt["state"] = "pending_other_agents"
        nxt["failed_stage"] = None
        nxt["last_error"] = None
        nxt["summary"] = dp["explanation"] if dp else _build_plain_summary(nxt, no_llm=bool(nxt.get("no_llm", True)))
        _upsert_orchestration_run(nxt)
        return nxt

    handoffs = inv.get("handoffs") or {}
    agent_item_map = {
        "transport": handoffs.get("logistics") or handoffs.get("production_planning") or handoffs.get("rfq") or [],
        "production_planning": handoffs.get("production_planning") or [],
        "rfq": handoffs.get("rfq") or [],
        "procurement_rfq": handoffs.get("rfq") or [],
    }
    for ag in agents:
        req_p = {
            "request_id": f"{nxt.get('dedupe_key') or run_id}:{ag}",
            "order_id": nxt["order_id"],
            "lot_id": None,
            "plant_id": nxt.get("plant_id"),
            "item_ids": agent_item_map.get(ag, []),
        }
        t0 = time.perf_counter()
        resp = invoke_registered_agent(ag, req_p)
        dur = int((time.perf_counter() - t0) * 1000)
        st = str(resp.get("status") or "not_implemented")
        _record_agent_call(run_id, ag, req_p, resp, st, dur)

    nxt["state"] = "pending_other_agents"
    nxt["summary"] = _build_plain_summary(nxt, no_llm=bool(nxt.get("no_llm", True)))
    _upsert_orchestration_run(nxt)
    return nxt


def _build_initial_graph():
    graph = StateGraph(OrchestrationState)
    graph.add_node("received", _node_received)
    graph.add_node("inventory_check", _node_inventory_check)
    graph.add_node("awaiting_planner_approval", _node_awaiting_approval)
    graph.add_node("needs_planner_attention", _node_needs_planner_attention)
    graph.add_node("inventory_resolved", _node_inventory_resolved)
    graph.add_node("pending_other_agents", _node_pending_other_agents)

    graph.add_edge(START, "received")
    graph.add_edge("received", "inventory_check")
    graph.add_conditional_edges(
        "inventory_check",
        _route_after_inventory,
        {
            "needs_planner_attention": "needs_planner_attention",
            "awaiting_planner_approval": "awaiting_planner_approval",
            "inventory_resolved": "inventory_resolved",
        },
    )
    graph.add_edge("needs_planner_attention", END)
    graph.add_edge("awaiting_planner_approval", END)
    graph.add_edge("inventory_resolved", "pending_other_agents")
    graph.add_edge("pending_other_agents", END)
    return graph.compile()


def _build_resume_graph():
    graph = StateGraph(OrchestrationState)
    graph.add_node("inventory_resolved", _node_inventory_resolved)
    graph.add_node("pending_other_agents", _node_pending_other_agents)
    graph.add_edge(START, "inventory_resolved")
    graph.add_edge("inventory_resolved", "pending_other_agents")
    graph.add_edge("pending_other_agents", END)
    return graph.compile()


def _build_recheck_graph():
    graph = StateGraph(OrchestrationState)
    graph.add_node("inventory_check", _node_inventory_check)
    graph.add_node("awaiting_planner_approval", _node_awaiting_approval)
    graph.add_node("needs_planner_attention", _node_needs_planner_attention)
    graph.add_node("inventory_resolved", _node_inventory_resolved)
    graph.add_node("pending_other_agents", _node_pending_other_agents)
    graph.add_edge(START, "inventory_check")
    graph.add_conditional_edges(
        "inventory_check",
        _route_after_inventory,
        {
            "needs_planner_attention": "needs_planner_attention",
            "awaiting_planner_approval": "awaiting_planner_approval",
            "inventory_resolved": "inventory_resolved",
        },
    )
    graph.add_edge("needs_planner_attention", END)
    graph.add_edge("awaiting_planner_approval", END)
    graph.add_edge("inventory_resolved", "pending_other_agents")
    graph.add_edge("pending_other_agents", END)
    return graph.compile()


_INITIAL_GRAPH = _build_initial_graph()
_RESUME_GRAPH = _build_resume_graph()
_RECHECK_GRAPH = _build_recheck_graph()


def run_orchestration_for_event(
    event: dict[str, Any],
    precomputed_inventory_result: dict[str, Any] | None = None,
    extra_proposal_ids: list[str] | None = None,
    no_llm: bool = False,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Start or update an orchestration run for an order event."""
    order_id = str(event["order_id"])
    dedupe_key = str(event["dedupe_key"])
    source = (event.get("source") or "intake").strip().lower()
    etype = str(event["event_type"])

    if is_hybrid():
        existing = get_run_store().for_order_event(order_id, event.get("event_id"))
    else:
        with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT * FROM scm.order_orchestration_runs
                WHERE order_id = %s AND event_id = %s
                ORDER BY updated_at DESC LIMIT 1;
                """,
                (order_id, event.get("event_id")),
            )
            existing = cur.fetchone()
    if existing and existing["state"] in ("awaiting_planner_approval", "pending_other_agents"):
        if extra_proposal_ids:
            merged = sorted(set(existing.get("pending_proposal_ids") or []) | set(extra_proposal_ids))
            upd: OrchestrationState = {
                "run_id": existing["run_id"],
                "order_id": order_id,
                "event_id": existing.get("event_id"),
                "plant_id": existing.get("plant_id"),
                "state": "awaiting_planner_approval",
                "inventory_result": existing.get("inventory_result"),
                "pending_agents": existing.get("pending_agents") or [],
                "pending_proposal_ids": merged,
                "skipped_steps": existing.get("skipped_steps") or [],
                "summary": _build_plain_summary(
                    {
                        "order_id": order_id,
                        "plant_id": existing.get("plant_id"),
                        "state": "awaiting_planner_approval",
                        "inventory_result": existing.get("inventory_result"),
                        "pending_proposal_ids": merged,
                    },
                    no_llm=no_llm,
                ),
                "no_llm": no_llm,
            }
            _upsert_orchestration_run(upd)
            return dict(upd)
        return dict(existing)

    run_id = existing["run_id"] if existing else f"ORCH-{uuid.uuid4().hex[:12].upper()}"
    if etype == "order_amended":
        trigger = "order_amended"
    elif etype in ("donor_reallocated", "date_proposal_rejected"):
        trigger = "rerun"
    else:
        trigger = "new_order"

    if precomputed_inventory_result is not None:
        # Already executed inside a micro-batch or caller: record and advance from check outcome
        init_state: OrchestrationState = {
            "run_id": run_id,
            "order_id": order_id,
            "event_id": event.get("event_id"),
            "event_type": etype,
            "source": source,
            "plant_id": precomputed_inventory_result.get("plant_id") or event.get("plant_id"),
            "plant_source": precomputed_inventory_result.get("plant_source"),
            "request_plant_id": event.get("plant_id"),
            "dedupe_key": dedupe_key,
            "trigger": trigger,
            "as_of": as_of,
            "no_llm": no_llm,
            "state": "inventory_check",
            "inventory_result": precomputed_inventory_result,
            "pending_proposal_ids": _extract_pending_proposals(precomputed_inventory_result, extra_proposal_ids),
            "skipped_steps": [],
        }
        _upsert_orchestration_run({**init_state, "state": "received"})  # type: ignore[arg-type]
        _record_agent_call(
            run_id,
            "inventory",
            {"order_id": order_id, "dedupe_key": dedupe_key, "batched": True},
            precomputed_inventory_result,
            "pending_approval" if init_state["pending_proposal_ids"] else "ok",
            0,
        )
        if _has_unmapped_product_exception(precomputed_inventory_result):
            return dict(_node_needs_planner_attention(init_state))
        if init_state["pending_proposal_ids"] or precomputed_inventory_result.get("overall_route") == "allocated_pending_approval":
            return dict(_node_awaiting_approval(init_state))
        return dict(_RESUME_GRAPH.invoke(init_state))

    initial: OrchestrationState = {
        "run_id": run_id,
        "order_id": order_id,
        "event_id": event.get("event_id"),
        "event_type": etype,
        "source": source,
        "plant_id": event.get("plant_id"),
        "plant_source": "request" if event.get("plant_id") else None,
        "request_plant_id": event.get("plant_id"),
        "dedupe_key": dedupe_key,
        "trigger": trigger,
        "as_of": as_of,
        "no_llm": no_llm,
        "force": False,
        "state": "received",
        "pending_agents": [],
        "pending_proposal_ids": list(extra_proposal_ids or []),
        "skipped_steps": [],
    }
    return dict(_INITIAL_GRAPH.invoke(initial))


def _update_result_after_approval(
    inv_res: dict[str, Any],
    approved_proposal_id: str,
) -> dict[str, Any]:
    """Promote approved L2/L4 reallocation records into active handoffs cleanly."""
    updated = dict(inv_res)
    handoffs = dict(updated.get("handoffs") or {})
    logistics = list(handoffs.get("logistics") or [])
    prod_plan = list(handoffs.get("production_planning") or [])
    rfq = list(handoffs.get("rfq") or [])
    items = [dict(it) for it in (updated.get("items") or [])]

    pending_recs = []
    for rec in updated.get("pending_reallocations") or []:
        rec_c = dict(rec)
        if str(rec_c.get("proposal_id")) == approved_proposal_id:
            rec_c["status"] = "approved"
            step = rec_c.get("ladder_step")
            iid = rec_c.get("order_item_id")
            if step == "L2" and iid and iid not in logistics:
                logistics.append(iid)
            elif step == "L4" and iid and iid not in prod_plan:
                prod_plan.append(iid)
        pending_recs.append(rec_c)

    # Also update ladder_steps summary if present
    for st in updated.get("ladder_steps") or []:
        if st.get("proposal_id") == approved_proposal_id:
            st["status"] = "approved"

    # Promote matching lot(s) in inventory_result.lots from pending_planner_approval -> allocated
    updated_lots = []
    for lot in updated.get("lots") or []:
        lc = dict(lot)
        if str(lc.get("proposal_id") or "") == approved_proposal_id:
            lc["status"] = "allocated"
            flags = [f for f in (lc.get("flags") or []) if f != "reallocation_pending"]
            if "reallocation_approved" not in flags:
                flags.append("reallocation_approved")
            lc["flags"] = flags
        updated_lots.append(lc)
    updated["lots"] = updated_lots

    still_pending = [r for r in pending_recs if r.get("status") == "pending_approval"]
    if not still_pending and updated.get("overall_route") == "allocated_pending_approval":
        if logistics and not prod_plan and not rfq:
            updated["overall_route"] = "stock_available"
        elif prod_plan and not rfq and not logistics:
            updated["overall_route"] = "full_material"
        elif rfq and (logistics or prod_plan):
            updated["overall_route"] = "partial_material"
        elif logistics or prod_plan:
            updated["overall_route"] = "mixed"
        else:
            updated["overall_route"] = "full_material"

    handoffs["logistics"] = logistics
    handoffs["production_planning"] = prod_plan
    handoffs["rfq"] = rfq
    updated["handoffs"] = handoffs
    updated["items"] = items
    updated["pending_reallocations"] = pending_recs
    return updated


def _still_pending(proposal_ids: list[str]) -> list[str]:
    """Which of ``proposal_ids`` are still waiting for a planner decision."""
    if not proposal_ids:
        return []
    if is_hybrid():
        from src.data import allocation_hybrid

        return allocation_hybrid.pending_proposal_ids([str(p) for p in proposal_ids])
    with get_inv_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT proposal_id FROM scm.allocation_proposals
            WHERE proposal_id = ANY(%s) AND status = 'pending_approval';
            """,
            (list(proposal_ids),),
        )
        return [str(r[0]) for r in cur.fetchall()]


def sync_paused_runs_after_expiry(
    expired_proposal_ids: list[str],
    replacement_proposal_id: str | None = None,
    *,
    no_llm: bool = False,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    """Update or resume awaiting_planner_approval runs whose proposals expired or were superseded."""
    exp_set = {str(p) for p in expired_proposal_ids if p}
    if not exp_set:
        return []

    if is_hybrid():
        runs = get_run_store().awaiting(proposal_ids=sorted(exp_set))
    else:
        with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT * FROM scm.order_orchestration_runs
                WHERE state = 'awaiting_planner_approval'
                  AND pending_proposal_ids ?| %s
                ORDER BY updated_at ASC;
                """,
                (sorted(exp_set),),
            )
            runs = cur.fetchall()

    results: list[dict[str, Any]] = []
    for run in runs:
        run_id = str(run["run_id"])
        oid = str(run["order_id"])
        rem_props = [p for p in (run.get("pending_proposal_ids") or []) if str(p) not in exp_set]
        if replacement_proposal_id and replacement_proposal_id not in rem_props:
            rem_props.append(replacement_proposal_id)

        still_open: list[str] = _still_pending(rem_props)

        inv_prev = dict(run.get("inventory_result") or {})
        updated_lots = []
        for lot in inv_prev.get("lots") or []:
            lc = dict(lot)
            if str(lc.get("proposal_id") or "") in exp_set:
                if replacement_proposal_id:
                    lc["proposal_id"] = replacement_proposal_id
                else:
                    lc["proposal_id"] = None
            updated_lots.append(lc)
        inv_prev["lots"] = updated_lots

        new_recs = []
        for rec in inv_prev.get("pending_reallocations") or []:
            rc = dict(rec)
            if str(rc.get("proposal_id") or "") in exp_set:
                if replacement_proposal_id:
                    rc["proposal_id"] = replacement_proposal_id
                else:
                    rc["status"] = "expired"
            new_recs.append(rc)
        inv_prev["pending_reallocations"] = new_recs

        _record_agent_call(
            run_id,
            "proposal_sync",
            {"expired_or_superseded_proposal_ids": sorted(exp_set), "replacement_proposal_id": replacement_proposal_id},
            {"remaining_pending_proposals": still_open, "resumed": not bool(still_open)},
            "ok",
            0,
        )

        if still_open:
            st: OrchestrationState = {
                "run_id": run_id,
                "order_id": oid,
                "event_id": run.get("event_id"),
                "plant_id": run.get("plant_id"),
                "plant_source": run.get("plant_source"),
                "state": "awaiting_planner_approval",
                "inventory_result": inv_prev,
                "pending_proposal_ids": still_open,
                "skipped_steps": list(run.get("skipped_steps") or []),
                "no_llm": no_llm,
                "as_of": as_of,
            }
            results.append(dict(_node_awaiting_approval(st)))
        else:
            # No active reallocation conflict remains: recheck and resume cleanly
            src = _lookup_run_source(run_id, oid)

            recheck_state: OrchestrationState = {
                "run_id": run_id,
                "order_id": oid,
                "event_id": run.get("event_id"),
                "source": src,
                "plant_id": run.get("plant_id"),
                "plant_source": run.get("plant_source"),
                "dedupe_key": f"sync:{run_id}:{'_'.join(sorted(exp_set))}",
                "trigger": "rerun",
                "as_of": as_of,
                "no_llm": no_llm,
                "force": False,
                "pending_proposal_ids": [],
                "skipped_steps": list(run.get("skipped_steps") or []),
            }
            results.append(dict(_RECHECK_GRAPH.invoke(recheck_state)))
    return results


def _decision_runs_legacy(proposal_id: str, candidate_oids: list[str]) -> tuple[list[dict[str, Any]], Any]:
    with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT * FROM scm.order_orchestration_runs
            WHERE state = 'awaiting_planner_approval'
              AND (
                  (pending_proposal_ids ? %s)
                  OR (cardinality(%s::text[]) > 0 AND order_id = ANY(%s))
              )
            ORDER BY updated_at ASC;
            """,
            (proposal_id, candidate_oids, candidate_oids),
        )
        runs = cur.fetchall()
        # Also inspect proposal metadata for step info (L2 vs L4 vs batch conflict)
        cur.execute(
            """
            SELECT c.trigger, c.material_ids
            FROM scm.allocation_proposals p
            JOIN scm.allocation_conflicts c ON c.conflict_id = p.conflict_id
            WHERE p.proposal_id = %s;
            """,
            (proposal_id,),
        )
        pmeta = cur.fetchone()
    return runs, pmeta


def _release_soft_legacy(oid: str) -> None:
    """Release the order's soft FG/RM reservations before a recheck (stock rows locked first, deterministic order)."""
    with get_inv_connection() as rconn, rconn.transaction(), rconn.cursor(row_factory=dict_row) as rcur:
        rcur.execute(
            """
            SELECT stock_id FROM scm.inventory_stock
            WHERE stock_id IN (
                SELECT stock_id FROM scm.stock_reservations
                WHERE order_id = %s AND reservation_type = 'soft' AND released_at IS NULL
            )
            ORDER BY stock_id ASC
            FOR UPDATE;
            """,
            (oid,),
        )
        _ = rcur.fetchall()
        rcur.execute(
            """
            SELECT reservation_id, stock_id, quantity
            FROM scm.stock_reservations
            WHERE order_id = %s AND reservation_type = 'soft' AND released_at IS NULL
            ORDER BY reservation_id ASC
            FOR UPDATE;
            """,
            (oid,),
        )
        for rr in rcur.fetchall():
            rcur.execute(
                "UPDATE scm.stock_reservations SET released_at = now(), released_reason = 'ladder_rejection_recheck' WHERE reservation_id = %s;",
                (rr["reservation_id"],),
            )
            rcur.execute(
                "UPDATE scm.inventory_stock SET reserved = GREATEST(0, reserved - %s), updated_at = now() WHERE stock_id = %s;",
                (rr["quantity"], rr["stock_id"]),
            )
        rcur.execute(
            """
            SELECT fg_stock_id FROM scm.finished_goods_stock
            WHERE fg_stock_id IN (
                SELECT fg_stock_id FROM scm.fg_reservations
                WHERE order_id = %s AND reservation_type = 'soft' AND released_at IS NULL
            )
            ORDER BY fg_stock_id ASC
            FOR UPDATE;
            """,
            (oid,),
        )
        _ = rcur.fetchall()
        rcur.execute(
            """
            SELECT reservation_id, fg_stock_id, quantity
            FROM scm.fg_reservations
            WHERE order_id = %s AND reservation_type = 'soft' AND released_at IS NULL
            ORDER BY reservation_id ASC
            FOR UPDATE;
            """,
            (oid,),
        )
        for fr in rcur.fetchall():
            rcur.execute(
                "UPDATE scm.fg_reservations SET released_at = now(), released_reason = 'ladder_rejection_recheck' WHERE reservation_id = %s;",
                (fr["reservation_id"],),
            )
            rcur.execute(
                "UPDATE scm.finished_goods_stock SET reserved = GREATEST(0, reserved - %s), updated_at = now() WHERE fg_stock_id = %s;",
                (fr["quantity"], fr["fg_stock_id"]),
            )


def _release_soft_hybrid(oid: str, plant_id: str | None) -> None:
    """Redis version: release the order's soft reservations under its plant lock."""
    from src.data.factory import get_inventory_store

    inv = get_inventory_store()
    plant = str(plant_id or get_settings().default_plant_id)
    with inv.plant_lock(plant):
        inv.release_soft_for_order(oid, "ladder_rejection_recheck")


def resume_orchestration_for_decision(
    decision_event_type: str,
    proposal_id: str,
    payload: dict[str, Any] | None = None,
    fallback_order_id: str | None = None,
    no_llm: bool = False,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    """Resume any orchestration run(s) waiting on `proposal_id` after planner approval or rejection."""
    pl = payload or {}
    candidate_oids: list[str] = [str(o) for o in (pl.get("order_ids") or []) if o]
    if fallback_order_id and fallback_order_id not in candidate_oids:
        candidate_oids.append(fallback_order_id)

    if is_hybrid():
        from src.data import allocation_hybrid

        runs = get_run_store().awaiting(proposal_ids=[proposal_id], order_ids=candidate_oids)
        h_p = allocation_hybrid.proposal_with_conflict(proposal_id)
        pmeta = {"trigger": h_p.get("trigger"), "material_ids": h_p.get("material_ids")} if h_p else None
    else:
        runs, pmeta = _decision_runs_legacy(proposal_id, candidate_oids)
    resumed_outputs: list[dict[str, Any]] = []
    for run in runs:
        run_id = run["run_id"]
        oid = run["order_id"]
        pending_props = [p for p in (run.get("pending_proposal_ids") or []) if p != proposal_id]

        # Re-check DB in case another proposal in pending_props is still open
        still_open: list[str] = _still_pending(pending_props)

        _record_agent_call(
            run_id,
            "planner_approval",
            {"proposal_id": proposal_id, "event_type": decision_event_type},
            {"decision": decision_event_type, "decision_option": pl.get("decision_option"), "decided_by": pl.get("decided_by")},
            "ok",
            0,
        )

        if decision_event_type == "allocation_approved":
            inv_res = _update_result_after_approval(run.get("inventory_result") or {}, proposal_id)
            st: OrchestrationState = {
                "run_id": run_id,
                "order_id": oid,
                "event_id": run.get("event_id"),
                "plant_id": run.get("plant_id"),
                "state": "awaiting_planner_approval" if still_open else "inventory_resolved",
                "inventory_result": inv_res,
                "pending_proposal_ids": still_open,
                "skipped_steps": list(run.get("skipped_steps") or []),
                "no_llm": no_llm,
                "as_of": as_of,
            }
            if still_open:
                resumed_outputs.append(dict(_node_awaiting_approval(st)))
            else:
                resumed_outputs.append(dict(_RESUME_GRAPH.invoke(st)))
            continue

        # allocation_rejected -> skip the rejected step and continue down remaining ladder steps
        skipped = list(run.get("skipped_steps") or [])
        if proposal_id not in skipped:
            skipped.append(proposal_id)
        inv_prev = run.get("inventory_result") or {}
        for rec in inv_prev.get("pending_reallocations") or []:
            if str(rec.get("proposal_id")) == proposal_id and rec.get("ladder_step"):
                step_tag = str(rec["ladder_step"])
                if step_tag not in skipped:
                    skipped.append(step_tag)
        if pmeta:
            trig = str(pmeta.get("trigger") or "")
            if trig == "ladder_l2_fg" and "L2" not in skipped:
                skipped.append("L2")
            elif trig == "ladder_l4_rm" and "L4" not in skipped:
                skipped.append("L4")

        # Release any prior auto-reserved soft FG/RM held by this order (lock stock rows FIRST in deterministic order)
        if is_hybrid():
            _release_soft_hybrid(str(oid), run.get("plant_id"))
        else:
            _release_soft_legacy(str(oid))

        src: str | None = _lookup_run_source(run_id, oid)

        recheck_state: OrchestrationState = {
            "run_id": run_id,
            "order_id": oid,
            "event_id": run.get("event_id"),
            "source": src,
            "plant_id": run.get("plant_id"),
            "dedupe_key": f"resume:{run_id}:{proposal_id}",
            "trigger": "rerun",
            "as_of": as_of,
            "no_llm": no_llm,
            "force": False,
            "pending_proposal_ids": still_open,
            "skipped_steps": skipped,
        }
        resumed_outputs.append(dict(_RECHECK_GRAPH.invoke(recheck_state)))

    return resumed_outputs


def get_orchestration_run_detail(order_id: str) -> dict[str, Any]:
    """Return latest orchestration run state, inventory result, pending agents, and agent calls for `order_id`."""
    clean_oid = order_id.strip()
    with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT * FROM scm.order_orchestration_runs
            WHERE order_id = %s
            ORDER BY updated_at DESC, created_at DESC
            LIMIT 1;
            """,
            (clean_oid,),
        )
        run = cur.fetchone()
        if not run:
            raise ValueError(f"Orchestration run for order '{clean_oid}' not found.")

        cur.execute(
            """
            SELECT call_id, lot_id, agent, request, response, status, duration_ms, error, created_at
            FROM scm.agent_calls
            WHERE run_id = %s
            ORDER BY call_id ASC;
            """,
            (run["run_id"],),
        )
        calls = cur.fetchall()

        cur.execute(
            """
            SELECT * FROM scm.order_date_proposals
            WHERE order_id = %s
            ORDER BY CASE WHEN status = 'superseded' THEN 1 ELSE 0 END ASC, updated_at DESC, created_at DESC
            LIMIT 1;
            """,
            (clean_oid,),
        )
        dp_row = cur.fetchone()
        cur.execute(
            "SELECT * FROM scm.rfq_recommendations WHERE order_id = %s ORDER BY created_at ASC;",
            (clean_oid,),
        )
        rfq_rows = cur.fetchall()
        cur.execute(
            "SELECT * FROM scm.planning_results WHERE order_id = %s ORDER BY created_at ASC;",
            (clean_oid,),
        )
        plan_rows = cur.fetchall()
        cur.execute(
            "SELECT * FROM scm.transport_plans WHERE order_id = %s ORDER BY created_at ASC;",
            (clean_oid,),
        )
        tr_rows = cur.fetchall()

    run_d = dict(run)
    for k in ("created_at", "updated_at"):
        if isinstance(run_d.get(k), datetime):
            run_d[k] = run_d[k].isoformat()
    calls_out = []
    for c in calls:
        cd = dict(c)
        if isinstance(cd.get("created_at"), datetime):
            cd["created_at"] = cd["created_at"].isoformat()
        calls_out.append(cd)
    run_d["agent_calls"] = calls_out
    run_d["date_proposal"] = json.loads(json.dumps(dict(dp_row), default=str)) if dp_row else None
    run_d["rfq_recommendations"] = [json.loads(json.dumps(dict(r), default=str)) for r in rfq_rows]
    run_d["planning_results"] = [json.loads(json.dumps(dict(r), default=str)) for r in plan_rows]
    run_d["transport_plans"] = [json.loads(json.dumps(dict(r), default=str)) for r in tr_rows]
    return run_d
