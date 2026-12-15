"""Read-only endpoints behind the Order Agents UI: dashboard, approvals inbox and the stage 2-5 screens."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query

from src.api_v1.deps import READ, page_params
from src.platform.auth import Principal
from src.platform.db import Page
from src.platform.errors import envelope
from src.services import ui_views

router = APIRouter(tags=["screens"])

ApprovalType = Literal[
    "allocation_proposal", "date_proposal", "intake_order", "order_change", "supplier_update", "draft", "document",
    "inventory_review", "unmapped_product",
]


# ----------------------------------------------------------------------------- dashboard + approvals


@router.get("/dashboard/summary", summary="Dashboard counters: open orders, approvals, shortages, shipments, orders by stage")
def dashboard_summary(principal: Principal = Depends(READ)) -> dict[str, Any]:
    return envelope(ui_views.dashboard_summary(principal))


@router.get("/approvals", summary="One inbox of every decision waiting for a person (default: the ones you may decide)")
def approvals(
    page: Page = Depends(page_params),
    scope: Literal["mine", "all"] = Query(default="mine", description="mine = items your roles may decide; all = everything"),
    item_type: ApprovalType | None = Query(default=None, alias="type"),
    order_id: str | None = None,
    principal: Principal = Depends(READ),
) -> dict[str, Any]:
    rows, meta = ui_views.list_approvals(principal, page=page, scope=scope, item_type=item_type, order_id=order_id)
    return envelope(rows, meta=meta)


# ----------------------------------------------------------------------------- stage 2 and 5 per order


@router.get("/orders/{order_id}/stock-check",
            summary="Stage 2: BOM explosion, finished goods, gaps, shortage alerts and replenishment proposals")
def stock_check(order_id: str, _p: Principal = Depends(READ)) -> dict[str, Any]:
    return envelope(ui_views.stock_check(order_id))


@router.get("/orders/{order_id}/fulfilment",
            summary="Stage 5: work orders, transport plan, shipments with LR, tracking events and proof of delivery")
def fulfilment(order_id: str, _p: Principal = Depends(READ)) -> dict[str, Any]:
    return envelope(ui_views.fulfilment(order_id))


# ----------------------------------------------------------------------------- stage 3


@router.get("/purchase-orders", summary="Purchase orders with supplier, totals, receipts and a header-vs-lines check")
def list_purchase_orders(
    page: Page = Depends(page_params),
    status: str | None = Query(default=None, description="open, issued, in_transit, partially_received, closed"),
    open_only: bool = False,
    supplier_id: str | None = None,
    plant_id: str | None = None,
    q: str | None = Query(default=None, description="Search PO id, supplier name or RFQ id"),
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    rows, meta = ui_views.list_purchase_orders(page=page, status=status, supplier_id=supplier_id, plant_id=plant_id,
                                               q=q, open_only=open_only)
    return envelope(rows, meta=meta)


@router.get("/purchase-orders/{po_id}", summary="PO detail: lines with received/rejected, ASNs, GRNs, quotes, documents")
def get_purchase_order(po_id: str, _p: Principal = Depends(READ)) -> dict[str, Any]:
    return envelope(ui_views.get_purchase_order(po_id))


@router.get("/rfqs", summary="RFQs with material, quote count, best landed cost and the awarded supplier")
def list_rfqs(
    page: Page = Depends(page_params),
    status: str | None = Query(default=None, description="awarded, closed_no_award"),
    material_id: str | None = None,
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    rows, meta = ui_views.list_rfqs(page=page, status=status, material_id=material_id)
    return envelope(rows, meta=meta)


@router.get("/rfqs/{rfq_id}", summary="Quote comparison: price, freight, duty, landed cost, terms, lead time per supplier")
def get_rfq(rfq_id: str, _p: Principal = Depends(READ)) -> dict[str, Any]:
    return envelope(ui_views.get_rfq(rfq_id))


# ----------------------------------------------------------------------------- stage 4


@router.get("/asns", summary="Advance shipment notices with ETA, e-way bill and arrival status")
def list_asns(
    page: Page = Depends(page_params),
    status: Literal["in_transit", "overdue", "arrived"] | None = None,
    supplier_id: str | None = None,
    po_id: str | None = None,
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    rows, meta = ui_views.list_asns(page=page, status=status, supplier_id=supplier_id, po_id=po_id)
    return envelope(rows, meta=meta)


@router.get("/goods-receipts", summary="Goods receipts with received / accepted / rejected quantities and rejected value")
def list_goods_receipts(
    page: Page = Depends(page_params),
    status: str | None = Query(default=None, description="accepted, partially_accepted"),
    po_id: str | None = None,
    with_rejections: bool | None = None,
    _p: Principal = Depends(READ),
) -> dict[str, Any]:
    rows, meta = ui_views.list_goods_receipts(page=page, status=status, po_id=po_id, with_rejections=with_rejections)
    return envelope(rows, meta=meta)


@router.get("/goods-receipts/{grn_id}", summary="Goods receipt detail with lines, ASN, supplier and its documents")
def get_goods_receipt(grn_id: str, _p: Principal = Depends(READ)) -> dict[str, Any]:
    return envelope(ui_views.get_goods_receipt(grn_id))
