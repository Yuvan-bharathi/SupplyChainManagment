"""LangGraph ReAct Inventory Agent implementation.

Orchestrates inventory checks across Finished Goods and Raw Material BOMs
with in-code tool-order guards, Domo AI Services LLM integration, and
deterministic fallback mode (--no-llm).
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from langchain_core.messages import (
    AIMessage,
    HumanMessage,
)
from langchain_core.tools import StructuredTool
from langgraph.prebuilt import create_react_agent

from src.agent.domo_llm import DomoChatModel
from src.agent.prompts import INVENTORY_SYSTEM_PROMPT
from src.agent.schemas import InventoryCheckRequest, InventoryResult
from src.config import get_settings
from src.data.backend import is_hybrid
from src.logging_setup import setup_logger
from src.mcp_servers.inventory_server import (
    check_bom_availability,
    check_finished_goods,
    get_inv_connection,
    get_inventory_result,
    load_order_lines,
    preflight_order_eligibility,
    record_shortfall,
    reserve_stock,
)

logger = setup_logger("inventory_agent")
settings = get_settings()

TOOL_SEQUENCE = [
    "load_order_lines",
    "check_finished_goods",
    "check_bom_availability",
    "reserve_stock",
    "record_shortfall",
    "get_inventory_result",
]


class ToolOrderGuard:
    """State machine enforcing strict tool invocation ordering.
    
    Order:
      1. load_order_lines
      2. check_finished_goods
      3. check_bom_availability
      4. reserve_stock
      5. record_shortfall
      6. get_inventory_result
      
    Permits jumping to get_inventory_result when early exceptions occur (e.g. unmapped product).
    """

    def __init__(self, dry_run: bool = False):
        self.current_step = 0
        self.dry_run = dry_run
        self.plan_id: str | None = None
        self.has_exception = False
        self.tools_called: list[str] = []

    def validate_and_advance(self, tool_name: str, **kwargs: Any) -> str | None:
        """Validate if tool_name is permitted at current stage.
        
        Returns None if permitted, or error message string if violated.
        """
        self.tools_called.append(tool_name)
        expected = TOOL_SEQUENCE[self.current_step] if self.current_step < len(TOOL_SEQUENCE) else "final_answer"

        # Allow get_inventory_result early if exception occurred
        if tool_name == "get_inventory_result" and (self.has_exception or self.current_step >= 2):
            self.current_step = len(TOOL_SEQUENCE)
            return None

        # Allow skipping reserve_stock in dry_run mode or if advancing to record_shortfall
        if tool_name == "record_shortfall" and self.current_step == 3:
            self.current_step = 4
            return None

        # Normal sequence match
        if tool_name == expected:
            self.current_step += 1
            return None

        return (
            f"Tool order violation: attempted to call '{tool_name}' at step {self.current_step + 1}. "
            f"Expected next tool is '{expected}'. Follow strict sequence: "
            f"load_order_lines -> check_finished_goods -> check_bom_availability -> "
            f"reserve_stock -> record_shortfall -> get_inventory_result."
        )


def build_guarded_tools(
    guard: ToolOrderGuard,
    force: bool = False,
    skip_ladder_steps: list[str] | None = None,
) -> list[StructuredTool]:
    """Wrap raw inventory functions in LangChain StructuredTools with order guard checks."""

    def guarded_load(
        order_id: str,
        source: str = "dataset",
        plant_id: str | None = None,
        request_id: str | None = None,
        trigger: str = "new_order",
        as_of: str | None = None,
        dry_run: bool = False,
    ) -> str:
        err = guard.validate_and_advance("load_order_lines")
        if err:
            return json.dumps({"error": err})
        res = load_order_lines(
            order_id=order_id,
            source=source,
            plant_id=plant_id,
            request_id=request_id,
            trigger=trigger,
            as_of=as_of,
            dry_run=dry_run,
            force=force,
            enable_ladder=True,
            skip_ladder_steps=skip_ladder_steps,
        )
        guard.plan_id = res.get("plan_id")
        if res.get("status") == "exception" or res.get("has_unmapped_products"):
            guard.has_exception = True
        return json.dumps(res)

    def guarded_fg(plan_id: str) -> str:
        err = guard.validate_and_advance("check_finished_goods")
        if err:
            return json.dumps({"error": err})
        res = check_finished_goods(plan_id=plan_id)
        if res.get("status") == "exception":
            guard.has_exception = True
        return json.dumps(res)

    def guarded_bom(plan_id: str) -> str:
        err = guard.validate_and_advance("check_bom_availability")
        if err:
            return json.dumps({"error": err})
        res = check_bom_availability(plan_id=plan_id)
        if res.get("status") == "exception":
            guard.has_exception = True
        return json.dumps(res)

    def guarded_reserve(plan_id: str) -> str:
        err = guard.validate_and_advance("reserve_stock")
        if err:
            return json.dumps({"error": err})
        res = reserve_stock(plan_id=plan_id)
        return json.dumps(res)

    def guarded_shortfall(plan_id: str) -> str:
        err = guard.validate_and_advance("record_shortfall")
        if err:
            return json.dumps({"error": err})
        res = record_shortfall(plan_id=plan_id)
        return json.dumps(res)

    def guarded_result(plan_id: str, explanation: str = "") -> str:
        err = guard.validate_and_advance("get_inventory_result")
        if err:
            return json.dumps({"error": err})
        res = get_inventory_result(plan_id=plan_id, explanation=explanation)
        return json.dumps(res)

    return [
        StructuredTool.from_function(
            func=guarded_load,
            name="load_order_lines",
            description="Step 1: Load and map order lines from source (dataset or intake). Returns plan_id.",
        ),
        StructuredTool.from_function(
            func=guarded_fg,
            name="check_finished_goods",
            description="Step 2: Check FG stock availability for the plan. Call with plan_id.",
        ),
        StructuredTool.from_function(
            func=guarded_bom,
            name="check_bom_availability",
            description="Step 3: Check Raw Material BOM availability for unfulfilled quantities. Call with plan_id.",
        ),
        StructuredTool.from_function(
            func=guarded_reserve,
            name="reserve_stock",
            description="Step 4: Create soft reservations for FG and Lot A materials. Call with plan_id.",
        ),
        StructuredTool.from_function(
            func=guarded_shortfall,
            name="record_shortfall",
            description="Step 5: Record shortage alerts and replenishment proposals for Lot B. Call with plan_id.",
        ),
        StructuredTool.from_function(
            func=guarded_result,
            name="get_inventory_result",
            description="Step 6: Assemble final InventoryResult contract and audit record. Call with plan_id and optional explanation.",
        ),
    ]


def run_deterministic_check(request: InventoryCheckRequest, force: bool = False) -> InventoryResult:
    """Run strict deterministic inventory evaluation without calling LLM."""
    t0 = time.perf_counter()
    req_id = request.request_id or f"REQ-{uuid.uuid4().hex[:12].upper()}"

    # Step 1: Load order lines
    load_res = load_order_lines(
        order_id=request.order_id,
        source=request.source,
        plant_id=request.plant_id,
        request_id=req_id,
        trigger=request.trigger,
        as_of=request.as_of,
        dry_run=request.dry_run,
        force=force,
        enable_ladder=True,
        skip_ladder_steps=list(getattr(request, "skip_ladder_steps", []) or []),
    )
    plan_id = load_res["plan_id"]
    if load_res.get("status") == "already_executed" and load_res.get("existing_result"):
        return InventoryResult.model_validate(load_res["existing_result"])

    # If exception occurred at load stage (e.g. unmapped product or missing order)
    if load_res.get("status") == "exception" or load_res.get("has_unmapped_products"):
        res = get_inventory_result(plan_id=plan_id, explanation="Exception encountered during order line loading.")
        res["mode"] = "deterministic"
        duration_ms = int((time.perf_counter() - t0) * 1000)
        _update_run_duration(req_id, duration_ms)
        return InventoryResult.model_validate(res)

    try:
        # Step 2: Check FG
        fg_res = check_finished_goods(plan_id=plan_id)

        # Step 3: Check BOM
        bom_res = check_bom_availability(plan_id=plan_id)

        # Step 4: Reserve stock (if not dry_run)
        reserve_stock(plan_id=plan_id)

        # Step 5: Record shortfall
        record_shortfall(plan_id=plan_id)

        # Step 6: Get final result
        result_dict = get_inventory_result(plan_id=plan_id)
        result_dict["mode"] = "deterministic"
        duration_ms = int((time.perf_counter() - t0) * 1000)
        _update_run_duration(req_id, duration_ms)
        return InventoryResult.model_validate(result_dict)
    except Exception as exc:
        duration_ms = int((time.perf_counter() - t0) * 1000)
        _record_error_run(request, str(exc), duration_ms)
        raise


def _update_run_duration(request_id: str, duration_ms: int) -> None:
    """Update execution duration on the recorded run."""
    if is_hybrid():
        from src.data import inventory_hybrid

        inventory_hybrid.update_run_duration(request_id, duration_ms)
        return
    try:
        with get_inv_connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE scm.inventory_check_runs SET duration_ms = %s WHERE request_id = %s;",
                        (duration_ms, request_id),
                    )
    except Exception as e:
        logger.warning(f"Failed to update duration for run {request_id}: {e}")


def _record_error_run(request: InventoryCheckRequest, error_msg: str, duration_ms: int) -> None:
    """Record an error run in scm.inventory_check_runs if execution fails completely."""
    if is_hybrid():
        from src.data import inventory_hybrid

        try:
            inventory_hybrid.record_error_run(
                request.order_id, request.request_id or f"REQ-ERR-{uuid.uuid4().hex[:10].upper()}", request.trigger,
                "agent" if not getattr(request, "no_llm", False) else "deterministic", error_msg, duration_ms)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Failed to record error run: {e}")
        return
    try:
        run_id = f"RUN-ERR-{uuid.uuid4().hex[:12].upper()}"
        with get_inv_connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO scm.inventory_check_runs (
                            run_id, request_id, order_id, trigger, mode, overall_route,
                            result, duration_ms, created_at
                        )
                        VALUES (%s, %s, %s, %s, %s, 'exception', %s, %s, NOW())
                        ON CONFLICT (request_id) DO UPDATE
                        SET overall_route = 'exception',
                            duration_ms = EXCLUDED.duration_ms,
                            result = EXCLUDED.result;
                        """,
                        (
                            run_id,
                            request.request_id,
                            request.order_id,
                            request.trigger,
                            "agent" if not getattr(request, "no_llm", False) else "deterministic",
                            json.dumps({"error": error_msg, "status": "failed"}),
                            duration_ms,
                        ),
                    )
    except Exception as e:
        logger.warning(f"Failed to record error run: {e}")


def run_inventory_check(
    request: InventoryCheckRequest,
    no_llm: bool = False,
    force: bool = False,
) -> InventoryResult:
    """Execute complete inventory check workflow for Order Orchestrator contract.
    
    Args:
        request: Validated InventoryCheckRequest payload.
        no_llm: If True, bypasses LLM and runs strictly deterministic tools.
        force: Explicit CLI-only override for status eligibility gate.
        
    Returns:
        Structured, validated InventoryResult object.
    """
    preflight_order_eligibility(request.order_id, request.source, force=force)
    t0 = time.perf_counter()
    use_no_llm = no_llm or getattr(request, "no_llm", False)

    # Check if Domo LLM credentials exist
    token = settings.get_domo_token_value().strip()
    instance = settings.domo_instance.strip()

    if use_no_llm or not (token and instance):
        if not (token and instance) and not use_no_llm:
            logger.warning("DOMO credentials missing. Falling back to deterministic mode.")
        return run_deterministic_check(request, force=force)

    # Run with Domo AI Services LLM
    guard = ToolOrderGuard(dry_run=request.dry_run)
    tools = build_guarded_tools(
        guard,
        force=force,
        skip_ladder_steps=list(getattr(request, "skip_ladder_steps", []) or []),
    )
    llm = DomoChatModel(
        domo_instance=instance,
        domo_developer_token=settings.domo_developer_token,
        domo_model_id=settings.domo_model_id,
        temperature=settings.temperature,
        timeout=float(settings.llm_timeout_seconds),
        max_retries=settings.llm_max_retries,
    )

    agent = create_react_agent(
        model=llm,
        tools=tools,
        prompt=INVENTORY_SYSTEM_PROMPT,
    )

    user_prompt = (
        f"Check inventory for order {request.order_id} (source={request.source}, "
        f"plant_id={request.plant_id or ''}, "
        f"dry_run={str(request.dry_run).lower()}, request_id={request.request_id}, "
        f"trigger={request.trigger}, as_of={request.as_of or ''}). "
        f"Call the tools in order and provide the final answer."
    )

    try:
        resp = agent.invoke({"messages": [HumanMessage(content=user_prompt)]})
        duration_ms = int((time.perf_counter() - t0) * 1000)

        # Extract explanation from final message
        explanation = ""
        messages = resp.get("messages", [])
        if messages:
            last_msg = messages[-1]
            if isinstance(last_msg, AIMessage):
                try:
                    data = json.loads(last_msg.content)
                    explanation = data.get("final_answer", last_msg.content)
                except Exception:
                    explanation = str(last_msg.content)

        # Fetch finalized result from plan_id
        plan_id = guard.plan_id
        if not plan_id:
            raise RuntimeError("Agent completed without creating an inventory check plan.")

        result_dict = get_inventory_result(plan_id=plan_id, explanation=explanation)
        result_dict["mode"] = "agent"
        _update_run_duration(request.request_id, duration_ms)
        return InventoryResult.model_validate(result_dict)

    except Exception as e:
        duration_ms = int((time.perf_counter() - t0) * 1000)
        logger.error(f"Inventory Agent LLM run failed: {e}")
        _record_error_run(request, str(e), duration_ms)
        raise
