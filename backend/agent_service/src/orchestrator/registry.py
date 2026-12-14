"""Pluggable agent registry for the Order Orchestrator.

Wires Inventory Agent + real RFQ, Dummy Production Planning, and Transport agents behind
the pluggable `AGENT_REGISTRY` contract so unit tests or future planners can still swap
handlers via `register_agent`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from src.agent.inventory_agent import run_inventory_check
from src.agent.schemas import InventoryCheckRequest
from src.agents.planning.provider import PlanningRequest, get_planning_provider
from src.agents.rfq.agent import run_rfq_agent
from src.agents.rfq.schemas import RFQRequest
from src.agents.transport.agent import TransportRequest, plan_transport
from src.platform.llm import start_usage_scope
from src.platform.observability import span

AgentCallable = Callable[[dict[str, Any]], dict[str, Any]]


def _call_inventory_agent(payload: dict[str, Any]) -> dict[str, Any]:
    req_dict = dict(payload.get("request") or payload)
    no_llm = bool(payload.get("no_llm", False) or req_dict.get("no_llm", False))
    force = bool(payload.get("force", False))
    req_dict["no_llm"] = no_llm
    req = InventoryCheckRequest.model_validate(req_dict)
    result = run_inventory_check(req, no_llm=no_llm, force=force)
    return result.model_dump()


def _call_rfq_agent(payload: dict[str, Any]) -> dict[str, Any]:
    req_dict = dict(payload)
    if payload.get("no_llm") and not req_dict.get("mode"):
        req_dict["mode"] = "deterministic"
    req = RFQRequest.model_validate(req_dict)
    resp = run_rfq_agent(req)
    return resp.model_dump()


def _call_planning_agent(payload: dict[str, Any]) -> dict[str, Any]:
    req = PlanningRequest.model_validate(payload)
    provider = get_planning_provider()
    resp = provider.plan(req)
    return resp.model_dump()


def _call_transport_agent(payload: dict[str, Any]) -> dict[str, Any]:
    req_dict = dict(payload)
    if "origin" not in req_dict:
        req_dict["origin"] = req_dict.get("fg_origin_warehouse_id") or req_dict.get("plant_id") or "P01"
    if "ready_to_ship_date" not in req_dict and "ready_to_ship" in req_dict:
        req_dict["ready_to_ship_date"] = req_dict["ready_to_ship"]
    if "mode" not in req_dict:
        req_dict["mode"] = "plan"
    req = TransportRequest.model_validate(req_dict)
    resp = plan_transport(req)
    return resp.model_dump()


AGENT_REGISTRY: dict[str, AgentCallable] = {
    "inventory": _call_inventory_agent,
    "rfq": _call_rfq_agent,
    "procurement_rfq": _call_rfq_agent,
    "production_planning": _call_planning_agent,
    "transport": _call_transport_agent,
}


def register_agent(name: str, fn: AgentCallable) -> None:
    """Register or replace an agent handler in the orchestrator registry."""
    AGENT_REGISTRY[name] = fn


def invoke_registered_agent(agent_name: str, request_payload: dict[str, Any]) -> dict[str, Any]:
    """Call a registered agent by name."""
    fn = AGENT_REGISTRY.get(agent_name)
    if fn is None:
        raise ValueError(f"Unknown orchestrator agent '{agent_name}' in AGENT_REGISTRY.")
    # Fresh per-call LLM usage scope; _record_agent_call persists the totals onto scm.agent_calls.
    start_usage_scope()
    with span(f"agent.{agent_name}", agent=agent_name, order_id=str(request_payload.get("order_id") or "")):
        return fn(request_payload)
