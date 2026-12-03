from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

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


def get_scoped_deps(
    request: Request,
    plant_id: Optional[str] = Query(default=None),
    page: int = Query(default=1),
    limit: int = Query(default=25),
) -> ScopedDeps:
    store = _get_store(request)
    service = _get_service(request)
    ctx = resolve_request_context(request, store)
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
def get_readiness(request: Request):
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
    return {
        "ok": True,
        "data": {
            "status": "ready",
            "persistenceBackend": backend,
            "tablesLoaded": len(store.table_meta),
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
    category: Optional[str] = Query(default=None),
    stage: Optional[str] = Query(default=None),
    plan: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "order.view")
    return {
        "ok": True,
        "data": deps.service.get_orders(
            plant_id=deps.plant_id,
            status=status,
            category=category,
            stage=stage,
            plan=plan,
            search=search,
            page=deps.page,
            limit=deps.limit,
            ctx=deps.ctx,
        ),
    }


@router.get("/orders/catalog")
def get_order_catalog(deps: ScopedDeps = Depends(get_scoped_deps)):
    assert_permission(deps.ctx, "order.view")
    return {"ok": True, "data": deps.service.get_order_catalog(deps.plant_id, deps.ctx)}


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
@router.get("/inventory/overview")
def get_inventory_overview(
    deduct_safety_stock: str = Query(default="true"),
    deps: ScopedDeps = Depends(get_scoped_deps),
):
    assert_permission(deps.ctx, "inventory.view")
    deduct = deduct_safety_stock.lower() != "false"
    return {
        "ok": True,
        "data": deps.service.get_inventory_overview(deps.plant_id, deduct, deps.ctx),
    }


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
