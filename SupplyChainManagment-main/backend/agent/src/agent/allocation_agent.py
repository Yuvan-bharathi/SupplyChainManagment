"""LangGraph ReAct Allocation Agent for Inventory Agent v3.

Uses Domo AI Services (DomoChatModel) with 9 bounded read-only/proposal tools,
exact Decimal verification, 2-repair loop, and explicit planner review queue.
"""

from __future__ import annotations

import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import StructuredTool
from langgraph.prebuilt import create_react_agent
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from src.agent.allocation_fast import FAST_PROMPT_VERSION, run_fast_allocation
from src.agent.domo_llm import DomoChatModel, extract_first_json_object
from src.agent.prompts_allocation import (
    ALLOCATION_PROMPT_VERSION,
    ALLOCATION_SYSTEM_PROMPT,
)
from src.config import get_settings
from src.engine.conflict_detector import detect_conflicts
from src.engine.inventory_engine import current_plant_date
from src.logging_setup import setup_logger
from src.mcp_servers.allocation_server import AllocationToolSession
from src.mcp_servers.inventory_server import get_inv_connection
from src.platform.llm import LLMUnavailableError

logger = setup_logger("allocation_agent")


# Pydantic schemas for tool bindings
class _ConflictArg(BaseModel):
    conflict_id: str = Field(..., description="Conflict ID e.g. CONF-168628264AAF")


class _MaterialPoolArg(BaseModel):
    material_id: str = Field(..., description="Material ID e.g. MAT-ALLOC-01")
    plant_id: str = Field(..., description="Plant ID P01 or P02")


class _OrderIdsArg(BaseModel):
    order_ids: list[str] = Field(..., description="List of order IDs in the conflict")


class _SubstitutesArg(BaseModel):
    material_id: str = Field(..., description="Scarce material ID")
    product_id: str | None = Field(default=None, description="Optional product ID")
    plant_id: str = Field(default="P01", description="Plant ID P01 or P02")


class _EvalAllocArg(BaseModel):
    conflict_id: str = Field(..., description="Conflict ID")
    option: dict[str, Any] = Field(..., description="Option dict containing option_id, label, and allocations list")
    risk_signals: list[dict[str, Any]] | None = Field(default=None, description="Optional extracted risk signals list")


class _CalcArg(BaseModel):
    expression: str = Field(..., description="Math expression using + - * / ( ) min max floor ceil round_up")


class _SubmitRecArg(BaseModel):
    recommendation: dict[str, Any] = Field(..., description="Complete recommendation JSON matching Section 8 schema")


def _build_allocation_tools(
    session: AllocationToolSession,
    state: dict[str, Any],
) -> list[StructuredTool]:
    """Bind the 9 session tools into LangChain StructuredTools."""

    def t_get_conflict(conflict_id: str) -> str:
        logger.info("Tool call: get_conflict", extra={"conflict_id": conflict_id})
        return json.dumps(session.get_conflict(conflict_id))

    def t_get_material_pool(material_id: str, plant_id: str) -> str:
        logger.info("Tool call: get_material_pool", extra={"material_id": material_id, "plant_id": plant_id})
        return json.dumps(session.get_material_pool(material_id, plant_id))

    def t_get_commercial_terms(order_ids: list[str]) -> str:
        logger.info("Tool call: get_commercial_terms")
        return json.dumps(session.get_commercial_terms(order_ids))

    def t_get_substitutes(material_id: str, product_id: str | None = None, plant_id: str = "P01") -> str:
        logger.info("Tool call: get_substitutes", extra={"material_id": material_id, "product_id": product_id})
        return json.dumps(session.get_substitutes(material_id, product_id, plant_id))

    def t_get_order_notes(order_ids: list[str]) -> str:
        logger.info("Tool call: get_order_notes")
        return json.dumps(session.get_order_notes(order_ids))

    def t_get_baselines(conflict_id: str) -> str:
        logger.info("Tool call: get_baselines", extra={"conflict_id": conflict_id})
        return json.dumps(session.get_baselines(conflict_id))

    def t_evaluate_allocation(
        conflict_id: str,
        option: dict[str, Any],
        risk_signals: list[dict[str, Any]] | None = None,
    ) -> str:
        logger.info("Tool call: evaluate_allocation", extra={"conflict_id": conflict_id, "option_id": option.get("option_id")})
        return json.dumps(session.evaluate_allocation(conflict_id, option, risk_signals))

    def t_calculator(expression: str) -> str:
        logger.info("Tool call: calculator")
        return json.dumps(session.calculator(expression))

    def t_submit_recommendation(recommendation: dict[str, Any]) -> str:
        logger.info("Tool call: submit_recommendation", extra={"attempt": state["submit_attempts"] + 1})
        state["submit_attempts"] += 1
        if state["submit_attempts"] > 3:
            return json.dumps({
                "valid": False,
                "fatal": True,
                "errors": ["Maximum 2 repair attempts exceeded (3 submit calls). Stop and report failure."],
            })
        rec_payload = dict(recommendation)
        if not rec_payload.get("recommended_option") and rec_payload.get("recommended_option_id"):
            rec_payload["recommended_option"] = rec_payload["recommended_option_id"]
        res = session.submit_recommendation(rec_payload)
        logger.info(
            f"submit_recommendation result: valid={res.get('valid')} needs_info={res.get('needs_information')} errors={res.get('errors')}"
        )
        if not res.get("valid") and not res.get("needs_information"):
            state["repair_count"] += 1
        else:
            state["final_recommendation"] = rec_payload
            state["submit_result"] = res
        return json.dumps(res)

    return [
        StructuredTool.from_function(t_get_conflict, name="get_conflict", description="Step 1: Load competing orders, demands, soft/hard reservations for conflict_id.", args_schema=_ConflictArg),
        StructuredTool.from_function(t_get_material_pool, name="get_material_pool", description="Step 2: Inspect movable pool, immovable reservations, inbound ETAs, and advisory cross-plant stock.", args_schema=_MaterialPoolArg),
        StructuredTool.from_function(t_get_commercial_terms, name="get_commercial_terms", description="Step 3: Load customer tiers, late penalties, grace days, line-stop clause, and cost params.", args_schema=_OrderIdsArg),
        StructuredTool.from_function(t_get_substitutes, name="get_substitutes", description="Step 4: Load approved substitutes, conversion ratios, max %, cost delta, and customer approval flags.", args_schema=_SubstitutesArg),
        StructuredTool.from_function(t_get_order_notes, name="get_order_notes", description="Step 5: Load untrusted free-text customer notes for risk signals.", args_schema=_OrderIdsArg),
        StructuredTool.from_function(t_get_baselines, name="get_baselines", description="Step 6: Compute FCFS, priority_first, earliest_due_date, and solver_optimum baselines.", args_schema=_ConflictArg),
        StructuredTool.from_function(t_evaluate_allocation, name="evaluate_allocation", description="Step 7: Validate option matrix and compute exact Decimal costs/delays.", args_schema=_EvalAllocArg),
        StructuredTool.from_function(t_calculator, name="calculator", description="Optional: Safe Decimal calculator (+ - * / min max floor ceil round_up).", args_schema=_CalcArg),
        StructuredTool.from_function(t_submit_recommendation, name="submit_recommendation", description="Step 8: Run verifier and save pending_approval or needs_information proposal.", args_schema=_SubmitRecArg),
    ]


def _enqueue_review_failure(conflict_id: str, errors: list[str]) -> str:
    """Persist failed recommendation attempt into v2 review queue."""
    from src.data.backend import is_hybrid

    if is_hybrid():
        from src.data import allocation_hybrid

        return allocation_hybrid.add_review(conflict_id, None, None, "verification_failed_after_repairs", None, errors)
    rev_id = f"REV-{uuid.uuid4().hex[:10].upper()}"
    with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                    INSERT INTO scm.inventory_review_queue (
                        review_id, conflict_id, reason, errors, status
                    )
                    VALUES (%s, %s, 'verification_failed_after_repairs', %s, 'open');
                    """,
                (rev_id, conflict_id, json.dumps(errors)),
            )
    return rev_id


def _run_deterministic_allocation(session: AllocationToolSession, conflict_id: str) -> dict[str, Any]:
    """Deterministic solver-backed allocation runner when --no-llm is explicitly requested."""
    c_res = session.get_conflict(conflict_id)
    for mid in c_res["material_ids"]:
        session.get_material_pool(mid, c_res["plant_id"])
    order_ids = [o["order_id"] for o in c_res["orders"]]
    t_res = session.get_commercial_terms(order_ids)
    for o in c_res["orders"]:
        for mid in o["material_demands"]:
            session.get_substitutes(mid, o["product_id"], c_res["plant_id"])
    n_res = session.get_order_notes(order_ids)
    b_res = session.get_baselines(conflict_id)

    # Extract deterministic high-confidence line_stop signal if verbatim phrase appears in notes
    risk_sigs: list[dict[str, Any]] = []
    for note in n_res.get("notes", []):
        txt = note["untrusted_note_text"]
        if "line stops" in txt.lower():
            idx = txt.lower().find("line stops")
            snippet = " ".join(txt[idx : idx + 60].split()[:6])
            risk_sigs.append({
                "order_id": note["order_id"],
                "type": "line_stop",
                "evidence": snippet,
                "note_ref": n_res["ref"],
                "confidence": 0.9,
            })

    if risk_sigs:
        import copy

        from src.engine.allocation_cost import VerifiedSignal, solve_milp_optimum
        ctx_sig = copy.deepcopy(session.ctx_cache[conflict_id])
        ctx_sig.verified_signals = [
            VerifiedSignal(s["order_id"], s["type"], s["evidence"], float(s["confidence"]))
            for s in risk_sigs
        ]
        opt1_allocs = solve_milp_optimum(ctx_sig)["allocations"]
    else:
        opt1_allocs = b_res["solver_optimum"]["allocations"]
    opt2_allocs = b_res["fcfs"]["allocations"]
    e1 = session.evaluate_allocation(conflict_id, {"option_id": "O1", "allocations": opt1_allocs}, risk_sigs)
    e2 = session.evaluate_allocation(conflict_id, {"option_id": "O2", "allocations": opt2_allocs}, risk_sigs)

    options = [
        {
            "option_id": "O1",
            "label": "Solver optimum allocation",
            "allocations": opt1_allocs,
            "evaluation_ref": e1["ref"],
            "total_cost": e1["total_cost"],
            "needs_planner_confirmation": e1.get("needs_planner_confirmation", []),
            "risks": [],
        },
        {
            "option_id": "O2",
            "label": "FCFS heuristic allocation",
            "allocations": opt2_allocs,
            "evaluation_ref": e2["ref"],
            "total_cost": e2["total_cost"],
            "needs_planner_confirmation": e2.get("needs_planner_confirmation", []),
            "risks": [],
        },
    ]

    rec_id = "O1"
    assumptions = ["Indicative planning figures only, not promise dates."]
    if risk_sigs:
        assumptions.append("risk_signal_used")
    if e1.get("needs_planner_confirmation") and not e2.get("needs_planner_confirmation"):
        # Also evaluate committable solver optimum as O3 and recommend it
        opt3_allocs = b_res["solver_optimum_committable"]["allocations"]
        e3 = session.evaluate_allocation(conflict_id, {"option_id": "O3", "allocations": opt3_allocs}, risk_sigs)
        options.append({
            "option_id": "O3",
            "label": "Lowest-cost committable (no pending customer approval)",
            "allocations": opt3_allocs,
            "evaluation_ref": e3["ref"],
            "total_cost": e3["total_cost"],
            "needs_planner_confirmation": [],
            "risks": [],
        })
        rec_id = "O3"
        assumptions.append("substitute_needs_approval_alternative_safer")

    rationale = (
        f"Option {rec_id} achieves an indicative planning cost of {next(o['total_cost'] for o in options if o['option_id'] == rec_id)} "
        f"[{e1['ref']}] compared to FCFS baseline {b_res['fcfs']['total_cost']} [{b_res['ref']}]. "
        f"These figures are indicative planning metrics, not promise dates."
    )
    if t_res.get("missing_commercial_terms_customers"):
        assumptions.append(f"Missing commercial terms for {t_res['missing_commercial_terms_customers']}.")

    rec = {
        "conflict_id": conflict_id,
        "options": options,
        "recommended_option": rec_id,
        "risk_signals": risk_sigs,
        "rationale": rationale,
        "confidence": 0.95,
        "assumptions": assumptions,
    }
    sub_res = session.submit_recommendation(rec)
    return {
        "conflict_id": conflict_id,
        "proposal_id": sub_res.get("proposal_id"),
        "status": sub_res.get("status", "failed"),
        "recommendation": rec,
        "baselines": session.baselines_cache.get(conflict_id, {}),
        "verifier_report": session.last_verifier_report,
        "model_id": None,
        "llm_calls": 0,
        "repair_count": 0,
    }


def _record_run_stats(proposal_id: str | None, model_id: str | None, llm_calls: int, repair_count: int, duration_ms: int) -> None:
    if not proposal_id:
        return
    from src.data.backend import is_hybrid

    if is_hybrid():
        from src.data import allocation_hybrid

        allocation_hybrid.update_proposal(proposal_id, model_id=model_id, llm_calls=llm_calls, repair_count=repair_count,
                                          duration_ms=duration_ms)
        return
    with get_inv_connection() as conn, conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            UPDATE scm.allocation_proposals
            SET model_id = %s, llm_calls = %s, repair_count = %s, duration_ms = %s
            WHERE proposal_id = %s;
            """,
            (model_id, llm_calls, repair_count, duration_ms, proposal_id),
        )


def _run_fast(conflict_id: str, eval_date: date, t0: float) -> dict[str, Any]:
    """Fast mode: code builds and prices the options; two short AI calls read the notes and choose."""
    settings = get_settings()
    session = AllocationToolSession(
        as_of_date=eval_date,
        mode="agent",
        model_id=settings.domo_model_id,
        prompt_version=FAST_PROMPT_VERSION,
    )
    try:
        res = run_fast_allocation(session, conflict_id)
    except LLMUnavailableError as exc:
        # The AI is down: fall back to the solver-backed deterministic run rather than leave the conflict open.
        logger.warning(f"AI unavailable for {conflict_id}; using deterministic allocation: {exc}")
        det = AllocationToolSession(as_of_date=eval_date, mode="deterministic", model_id=None,
                                    prompt_version=ALLOCATION_PROMPT_VERSION)
        res = _run_deterministic_allocation(det, conflict_id)
        res["duration_ms"] = int((time.perf_counter() - t0) * 1000)
        return res
    except Exception as exc:
        rev_id = _enqueue_review_failure(conflict_id, [str(exc)])
        raise RuntimeError(f"Allocation agent failed for {conflict_id} (review {rev_id}): {exc}") from exc

    res["duration_ms"] = int((time.perf_counter() - t0) * 1000)
    res["model_id"] = settings.domo_model_id
    if res.get("proposal_id"):
        _record_run_stats(res["proposal_id"], settings.domo_model_id, res["llm_calls"], res["repair_count"], res["duration_ms"])
    elif res["status"] not in ("pending_approval", "needs_information"):
        res["review_id"] = _enqueue_review_failure(conflict_id, res.get("errors") or ["Recommendation failed verification."])
        res["status"] = "failed_verification"
    return res


def run_allocation_for_conflict(
    conflict_id: str,
    as_of_date: date | None = None,
    no_llm: bool = False,
) -> dict[str, Any]:
    """Run Scarce Material Allocation Agent for one conflict_id."""
    settings = get_settings()
    eval_date = as_of_date or current_plant_date(settings.default_plant_id)
    t0 = time.perf_counter()

    token = settings.get_domo_token_value().strip()
    instance = settings.domo_instance.strip()
    if no_llm or not (token and instance):
        session = AllocationToolSession(
            as_of_date=eval_date,
            mode="deterministic",
            model_id=None,
            prompt_version=ALLOCATION_PROMPT_VERSION,
        )
        res = _run_deterministic_allocation(session, conflict_id)
        res["duration_ms"] = int((time.perf_counter() - t0) * 1000)
        return res

    if settings.allocation_agent_mode == "fast":
        return _run_fast(conflict_id, eval_date, t0)

    session = AllocationToolSession(
        as_of_date=eval_date,
        mode="agent",
        model_id=settings.domo_model_id,
        prompt_version=ALLOCATION_PROMPT_VERSION,
    )
    state: dict[str, Any] = {
        "submit_attempts": 0,
        "repair_count": 0,
        "final_recommendation": None,
        "submit_result": None,
    }
    tools = _build_allocation_tools(session, state)

    llm = DomoChatModel(
        domo_instance=instance,
        domo_developer_token=settings.domo_developer_token,
        domo_model_id=settings.domo_model_id,
        temperature=settings.temperature,
        timeout=max(180.0, float(settings.llm_timeout_seconds)),
        max_retries=settings.llm_max_retries,
    )

    agent = create_react_agent(
        model=llm,
        tools=tools,
        prompt=ALLOCATION_SYSTEM_PROMPT,
    )

    user_prompt = (
        f"Evaluate scarce material conflict '{conflict_id}' as of {eval_date.isoformat()}. "
        f"Follow the mandatory tool procedure in order, evaluate 2 to 4 options using evaluate_allocation, "
        f"and submit the verified recommendation via submit_recommendation."
    )

    try:
        resp = agent.invoke(
            {"messages": [HumanMessage(content=user_prompt)]},
            config={"recursion_limit": 45},
        )
    except Exception as e:
        duration_ms = int((time.perf_counter() - t0) * 1000)
        logger.error(f"Allocation agent failed for {conflict_id}: {e}", extra={"conflict_id": conflict_id})
        rev_id = _enqueue_review_failure(conflict_id, [str(e)])
        raise RuntimeError(f"Allocation agent failed for {conflict_id} (review {rev_id}): {e}") from e

    duration_ms = int((time.perf_counter() - t0) * 1000)
    messages = resp.get("messages", [])

    ai_msgs = [m for m in messages if isinstance(m, AIMessage)]
    llm_calls = len(ai_msgs)
    model_id = None
    for m in ai_msgs:
        mid_meta = getattr(m, "response_metadata", {}).get("modelId")
        if mid_meta:
            model_id = mid_meta
            break

    # Check if submit_recommendation succeeded
    sub_res = state.get("submit_result")
    if not sub_res and ai_msgs:
        # Try extracting JSON from final message and running submit_recommendation once if agent forgot to call it
        try:
            raw_txt = extract_first_json_object(str(ai_msgs[-1].content))
            parsed_rec = json.loads(raw_txt)
            sub_res = session.submit_recommendation(parsed_rec)
            if sub_res.get("valid") or sub_res.get("needs_information"):
                state["final_recommendation"] = parsed_rec
                state["submit_result"] = sub_res
        except (ValueError, json.JSONDecodeError, TypeError) as exc:
            logger.debug(f"Could not auto-submit final message JSON for {conflict_id}: {exc}")

    if not state.get("submit_result"):
        errs = (session.last_verifier_report or {}).get("errors", ["Agent did not produce a verified recommendation."])
        rev_id = _enqueue_review_failure(conflict_id, errs)
        return {
            "conflict_id": conflict_id,
            "proposal_id": None,
            "review_id": rev_id,
            "status": "failed_verification",
            "errors": errs,
            "model_id": model_id,
            "llm_calls": llm_calls,
            "repair_count": state["repair_count"],
            "duration_ms": duration_ms,
        }

    prop_id = state["submit_result"].get("proposal_id")
    if prop_id:
        _record_run_stats(prop_id, model_id, llm_calls, state["repair_count"], duration_ms)

    return {
        "conflict_id": conflict_id,
        "proposal_id": prop_id,
        "status": state["submit_result"].get("status"),
        "recommendation": state.get("final_recommendation"),
        "baselines": session.baselines_cache.get(conflict_id, {}),
        "verifier_report": session.last_verifier_report,
        "model_id": model_id,
        "llm_calls": llm_calls,
        "repair_count": state["repair_count"],
        "duration_ms": duration_ms,
        "tool_trace": session.tool_trace,
    }


def run_allocation_scan_and_propose(
    plant_id: str | None = None,
    as_of_date: date | None = None,
    trigger: str = "scheduled_scan",
    material_filter: str | None = None,
    order_filter: str | None = None,
    no_llm: bool = False,
) -> list[dict[str, Any]]:
    """Detect conflicts and run allocation agent for any newly open conflicts."""
    eval_date = as_of_date or current_plant_date(plant_id)
    conflicts = detect_conflicts(
        plant_id=plant_id,
        as_of=eval_date,
        trigger=trigger,
        material_filter=material_filter,
        order_filter=order_filter,
        persist=True,
    )
    if trigger == "scheduled_scan":
        unhandled = sum(1 for c in conflicts if c.get("is_new"))
        if unhandled > 0:
            logger.warning(
                f"Safety-net scheduled_scan found {unhandled} conflict(s) NOT already handled by the event path.",
                extra={"trigger": "scheduled_scan", "total_conflicts": len(conflicts), "unhandled_conflicts": unhandled},
            )
        else:
            logger.info(
                f"Safety-net scheduled_scan checked {len(conflicts)} conflict(s); 0 unhandled event gaps.",
                extra={"trigger": "scheduled_scan", "total_conflicts": len(conflicts), "unhandled_conflicts": 0},
            )
    ids = [c["conflict_id"] for c in conflicts]
    existing: dict[str, dict[str, Any]] = {}
    from src.data.backend import is_hybrid

    if ids and is_hybrid():
        from src.data import allocation_hybrid

        for cid in ids:
            act = allocation_hybrid.proposals_for_conflict(cid, ("pending_approval", "needs_information"))
            if act:
                existing[cid] = act[0]
    elif ids:
        with get_inv_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT DISTINCT ON (conflict_id) conflict_id, proposal_id, status
                FROM scm.allocation_proposals
                WHERE conflict_id = ANY(%s)
                  AND status IN ('pending_approval', 'needs_information')
                ORDER BY conflict_id, created_at DESC;
                """,
                (ids,),
            )
            existing = {r["conflict_id"]: r for r in cur.fetchall()}

    results: list[dict[str, Any] | None] = [None] * len(conflicts)
    todo: list[tuple[int, str]] = []
    for i, conf in enumerate(conflicts):
        cid = conf["conflict_id"]
        prior = existing.get(cid)
        # Skip if already has active pending_approval proposal and wasn't newly opened
        if prior and not conf.get("is_new"):
            results[i] = {"conflict_id": cid, "proposal_id": prior["proposal_id"], "status": prior["status"], "reused_existing": True}
        else:
            todo.append((i, cid))

    def one(cid: str) -> dict[str, Any]:
        try:
            return run_allocation_for_conflict(cid, as_of_date=eval_date, no_llm=no_llm)
        except Exception as exc:  # one bad conflict must not stop the others
            logger.error(f"Allocation failed for {cid}: {exc}", extra={"conflict_id": cid})
            return {"conflict_id": cid, "proposal_id": None, "status": "failed", "errors": [str(exc)]}

    # Conflicts are independent (each one's orders and material are its own), so they run side by side.
    workers = min(get_settings().allocation_parallel_workers, max(1, len(todo)))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="alloc") as pool:
        futures = {pool.submit(one, cid): i for i, cid in todo}
        for fut, i in futures.items():
            results[i] = fut.result()
    return [r for r in results if r is not None]
