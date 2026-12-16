from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query, Request

from app.data.data_store import RelationalDataStore
from app.middleware.context import (
    HttpError,
    RequestContext,
    assert_permission,
    resolve_query_plant_scope,
    resolve_request_context,
)
from app.services.platform_service import PlatformService


@dataclass
class ScopedDeps:
    ctx: RequestContext
    plant_id: Optional[str]
    page: int
    limit: int
    service: PlatformService
    store: RelationalDataStore


def _get_store(request: Request) -> RelationalDataStore:
    return request.app.state.store


def _get_service(request: Request) -> PlatformService:
    return request.app.state.service


_ROUTE_TABLE_DEPS: Dict[str, tuple[str, ...]] = {
    "/api/v1/me": ("users_and_roles", "user_plants", "tenants"),
    "/api/v1/workspaces": ("users_and_roles", "user_plants", "tenants"),
    "/api/v1/me/notifications": ("notifications",),
    "/api/v1/orders": (
        "customer_orders",
        "customers",
        "order_items",
        "finance_checks",
        "shortage_impacts",
    ),
    "/api/v1/orders/{order_id}/fulfilment": (
        "customer_orders",
        "order_items",
        "order_fulfilment_schedules",
        "order_changes",
        "approval_requests",
        "shipments",
        "shipment_packages",
    ),
    "/api/v1/inventory/summary": (
        "inventory_stock",
        "materials",
        "material_policies",
        "stock_reservations",
    ),
    "/api/v1/inventory/shortages": ("shortage_alerts", "shortage_impacts", "materials", "customer_orders"),
    "/api/v1/inventory/ledger": ("inventory_movements", "materials"),
    "/api/v1/inventory/transfers": ("transfer_proposals", "materials"),
    "/api/v1/procurement/rfqs": (
        "rfqs",
        "rfq_suppliers",
        "supplier_quotes",
        "award_decisions",
        "purchase_orders",
        "purchase_order_lines",
        "suppliers",
        "supplier_scorecards",
        "materials",
        "users_and_roles",
    ),
    "/api/v1/procurement/purchase-orders": ("purchase_orders", "purchase_order_lines", "suppliers", "approval_requests"),
    "/api/v1/approvals/assigned": ("approval_requests", "approval_steps", "sla_policies", "users_and_roles"),
    "/api/v1/approvals/department": ("approval_requests", "approval_steps", "sla_policies", "users_and_roles"),
    "/api/v1/approvals/delegations": ("approval_delegations", "users_and_roles"),
    "/api/v1/inbound/receipts": ("goods_receipt_notes", "grn_lines", "qc_inspections", "purchase_orders", "suppliers", "inventory_movements"),
    "/api/v1/inbound/asns": ("asns", "asn_lines", "purchase_orders", "suppliers"),
    "/api/v1/logistics/shipments": ("shipments", "customer_orders", "customers", "carriers", "proof_of_delivery", "eway_bills"),
    "/api/v1/logistics/shipments/{shipment_id}": ("shipments", "carriers", "eway_bills", "proof_of_delivery", "tracking_events", "shipment_packages"),
    "/api/v1/logistics/pod/{pod_id}": ("proof_of_delivery", "shipments"),
    "/api/v1/exceptions": ("workflow_exceptions", "workflows"),
    "/api/v1/suppliers": ("suppliers", "supplier_scorecards"),
    "/api/v1/production/readiness": ("work_centers", "production_work_orders", "capacity_calendar", "plants"),
    "/api/v1/admin/overview": ("tenants", "plants", "users_and_roles", "policy_rules", "sla_policies"),
    "/api/v1/returns": ("return_authorizations", "return_items"),
    "/api/v1/returns/{rma_id}": ("return_authorizations", "return_items"),
    "/api/v1/debit-notes": ("debit_notes", "debit_note_adjustments"),
    "/api/v1/debit-notes/{debit_note_id}": ("debit_notes", "debit_note_adjustments"),
}


def get_scoped_deps(
    request: Request,
    plant_id: Optional[str] = Query(default=None),
    page: int = Query(default=1),
    limit: int = Query(default=25),
) -> ScopedDeps:
    store = _get_store(request)
    service = _get_service(request)
    ctx = resolve_request_context(request, store)
    route_path = getattr(request.scope.get("route"), "path", "") or request.url.path
    if request.method == "GET" and route_path in ("/api/v1/orders/{order_id}", "/api/v1/orders/{order_id}/workflow") and request.path_params.get("order_id"):
        store.ensure_order_detail_loaded(ctx.tenant_id, str(request.path_params["order_id"]))
    else:
        required_tables = _ROUTE_TABLE_DEPS.get(route_path) if request.method == "GET" else None
        if required_tables is not None:
            store.ensure_tenant_tables_loaded(ctx.tenant_id, required_tables)
        else:
            store.ensure_tenant_loaded(ctx.tenant_id)
    scoped_plant = resolve_query_plant_scope(ctx, plant_id)
    clamped_page = max(1, page)
    clamped_limit = min(200, max(1, limit))
    return ScopedDeps(
        ctx=ctx,
        plant_id=scoped_plant,
        page=clamped_page,
        limit=clamped_limit,
        service=service,
        store=store,
    )


router = APIRouter(prefix="/api/v1")


# Public Health & Dataset Diagnostic Endpoints
@router.get("/health")
@router.get("/system/dataset-health")
def get_health(request: Request):
    return {"ok": True, "data": _get_service(request).get_health()}


@router.get("/ready")
async def get_readiness(request: Request):
    store = getattr(request.app.state, "store", None)
    if store is None or not getattr(store, "table_meta", None):
        raise HttpError(503, "NOT_READY", "Datastore is not initialized.")
    persistence = getattr(store, "persistence", None)
    backend = "sqlite"
    if hasattr(persistence, "_get_conn"):
        backend = "postgresql"
        try:
            conn = persistence._get_conn()
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
                cur.fetchone()
        except Exception as exc:
            raise HttpError(503, "DB_NOT_READY", "PostgreSQL readiness check failed.") from exc
    elif hasattr(persistence, "db"):
        try:
            persistence.db.execute("SELECT 1;").fetchone()
        except Exception as exc:
            raise HttpError(503, "DB_NOT_READY", "SQLite readiness check failed.") from exc

    from app.services.agent_client import AgentClient, load_agent_config

    agent_info: dict = {"configured": False, "reachable": False}
    cfg = load_agent_config()
    if cfg is not None:
        agent_info["configured"] = True
        try:
            client = AgentClient(cfg, transport=getattr(request.app.state, "agent_transport", None))
            health = await client.health()
            agent_info["reachable"] = True
            agent_info["status"] = health.get("status")
            agent_info["heartbeats"] = health.get("heartbeats") or health.get("workers") or {}
            agent_info["pendingEvents"] = health.get("pending_events")
        except Exception as exc:
            agent_info["error"] = str(exc)

    return {
        "ok": True,
        "data": {
            "status": "ready",
            "persistenceBackend": backend,
            "tablesLoaded": len(store.table_meta),
            "agentApi": agent_info,
        },
    }


# Identity & Workspace
@router.get("/me")
def get_me(deps: ScopedDeps = Depends(get_scoped_deps)):
    return {"ok": True, "data": deps.ctx.to_dict()}


@router.get("/workspaces")
def get_workspaces(deps: ScopedDeps = Depends(get_scoped_deps)):
    plants = [
        p
        for p in deps.store.get_table("plants")
        if p.get("tenant_id") == deps.ctx.tenant_id
    ]
    return {
        "ok": True,
        "data": {
            "tenantId": deps.ctx.tenant_id,
            "plants": plants,
            "allowedPlants": deps.ctx.allowed_plants,
        },
    }


@router.get("/me/notifications")
def get_my_notifications(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "platform.dashboard.view")
    return {"ok": True, "data": deps.service.get_notifications(deps.ctx, deps.plant_id)}


# Dashboard
@router.get("/dashboard")
def get_dashboard(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "platform.dashboard.view")
    return {"ok": True, "data": deps.service.get_dashboard(deps.plant_id, deps.ctx)}


# Orders
@router.get("/orders")
def get_orders(
    status: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "order.view")
    return {
        "ok": True,
        "data": deps.service.get_orders(
            plant_id=deps.plant_id,
            status=status,
            search=search,
            page=deps.page,
            limit=deps.limit,
            ctx=deps.ctx,
        ),
    }


@router.get("/orders/{order_id}")
def get_order_detail(order_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "order.view")
    return {"ok": True, "data": deps.service.get_order_detail(order_id, deps.plant_id, deps.ctx)}


@router.get("/orders/{order_id}/workflow")
def get_order_workflow(order_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "order.view")
    detail = deps.service.get_order_detail(order_id, deps.plant_id, deps.ctx)
    return {
        "ok": True,
        "data": {
            "orderId": detail["id"],
            "workflows": detail["workflows"],
            "statusHistory": detail["statusHistory"],
        },
    }


@router.get("/orders/{order_id}/feasibility")
def get_order_feasibility(order_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "order.view")
    detail = deps.service.get_order_detail(order_id, deps.plant_id, deps.ctx)
    return {
        "ok": True,
        "data": {
            "orderId": detail["id"],
            "feasibilityPlans": detail["feasibilityPlans"],
            "promiseChecks": detail["promiseChecks"],
            "productionWorkOrders": detail["productionWorkOrders"],
        },
    }


@router.get("/orders/{order_id}/fulfilment")
def get_order_fulfilment(order_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "order.view")
    detail = deps.service.get_order_detail(order_id, deps.plant_id, deps.ctx)
    return {
        "ok": True,
        "data": {
            "orderId": detail["id"],
            "schedules": detail["fulfilmentSchedules"],
            "shipments": detail["shipments"],
            "proposals": detail.get("fulfilmentProposals", []),
        },
    }


@router.get("/orders/{order_id}/commitment")
def get_order_commitment(order_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "order.view")
    detail = deps.service.get_order_detail(order_id, deps.plant_id, deps.ctx)
    return {
        "ok": True,
        "data": {
            "orderId": detail["id"],
            "requestedDate": detail["requestedDate"],
            "promisedDate": detail["promisedDate"],
            "approvals": detail["approvals"],
            "promiseChecks": detail["promiseChecks"],
        },
    }


# Inventory
@router.get("/inventory/summary")
def get_inventory_summary(
    deduct_safety_stock: str = Query(default="true"),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "inventory.view")
    deduct = deduct_safety_stock.lower() != "false"
    return {
        "ok": True,
        "data": deps.service.get_inventory_summary(deps.plant_id, deduct, deps.ctx),
    }


@router.get("/inventory/materials/{material_id}")
def get_material_detail(material_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "inventory.batch.view")
    return {
        "ok": True,
        "data": deps.service.get_material_detail(material_id, deps.plant_id, deps.ctx),
    }


@router.get("/inventory/shortages")
def get_shortages(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "inventory.view")
    return {"ok": True, "data": deps.service.get_shortages(deps.plant_id, deps.ctx)}


@router.get("/inventory/ledger")
def get_inventory_ledger(
    material_id: Optional[str] = Query(default=None),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "inventory.ledger.view")
    return {
        "ok": True,
        "data": deps.service.get_inventory_ledger(
            plant_id=deps.plant_id,
            material_id=material_id,
            page=deps.page,
            limit=deps.limit,
            ctx=deps.ctx,
        ),
    }


@router.get("/inventory/transfers")
def get_transfers(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "inventory.view")
    return {"ok": True, "data": deps.service.get_transfers(deps.plant_id, deps.ctx)}


# Procurement
@router.get("/procurement/requisitions")
def get_requisitions(
    status: Optional[str] = Query(default=None),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "rfq.view")
    return {
        "ok": True,
        "data": deps.service.get_requisitions(
            plant_id=deps.plant_id,
            status=status,
            page=deps.page,
            limit=deps.limit,
            ctx=deps.ctx,
        ),
    }


@router.get("/procurement/requisitions/{pr_id}")
def get_requisition_detail(pr_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "rfq.view")
    return {"ok": True, "data": deps.service.get_requisition_detail(pr_id, deps.ctx)}


@router.get("/procurement/replenishment-proposals")
def get_replenishment_proposals(
    status: Optional[str] = Query(default="pending_approval"),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "rfq.view")
    return {
        "ok": True,
        "data": deps.service.get_replenishment_proposals(
            plant_id=deps.plant_id,
            status=status,
            ctx=deps.ctx,
        ),
    }


@router.get("/procurement/contracts")
def get_procurement_contracts(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "rfq.view")
    return {"ok": True, "data": deps.service.get_procurement_contracts(deps.plant_id, deps.ctx)}


@router.get("/warehouse/production-orders")
def get_warehouse_production_orders(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "inventory.view")
    return {"ok": True, "data": deps.service.get_warehouse_production_orders(deps.plant_id, deps.ctx)}


@router.get("/procurement/rfqs")
def get_rfqs(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "rfq.view")
    return {
        "ok": True,
        "data": deps.service.get_rfqs(
            plant_id=deps.plant_id,
            page=deps.page,
            limit=deps.limit,
            ctx=deps.ctx,
        ),
    }


@router.get("/procurement/rfqs/{rfq_id}/quotes")
def get_rfq_quotes(rfq_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "rfq.view")
    return {"ok": True, "data": deps.service.get_rfq_quotes(rfq_id, deps.ctx)}


@router.get("/procurement/purchase-orders")
def get_purchase_orders(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "purchase_order.draft.view")
    return {
        "ok": True,
        "data": deps.service.get_purchase_orders(
            plant_id=deps.plant_id,
            page=deps.page,
            limit=deps.limit,
            ctx=deps.ctx,
        ),
    }


# Approvals & Delegations
@router.get("/approvals/assigned")
def get_assigned_approvals(
    status: Optional[str] = Query(default=None),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "approval.assigned.view")
    return {
        "ok": True,
        "data": deps.service.get_approvals(
            plant_id=deps.plant_id,
            scope="assigned",
            status=status,
            page=deps.page,
            limit=deps.limit,
            ctx=deps.ctx,
        ),
    }


@router.get("/approvals/department")
def get_department_approvals(
    status: Optional[str] = Query(default=None),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "approval.department.view")
    return {
        "ok": True,
        "data": deps.service.get_approvals(
            plant_id=deps.plant_id,
            scope="department",
            status=status,
            page=deps.page,
            limit=deps.limit,
            ctx=deps.ctx,
        ),
    }


@router.get("/approvals/delegations")
def get_delegations(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "approval.assigned.view")
    return {"ok": True, "data": deps.service.get_delegations(deps.plant_id, deps.ctx)}


# Inbound
@router.get("/inbound/receipts")
def get_inbound_receipts(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "grn.view")
    return {
        "ok": True,
        "data": deps.service.get_inbound_receipts(
            plant_id=deps.plant_id,
            page=deps.page,
            limit=deps.limit,
            ctx=deps.ctx,
        ),
    }


@router.get("/inbound/asns")
def get_asns(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "asn.view")
    return {"ok": True, "data": deps.service.get_asns(deps.plant_id, deps.ctx)}


def _serialize_ncr_draft_row(row: Dict[str, Any]) -> Dict[str, Any]:
    lines = json.loads(row.get("lines_json") or "[]")
    return {
        "ncrId": str(row.get("ncr_id") or ""),
        "grnId": str(row.get("grn_id") or ""),
        "revision": int(row.get("revision") or 1),
        "plantId": str(row.get("plant_id") or ""),
        "poId": str(row.get("po_id") or ""),
        "supplierId": str(row.get("supplier_id") or ""),
        "lotId": str(row.get("lot_id") or ""),
        "status": str(row.get("status") or "DRAFT"),
        "approved_by": row.get("approved_by"),
        "assignedRole": str(row.get("assigned_role") or "Quality User"),
        "supplierNotified": bool(row.get("supplier_notified")),
        "lines": lines,
        "rejectedQty": sum(float(l.get("rejected_qty") or 0) for l in lines),
        "createdAt": row.get("created_at"),
        "updatedAt": row.get("updated_at"),
    }


@router.get("/inbound/ncr-drafts")
def get_inbound_ncr_drafts(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "grn.view")
    persistence = getattr(deps.service.store, "persistence", None)
    if persistence is None or not hasattr(persistence, "list_ncr_drafts"):
        return {"ok": True, "data": {"ncrs": []}}
    rows = persistence.list_ncr_drafts(deps.ctx.tenant_id, plant_id=deps.plant_id)
    return {"ok": True, "data": {"ncrs": [_serialize_ncr_draft_row(r) for r in rows]}}


@router.get("/inbound/receipts/{receipt_id}/ncr-draft")
def get_receipt_ncr_draft(receipt_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "grn.view")
    persistence = getattr(deps.service.store, "persistence", None)
    rows = (
        persistence.list_ncr_drafts(deps.ctx.tenant_id, grn_id=receipt_id)
        if persistence is not None and hasattr(persistence, "list_ncr_drafts")
        else []
    )
    if not rows:
        raise HttpError(404, "NCR_DRAFT_NOT_FOUND", f"No NCR draft found for receipt {receipt_id}.")
    return {"ok": True, "data": _serialize_ncr_draft_row(rows[0])}


# Logistics
@router.get("/logistics/shipments")
def get_shipments(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "shipment.view")
    return {
        "ok": True,
        "data": deps.service.get_shipments(
            plant_id=deps.plant_id,
            page=deps.page,
            limit=deps.limit,
            ctx=deps.ctx,
        ),
    }


@router.get("/logistics/shipments/{shipment_id}")
def get_shipment_detail(shipment_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "shipment.view")
    return {
        "ok": True,
        "data": deps.service.get_shipment_detail(shipment_id, deps.plant_id, deps.ctx),
    }


@router.get("/logistics/pod/{pod_id}")
def get_pod_detail(pod_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "pod.review")
    return {"ok": True, "data": deps.service.get_pod_detail(pod_id, deps.plant_id, deps.ctx)}


# Exceptions, Analytics, Suppliers, Production
@router.get("/exceptions")
def get_exceptions(
    status: Optional[str] = Query(default=None),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "exception.view")
    return {
        "ok": True,
        "data": deps.service.get_exceptions(
            plant_id=deps.plant_id,
            status=status,
            page=deps.page,
            limit=deps.limit,
            ctx=deps.ctx,
        ),
    }


@router.get("/analytics/overview")
def get_analytics_overview(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "analytics.view")
    return {"ok": True, "data": deps.service.get_analytics_overview(deps.plant_id, deps.ctx)}


@router.get("/analytics/reconciliation")
def get_analytics_reconciliation(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "analytics.view")
    return {"ok": True, "data": deps.service.get_reconciliation_report(deps.plant_id, deps.ctx)}


@router.get("/suppliers")
def get_suppliers(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "supplier.view")
    return {"ok": True, "data": deps.service.get_suppliers(deps.ctx)}


@router.get("/production/readiness")
def get_production_readiness(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "production_readiness.view")
    return {"ok": True, "data": deps.service.get_production_readiness(deps.plant_id, deps.ctx)}


# Agent Operations, Audit & Admin
@router.get("/agent-operations/pipeline")
def get_agent_pipeline(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "platform.dashboard.view")
    return {"ok": True, "data": deps.service.get_agent_pipeline(deps.plant_id, deps.ctx)}


@router.get("/agent-operations/runs")
def get_agent_operations(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "agent_run.view")
    return {"ok": True, "data": deps.service.get_agent_operations(deps.plant_id, deps.ctx)}


@router.get("/agent-operations/integrations")
def get_integration_health(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "integration.view")
    return {"ok": True, "data": deps.service.get_integration_health(deps.plant_id, deps.ctx)}


@router.get("/audit/events")
def get_audit_events(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "audit.view")
    return {
        "ok": True,
        "data": deps.service.get_audit_telemetry(
            plant_id=deps.plant_id,
            page=deps.page,
            limit=deps.limit,
            ctx=deps.ctx,
        ),
    }


@router.get("/admin/overview")
def get_admin_overview(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "platform.settings.manage")
    return {"ok": True, "data": deps.service.get_admin_directory(deps.ctx)}


# Returns / RMA
@router.get("/returns")
def list_returns(
    return_type: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "rma.view")
    return {
        "ok": True,
        "data": deps.service.list_returns(
            plant_id=deps.plant_id,
            return_type=return_type,
            status=status,
            page=deps.page,
            limit=deps.limit,
            ctx=deps.ctx,
        ),
    }


@router.get("/returns/{rma_id}")
def get_return_detail(rma_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "rma.view")
    return {"ok": True, "data": deps.service.get_return_detail(rma_id, deps.plant_id, deps.ctx)}


# Debit Notes
@router.get("/debit-notes")
def list_debit_notes(
    status: Optional[str] = Query(default=None),
    supplier_id: Optional[str] = Query(default=None),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "debit_note.view")
    return {
        "ok": True,
        "data": deps.service.list_debit_notes(
            plant_id=deps.plant_id,
            status=status,
            supplier_id=supplier_id,
            page=deps.page,
            limit=deps.limit,
            ctx=deps.ctx,
        ),
    }


@router.get("/debit-notes/{debit_note_id}")
def get_debit_note_detail(debit_note_id: str, deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "debit_note.view")
    return {"ok": True, "data": deps.service.get_debit_note_detail(debit_note_id, deps.plant_id, deps.ctx)}
