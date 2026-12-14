"""What-if simulator data access on the hybrid backend (read-only over Redis + the manufacturing360 snapshot).

Results are stored in the ``simulation_runs`` document store for audit, as ``scm.simulation_runs`` was.
"""

from __future__ import annotations

from typing import Any

from src.data.factory import get_date_proposal_store, get_doc_store, get_inventory_store, get_order_store
from src.data.redis_orders import order_code

_ACTIVE_PROPOSALS = ("confirmed", "ready_for_review", "provisional", "needs_planner_attention")


def proposal_rows() -> list[dict[str, Any]]:
    orders = {order_code(o): o for o in get_order_store().list_orders()}
    out = []
    for p in get_date_proposal_store().recent(limit=100_000, statuses=_ACTIVE_PROPOSALS):
        o = orders.get(p["order_id"])
        if o is None or (o.get("status") or "") in ("cancelled", "rejected"):
            continue
        out.append({"order_id": p["order_id"], "status": p["status"], "lots": p.get("lots"),
                    "complete_date": p.get("override_delivery_date") or p.get("complete_delivery_date"),
                    "requested_date": (p.get("requested_dates") or {}).get("order_requested_date"),
                    "total_amount": o.get("total_amount"), "customer_id": o.get("customer_id"),
                    "client_name": o.get("client_name")})
    return out


def donor_rows(product_id: str, plant_id: str) -> list[dict[str, Any]]:
    inv = get_inventory_store()
    fg = {str(r["fg_stock_id"]): r for r in inv.fg_rows(plant_id) if r["product_id"] == product_id}
    out = []
    for o in get_order_store().list_orders():
        code = order_code(o)
        for r in inv.reservations_for_order(code, active_only=True, soft_only=True):
            if r["kind"] == "fg" and str(r["fg_stock_id"]) in fg:
                out.append({"reservation_id": r["reservation_id"], "order_id": code, "quantity": r["quantity"],
                            "priority": o.get("priority"), "need_date": o.get("requested_date") or None})
    return out


def order_item(order_id: str, item_id: str) -> dict[str, Any] | None:
    o = get_order_store().get(order_id)
    if not o:
        return None
    from src.data.views_hybrid import item_product_resolver

    it = next((i for i in o.get("items") or [] if i["item_id"] == item_id), None)
    if it is None:
        return None
    return {"plant_id": o.get("plant_id"), "product_id": item_product_resolver()(o, it) or it.get("product_id"),
            "quantity": it["quantity"]}


def save(sim_id: str, scenario: dict[str, Any], result: dict[str, Any], requested_by: str, duration_ms: int) -> None:
    get_doc_store("simulation_runs").put(sim_id, {"simulation_id": sim_id, "scenario": scenario, "result": result,
                                                  "requested_by": requested_by, "duration_ms": duration_ms})


def get(sim_id: str) -> dict[str, Any] | None:
    return get_doc_store("simulation_runs").get(sim_id)
