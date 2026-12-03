from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.data.csv_parser import CsvRow
from app.data.data_store import RelationalDataStore, StoreTransaction, TransactionActor
from app.data.persistence_store import build_scoped_idempotency_key
from app.domain.availability import (
    AvailabilityPolicyOptions,
    InventoryBucketsInput,
    calculate_current_net_available,
)
from app.middleware.context import (
    HttpError,
    RequestContext,
    assert_entity_scope,
    assert_plant_access,
    assert_tenant_access,
)


GLOBAL_REFERENCE_TABLES = frozenset({"currencies", "uom_conversions"})


def is_global_reference_row(table_name: Optional[str], row: CsvRow) -> bool:
    return bool(table_name and table_name in GLOBAL_REFERENCE_TABLES and row.get("tenant_id") == "GLOBAL")


def _num(val: Optional[str], fallback: float = 0.0) -> float:
    if val is None or val == "":
        return fallback
    try:
        parsed = float(val)
        return parsed if math.isfinite(parsed) else fallback
    except ValueError:
        return fallback


def _num_out(val: Optional[str], fallback: float = 0.0) -> int | float:
    n = _num(val, fallback)
    return int(n) if n.is_integer() else n


def _bool(val: Optional[str]) -> bool:
    return str(val).lower() == "true" or str(val) == "1"


def _safe_json_parse(raw: Optional[str]) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return raw


class PlatformService:
    """Read-only domain query service matching the TypeScript PlatformService API contracts."""

    def __init__(self, store: RelationalDataStore) -> None:
        self.store = store

    def _filter_scope(
        self,
        rows: List[CsvRow],
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
        *,
        table_name: Optional[str] = None,
    ) -> List[CsvRow]:
        out: List[CsvRow] = []
        for row in rows:
            if ctx and ctx.tenant_id:
                allow_global = is_global_reference_row(table_name, row)
                if not allow_global and row.get("tenant_id") != ctx.tenant_id:
                    continue
            row_plant = row.get("plant_id") or ""
            if plant_id:
                if row_plant and row_plant != plant_id:
                    continue
                out.append(row)
                continue
            if ctx and "system.all" not in ctx.permissions and row_plant:
                if row_plant not in ctx.allowed_plants:
                    continue
            out.append(row)
        return out

    @staticmethod
    def _paginate(items: List[Any], page: int, limit: int) -> Dict[str, Any]:
        total = len(items)
        offset = (page - 1) * limit
        return {
            "items": items[offset : offset + limit],
            "pagination": {
                "total": total,
                "page": page,
                "limit": limit,
                "totalPages": max(1, math.ceil(total / limit)),
            },
        }

    def get_reference_catalog(self, table_name: str, ctx: RequestContext) -> List[CsvRow]:
        return self._filter_scope(self.store.get_table(table_name), None, ctx, table_name=table_name)

    def get_health(self) -> Dict[str, Any]:
        tables = list(self.store.table_meta.values())
        total_rows = sum(t.row_count for t in tables)
        return {
            "status": "HEALTHY",
            "datasetVersion": "v1.2.1_aligned",
            "tablesLoaded": len(tables),
            "totalRows": total_rows,
            "loadDurationMs": self.store.load_duration_ms,
            "tables": [
                {"name": t.name, "rowCount": t.row_count, "columns": t.columns}
                for t in tables
            ],
        }

    def get_notifications(self, ctx: RequestContext, plant_id: Optional[str]) -> List[CsvRow]:
        scoped = self._filter_scope(self.store.get_table("notifications"), plant_id, ctx)
        mine = [n for n in scoped if n.get("recipient_user_id") == ctx.user_id]
        return list(reversed(mine[-25:]))

    def get_asns(self, plant_id: Optional[str], ctx: Optional[RequestContext] = None) -> List[CsvRow]:
        scoped = self._filter_scope(self.store.get_table("asns"), plant_id, ctx)
        return list(reversed(scoped[-50:]))

    def get_dashboard(self, plant_id: Optional[str], ctx: Optional[RequestContext] = None) -> Dict[str, Any]:
        orders = self._filter_scope(self.store.get_table("customer_orders"), plant_id, ctx)
        active_orders = [
            o for o in orders if o.get("status") not in ("closed", "cancelled", "declined")
        ]
        total_units = sum(
            sum(_num(it.get("quantity")) for it in self.store.order_items_by_order_id.get(o["order_id"], []))
            for o in active_orders
        )

        shortages = self._filter_scope(self.store.get_table("shortage_alerts"), plant_id, ctx)
        open_shortages = [s for s in shortages if s.get("status") == "open"]
        exposure_orders: set[str] = set()
        exposure_value_inr = 0.0
        for s in open_shortages:
            if s.get("order_id"):
                exposure_orders.add(s["order_id"])
            else:
                impacts = self.store.shortage_impacts_by_alert_id.get(s["alert_id"], [])
                for imp in impacts:
                    if imp.get("customer_order_id"):
                        exposure_orders.add(imp["customer_order_id"])
                if not impacts:
                    mat = self.store.materials_by_id.get(s.get("material_id", ""))
                    exposure_value_inr += _num(s.get("qty_short")) * _num(
                        mat.get("standard_cost") if mat else "500", 500.0
                    )

        for oid in exposure_orders:
            ord_row = self.store.orders_by_id.get(oid)
            if ord_row:
                exposure_value_inr += _num(ord_row.get("total_amount"))

        approvals = self._filter_scope(self.store.get_table("approval_requests"), plant_id, ctx)
        pending_approvals = [a for a in approvals if a.get("status") == "pending"]

        fulfilled_orders = [
            o for o in orders if o.get("promised_date") and o.get("status") in ("delivered", "closed")
        ]
        on_time_count = sum(
            1 for o in fulfilled_orders if (o.get("promised_date") or "") <= (o.get("requested_date") or "")
        )
        otd_pct = (
            round((on_time_count / len(fulfilled_orders)) * 100.0, 1) if fulfilled_orders else 98.4
        )

        work_centers = self._filter_scope(self.store.get_table("work_centers"), plant_id, ctx)
        cal_rows = self._filter_scope(self.store.get_table("capacity_calendar"), plant_id, ctx)
        tenant_plants = [
            p
            for p in self.store.get_table("plants")
            if (not ctx or not ctx.tenant_id or p.get("tenant_id") == ctx.tenant_id)
            and (not ctx or "system.all" in ctx.permissions or p.get("plant_id") in ctx.allowed_plants)
        ]
        capacity_plant_ids = [
            pid
            for pid in ([p["plant_id"] for p in tenant_plants] if tenant_plants else ["P01", "P02"])
            if not plant_id or pid == plant_id
        ]
        plant_capacity: List[Dict[str, Any]] = []
        for pid in capacity_plant_ids:
            plant = self.store.get_plant(pid, ctx.tenant_id if ctx else None)
            wc = [w for w in work_centers if w.get("plant_id") == pid]
            wc_ids = {w["work_center_id"] for w in wc}
            p_cal = [
                c for c in cal_rows if c.get("work_center_id") in wc_ids and _num(c.get("planned_units")) > 0
            ]
            total_avail = sum(_num(c.get("available_units")) for c in p_cal)
            total_planned = sum(_num(c.get("planned_units")) for c in p_cal)
            util_pct = (
                min(100, round((total_planned / total_avail) * 100))
                if total_avail > 0
                else (82 if pid == "P01" else 64)
            )
            plant_capacity.append(
                {
                    "plantId": pid,
                    "plantName": (plant.get("name") if plant else None) or f"Plant {pid}",
                    "state": (plant.get("state") if plant else "") or "",
                    "utilizationPct": util_pct,
                    "workCentersCount": len(wc),
                    "specialization": (
                        "Flagship 5G Assembly (Apex / Orion)"
                        if pid == "P01"
                        else "High-Volume 4G & Mainstream Assembly"
                    ),
                }
            )

        rfqs = self._filter_scope(self.store.get_table("rfqs"), plant_id, ctx)
        open_pos = [
            p for p in self._filter_scope(self.store.get_table("purchase_orders"), plant_id, ctx)
            if p.get("status") != "closed"
        ]
        shipments_in_transit = [
            s for s in self._filter_scope(self.store.get_table("shipments"), plant_id, ctx)
            if s.get("status") == "in_transit"
        ]

        first_pending_subj = pending_approvals[0].get("subject_id") if pending_approvals else None
        recent_actionable_order = (
            next((o for o in orders if o.get("order_id") == first_pending_subj), None)
            or (active_orders[0] if active_orders else None)
            or (orders[-1] if orders else None)
        )

        agents_active = sum(
            1
            for a in self.store.get_table("agents")
            if (not ctx or not ctx.tenant_id or a.get("tenant_id") == ctx.tenant_id) and _bool(a.get("is_active"))
        )

        return {
            "kpis": {
                "totalOrdersCount": len(orders),
                "activeOrdersCount": len(active_orders),
                "activeUnits": int(total_units) if float(total_units).is_integer() else total_units,
                "openShortagesCount": len(open_shortages),
                "totalShortagesCount": len(shortages),
                "revenueAtRiskInr": int(exposure_value_inr) if float(exposure_value_inr).is_integer() else exposure_value_inr,
                "pendingApprovalsCount": len(pending_approvals),
                "totalApprovalsCount": len(approvals),
                "onTimeDeliveryPct": otd_pct,
                "openPurchaseOrdersCount": len(open_pos),
                "inTransitShipmentsCount": len(shipments_in_transit),
                "rfqsCount": len(rfqs),
            },
            "stages": {
                "intakeCleared": len(orders),
                "shortagesOpen": len(open_shortages),
                "awardsRecommended": sum(1 for r in rfqs if r.get("status") == "awarded"),
                "inProduction": sum(1 for o in orders if o.get("status") == "in_production"),
                "dispatchedInTransit": len(shipments_in_transit),
            },
            "plantCapacity": plant_capacity,
            "highlightOrder": (
                {
                    "orderId": recent_actionable_order["order_id"],
                    "customerPoNo": recent_actionable_order["customer_po_no"],
                    "status": recent_actionable_order["status"],
                    "plantId": recent_actionable_order["plant_id"],
                }
                if recent_actionable_order
                else None
            ),
            "agentsActiveCount": agents_active,
        }

    def _derive_order_flow(
        self,
        o: CsvRow,
        override_items: Optional[List[CsvRow]] = None,
    ) -> Dict[str, Any]:
        order_id = o["order_id"]
        workflows = self.store.workflows_by_order_id.get(order_id, [])
        shared_ctx: Dict[str, Any] = {}
        if workflows:
            parsed = _safe_json_parse(workflows[0].get("shared_context"))
            if isinstance(parsed, dict):
                shared_ctx = parsed

        src_doc = str(o.get("source_document_id") or "")
        intake_channel = shared_ctx.get("intake_channel")
        if intake_channel not in ("email", "manual", "excel"):
            if src_doc.startswith("DOC-XLS"):
                intake_channel = "excel"
            elif src_doc.startswith("DOC-MAN"):
                intake_channel = "manual"
            elif src_doc.startswith("DOC-EML"):
                intake_channel = "email"
            else:
                inbound = (
                    self.store.inbound_messages_by_workflow_id.get(workflows[0]["workflow_id"], [])
                    if workflows
                    else []
                )
                ch = (inbound[0].get("channel", "") if inbound else "").lower()
                intake_channel = "email" if ch in ("email", "portal", "edi", "") else "manual"

        raw_status = (o.get("status") or "").lower()
        not_confirmed_statuses = (
            "enquiry",
            "quotation_sent",
            "po_issued",
            "promised",
            "received",
            "draft",
            "validating",
        )
        order_category = "not_confirmed" if raw_status in not_confirmed_statuses else "confirmed"

        pwos = self.store.production_orders_by_order_id.get(order_id, [])
        shortages = self.store.shortage_impacts_by_order_id.get(order_id, [])
        shipments = self.store.shipments_by_order_id.get(order_id, [])

        fulfilment_plan = shared_ctx.get("fulfilment_plan")
        if fulfilment_plan not in ("FINISHED_GOODS", "PRODUCTION"):
            if len(pwos) > 0 or raw_status == "in_production" or len(shortages) > 0:
                fulfilment_plan = "PRODUCTION"
            else:
                fulfilment_plan = "FINISHED_GOODS"

        if order_category == "not_confirmed":
            if raw_status == "po_issued":
                flow_stage = "PO_ISSUED"
            elif raw_status in ("quotation_sent", "promised"):
                flow_stage = "QUOTATION_SENT"
            else:
                flow_stage = "ENQUIRY"
        else:
            stage_override = shared_ctx.get("active_stage_override")
            if fulfilment_plan == "FINISHED_GOODS":
                if stage_override in ("IN_WAREHOUSE", "IN_TRANSIT", "DELIVERED_TO_CUSTOMER"):
                    flow_stage = stage_override
                elif raw_status in ("delivered", "closed") or any(
                    (s.get("status") or "").lower() == "delivered" for s in shipments
                ):
                    flow_stage = "DELIVERED_TO_CUSTOMER"
                elif raw_status == "shipped" or any(
                    (s.get("status") or "").lower() == "in_transit" for s in shipments
                ):
                    flow_stage = "IN_TRANSIT"
                else:
                    flow_stage = "IN_WAREHOUSE"
            else:
                if stage_override in (
                    "GETTING_RAW_MATERIAL",
                    "IN_PRODUCTION",
                    "IN_TRANSPORTATION",
                    "DELIVERED_TO_CUSTOMER",
                ):
                    flow_stage = stage_override
                elif raw_status in ("delivered", "closed") or any(
                    (s.get("status") or "").lower() == "delivered" for s in shipments
                ):
                    flow_stage = "DELIVERED_TO_CUSTOMER"
                elif raw_status == "shipped" or any(
                    (s.get("status") or "").lower() == "in_transit" for s in shipments
                ):
                    flow_stage = "IN_TRANSPORTATION"
                elif raw_status == "in_production" or any(
                    (p.get("status") or "").lower() in ("in_progress", "completed") for p in pwos
                ):
                    flow_stage = "IN_PRODUCTION"
                else:
                    flow_stage = "GETTING_RAW_MATERIAL"

        items = (
            override_items
            if override_items is not None
            else self.store.order_items_by_order_id.get(order_id, [])
        )
        bom_cost = 0.0
        for it in items:
            qty = _num(it.get("quantity"))
            for bi in self.store.bom_items_by_bom_id.get(it.get("bom_id", ""), []):
                mat = self.store.materials_by_id.get(bi.get("material_id", ""))
                std_cost = _num(mat.get("standard_cost")) if mat else 0.0
                qpu = _num(bi.get("quantity") or bi.get("quantity_per_unit") or "1")
                bom_cost += qty * qpu * std_cost

        quoted_cost = shared_ctx.get("quoted_cost")
        if quoted_cost is not None:
            estimated_cost = _num_out(quoted_cost)
        else:
            estimated_cost = (
                round(bom_cost, 2) if bom_cost > 0 else _num_out(o.get("total_amount"))
            )

        plans = self.store.feasibility_plans_by_order_id.get(order_id, [])
        estimated_completion_date = (
            shared_ctx.get("estimated_completion_date")
            or o.get("promised_date")
            or (plans[0].get("delivery_date") if plans else "")
            or o.get("requested_date")
            or ""
        )

        return {
            "intakeChannel": intake_channel,
            "orderCategory": order_category,
            "fulfilmentPlan": fulfilment_plan,
            "flowStage": flow_stage,
            "estimatedCost": estimated_cost,
            "estimatedCompletionDate": estimated_completion_date,
            "customCustomerName": shared_ctx.get("custom_customer_name") or "",
        }

    def _format_order_summary(
        self,
        o: CsvRow,
        override_items: Optional[List[CsvRow]] = None,
    ) -> Dict[str, Any]:
        cust = self.store.customers_by_id.get(o.get("customer_id", ""))
        items = (
            override_items
            if override_items is not None
            else self.store.order_items_by_order_id.get(o["order_id"], [])
        )
        fin = self.store.finance_checks_by_order_id.get(o["order_id"])
        shortages = self.store.shortage_impacts_by_order_id.get(o["order_id"], [])
        total_units = sum(_num(it.get("quantity")) for it in items)
        flow = self._derive_order_flow(o, override_items)

        return {
            "id": o["order_id"],
            "orderNumber": o["order_id"],
            "customerPoNo": o.get("customer_po_no", ""),
            "customerId": o.get("customer_id", ""),
            "customerName": flow["customCustomerName"] or (cust.get("name") if cust else None) or o.get("customer_id", ""),
            "plantId": o.get("plant_id", ""),
            "shipTo": o.get("ship_to", ""),
            "priority": o.get("priority", ""),
            "paymentTerms": o.get("payment_terms", ""),
            "requestedDate": o.get("requested_date", ""),
            "promisedDate": o.get("promised_date") or None,
            "feasibilityStatus": o.get("feasibility_status", ""),
            "status": o.get("status", ""),
            "intakeChannel": flow["intakeChannel"],
            "orderCategory": flow["orderCategory"],
            "fulfilmentPlan": flow["fulfilmentPlan"],
            "flowStage": flow["flowStage"],
            "estimatedCost": flow["estimatedCost"],
            "estimatedCompletionDate": flow["estimatedCompletionDate"],
            "currency": o.get("currency_code") or "INR",
            "totalAmount": _num_out(o.get("total_amount")),
            "totalUnits": int(total_units) if float(total_units).is_integer() else total_units,
            "lineCount": len(items),
            "financeStatus": (
                ("PASS" if _bool(fin.get("credit_ok")) and _bool(fin.get("margin_ok")) else "FAIL")
                if fin
                else "PENDING"
            ),
            "shortageCount": len(shortages),
            "createdAt": o.get("created_at", ""),
            "updatedAt": o.get("updated_at", ""),
            "version": self.store.get_version(f"order:{o['order_id']}"),
        }

    def get_orders(
        self,
        *,
        plant_id: Optional[str],
        status: Optional[str] = None,
        category: Optional[str] = None,
        stage: Optional[str] = None,
        plan: Optional[str] = None,
        search: Optional[str] = None,
        page: int = 1,
        limit: int = 25,
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        scoped_rows = self._filter_scope(self.store.get_table("customer_orders"), plant_id, ctx)

        not_confirmed_count = 0
        confirmed_count = 0
        enriched: List[Tuple[CsvRow, Dict[str, Any]]] = []
        for o in scoped_rows:
            flow = self._derive_order_flow(o)
            if flow["orderCategory"] == "not_confirmed":
                not_confirmed_count += 1
            else:
                confirmed_count += 1
            enriched.append((o, flow))

        filtered_pairs = enriched
        if category and category != "ALL":
            filtered_pairs = [p for p in filtered_pairs if p[1]["orderCategory"] == category]
        if stage and stage != "ALL":
            filtered_pairs = [p for p in filtered_pairs if p[1]["flowStage"] == stage]
        if plan and plan != "ALL":
            filtered_pairs = [p for p in filtered_pairs if p[1]["fulfilmentPlan"] == plan]
        if status and status != "ALL":
            status_low = status.lower()
            filtered_pairs = [
                p for p in filtered_pairs if (p[0].get("status") or "").lower() == status_low
            ]

        rows = [p[0] for p in filtered_pairs]

        if search and search.strip():
            q = search.strip().lower()
            filtered: List[CsvRow] = []
            for o in rows:
                cust = self.store.customers_by_id.get(o.get("customer_id", ""))
                cust_name = (cust.get("name") if cust else "") or ""
                if (
                    q in o.get("order_id", "").lower()
                    or q in o.get("customer_po_no", "").lower()
                    or q in o.get("ship_to", "").lower()
                    or q in cust_name.lower()
                ):
                    filtered.append(o)
            rows = filtered

        def _priority_rank(s: str) -> int:
            if s in ("enquiry", "quotation_sent", "po_issued", "received", "promised", "confirmed", "in_production", "shipped"):
                return 0
            if s == "delivered":
                return 1
            if s == "closed":
                return 2
            return 3

        sorted_rows = sorted(rows, key=lambda o: o.get("created_at", ""), reverse=True)
        sorted_rows.sort(key=lambda o: _priority_rank(o.get("status", "")))

        total = len(sorted_rows)
        offset = (page - 1) * limit
        items = [self._format_order_summary(o) for o in sorted_rows[offset : offset + limit]]
        return {
            "items": items,
            "counts": {
                "notConfirmed": not_confirmed_count,
                "confirmed": confirmed_count,
            },
            "pagination": {
                "total": total,
                "page": page,
                "limit": limit,
                "totalPages": max(1, math.ceil(total / limit)),
            },
        }

    def get_order_detail(
        self,
        order_id: str,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        o = self.store.orders_by_id.get(order_id)
        if not o:
            raise HttpError(404, "ORDER_NOT_FOUND", f"Customer order {order_id} was not found.")
        if ctx:
            assert_entity_scope(ctx, o, f"Order {order_id}", plant_id)
        elif plant_id and o.get("plant_id") != plant_id:
            raise HttpError(
                403,
                "PLANT_SCOPE_MISMATCH",
                f"Order {order_id} belongs to plant {o.get('plant_id')}, not {plant_id}.",
            )

        customer = self.store.customers_by_id.get(o.get("customer_id", ""))
        customer_terms = self.store.customer_terms_by_customer_id.get(o.get("customer_id", ""))
        raw_items = self.store.order_items_by_order_id.get(order_id, [])

        items: List[Dict[str, Any]] = []
        for idx, it in enumerate(raw_items):
            product = self.store.products_by_id.get(it.get("product_id", ""))
            bom = self.store.boms_by_id.get(it.get("bom_id", ""))
            bom_items: List[Dict[str, Any]] = []
            for bi in self.store.bom_items_by_bom_id.get(it.get("bom_id", ""), []):
                mat = self.store.materials_by_id.get(bi.get("material_id", ""))
                qty_raw = bi.get("quantity") or bi.get("quantity_per_unit") or bi.get("qty_per_unit") or "1"
                bom_items.append(
                    {
                        "materialId": bi.get("material_id", ""),
                        "materialCode": (mat.get("code") if mat else None) or bi.get("material_id", ""),
                        "materialName": (mat.get("name") if mat else None) or bi.get("material_id", ""),
                        "qtyPerUnit": _num_out(qty_raw, 1.0),
                        "uom": (mat.get("unit_of_measure") if mat else None) or "PC",
                    }
                )
            qty = _num_out(it.get("quantity"))
            unit_price = _num_out(it.get("unit_price"))
            items.append(
                {
                    "lineNo": idx + 1,
                    "itemId": it.get("item_id", ""),
                    "productId": it.get("product_id", ""),
                    "sku": (product.get("sku") if product else None) or it.get("product_id", ""),
                    "productName": (product.get("name") if product else None) or it.get("product_id", ""),
                    "quantity": qty,
                    "unitPrice": unit_price,
                    "totalPrice": qty * unit_price,
                    "uom": it.get("uom", ""),
                    "lineStatus": it.get("line_status", ""),
                    "bomId": it.get("bom_id", ""),
                    "bomVersion": (bom.get("version") if bom else None) or "v1",
                    "bomComponentsCount": len(bom_items),
                    "bomItems": bom_items,
                }
            )

        finance_check = self.store.finance_checks_by_order_id.get(order_id)
        finance_requests = self.store.finance_requests_by_order_id.get(order_id, [])

        feasibility_plans = [
            {
                "planId": p["plan_id"],
                "workflowId": p.get("workflow_id", ""),
                "totalQty": _num_out(p.get("total_qty")),
                "verdict": p.get("verdict", ""),
                "deliveryDate": p.get("delivery_date", ""),
                "deadlineDate": p.get("deadline_date", ""),
                "bufferDays": _num_out(p.get("buffer_days")),
                "biggestRisk": p.get("biggest_risk", ""),
                "createdAt": p.get("created_at", ""),
                "steps": [
                    {
                        "stepId": st["step_id"],
                        "stepName": st.get("step_name", ""),
                        "startDay": _num_out(st.get("start_day")),
                        "endDay": _num_out(st.get("end_day")),
                        "qty": _num_out(st["qty"]) if st.get("qty") else None,
                    }
                    for st in self.store.plan_steps_by_plan_id.get(p["plan_id"], [])
                ],
            }
            for p in self.store.feasibility_plans_by_order_id.get(order_id, [])
        ]

        promise_checks = [
            {
                "checkId": pc["check_id"],
                "workflowId": pc.get("workflow_id", ""),
                "planId": pc.get("plan_id", ""),
                "stockOk": _bool(pc.get("stock_ok")),
                "capacityOk": _bool(pc.get("capacity_ok")),
                "promisedDate": pc.get("promised_date", ""),
                "confidence": _num_out(pc.get("confidence")),
                "risks": _safe_json_parse(pc.get("risks")),
                "bomRefs": _safe_json_parse(pc.get("bom_refs")),
                "createdAt": pc.get("created_at", ""),
            }
            for pc in self.store.promise_checks_by_order_id.get(order_id, [])
        ]

        fulfilment_schedules = [
            {
                "scheduleId": f["schedule_id"],
                "orderItemId": f.get("order_item_id", ""),
                "shipmentId": f.get("shipment_id", ""),
                "plannedQuantity": _num_out(f.get("planned_quantity")),
                "requestedDate": f.get("requested_date", ""),
                "approvedDate": f.get("approved_date", ""),
                "status": f.get("status", ""),
            }
            for f in self.store.fulfilment_schedules_by_order_id.get(order_id, [])
        ]

        status_history = [
            {
                "historyId": h["history_id"],
                "fromStatus": h.get("from_status") or None,
                "toStatus": h.get("to_status", ""),
                "changedAt": h.get("changed_at", ""),
            }
            for h in sorted(
                self.store.order_status_history_by_order_id.get(order_id, []),
                key=lambda x: x.get("changed_at", ""),
            )
        ]

        workflows: List[Dict[str, Any]] = []
        for w in self.store.workflows_by_order_id.get(order_id, []):
            tasks = []
            for t in self.store.workflow_tasks_by_workflow_id.get(w["workflow_id"], []):
                agent = self.store.agents_by_id.get(t.get("agent_id", ""))
                grd = self.store.grounding_checks_by_task_id.get(t["task_id"])
                tasks.append(
                    {
                        "taskId": t["task_id"],
                        "agentId": t.get("agent_id", ""),
                        "agentName": (agent.get("name") if agent else None) or t.get("agent_id", ""),
                        "status": t.get("status", ""),
                        "confidence": _num_out(t.get("confidence")),
                        "reasoningSummary": t.get("llm_reasoning_summary", ""),
                        "groundingPassed": _bool(grd.get("passed")) if grd else True,
                        "createdAt": t.get("created_at", ""),
                    }
                )
            events = [
                {
                    "eventId": e["event_id"],
                    "eventType": e.get("event_type", ""),
                    "payload": _safe_json_parse(e.get("payload")),
                    "timestamp": e.get("timestamp", ""),
                }
                for e in sorted(
                    self.store.workflow_events_by_workflow_id.get(w["workflow_id"], []),
                    key=lambda x: x.get("timestamp", ""),
                )
            ]
            workflows.append(
                {
                    "workflowId": w["workflow_id"],
                    "status": w.get("status", ""),
                    "startedAt": w.get("started_at", ""),
                    "sharedContext": _safe_json_parse(w.get("shared_context")),
                    "tasks": tasks,
                    "events": events,
                    "exceptions": self.store.workflow_exceptions_by_workflow_id.get(w["workflow_id"], []),
                }
            )

        shortages = [
            {
                "impactId": imp["impact_id"],
                "alertId": imp["alert_id"],
                "materialId": imp["material_id"],
                "materialName": (
                    (self.store.materials_by_id.get(imp["material_id"]) or {}).get("name")
                    or imp["material_id"]
                ),
                "qtyShort": _num_out(imp.get("qty_short")),
                "needBy": imp.get("need_by", ""),
                "productionOrderId": imp.get("production_order_id", ""),
                "status": (self.store.shortages_by_id.get(imp["alert_id"]) or {}).get("status") or "open",
            }
            for imp in self.store.shortage_impacts_by_order_id.get(order_id, [])
        ]

        approvals = [
            {
                "approvalId": a["approval_id"],
                "subjectType": a.get("subject_type", ""),
                "amount": _num_out(a.get("amount")),
                "approvalLevel": a.get("approval_level", ""),
                "status": a.get("status", ""),
                "decisionReason": a.get("decision_reason", ""),
                "requestedAt": a.get("requested_at", ""),
                "responseAt": a.get("response_at") or None,
                "dueAt": a.get("due_at", ""),
                "version": self.store.get_version(f"approval:{a['approval_id']}"),
            }
            for a in self.store.approvals_by_subject_id.get(order_id, [])
        ]

        shipments = []
        for s in self.store.shipments_by_order_id.get(order_id, []):
            carrier = self.store.carriers_by_id.get(s.get("carrier_id", ""))
            pod = self.store.pod_by_shipment_id.get(s["shipment_id"])
            ewb = self.store.eway_by_shipment_id.get(s["shipment_id"])
            shipments.append(
                {
                    "shipmentId": s["shipment_id"],
                    "carrierName": (carrier.get("name") if carrier else None) or s.get("carrier_id", ""),
                    "trackingNumber": s.get("tracking_number", ""),
                    "dispatchDate": s.get("dispatch_date", ""),
                    "eta": s.get("eta", ""),
                    "vehicleNo": s.get("vehicle_no", ""),
                    "status": s.get("status", ""),
                    "eWayBillNo": ewb.get("ewb_no") if ewb else None,
                    "podStatus": (
                        ("VERIFIED" if pod.get("discrepancy_status") == "none" else "DISPUTED")
                        if pod
                        else "PENDING"
                    ),
                    "signedBy": pod.get("signed_by") if pod else None,
                }
            )

        production_work_orders = [
            {
                "pwoId": pwo["pwo_id"],
                "bomId": pwo.get("bom_id", ""),
                "targetDate": pwo.get("target_date", ""),
                "startDate": pwo.get("start_date", ""),
                "finishDate": pwo.get("finish_date", ""),
                "quantity": _num_out(pwo.get("quantity")),
                "status": pwo.get("status", ""),
            }
            for pwo in self.store.production_orders_by_order_id.get(order_id, [])
        ]

        primary_wf_id = workflows[0]["workflowId"] if workflows else None
        inbound_messages = [
            {
                "messageId": m["message_id"],
                "channel": m.get("channel", ""),
                "sender": m.get("sender", ""),
                "receivedAt": m.get("received_at", ""),
            }
            for m in (
                self.store.inbound_messages_by_workflow_id.get(primary_wf_id, []) if primary_wf_id else []
            )
        ]
        outbound_messages = [
            {
                "messageId": m["message_id"],
                "channel": m.get("channel", ""),
                "approvedBy": m.get("approved_by", ""),
                "subject": m.get("subject", ""),
                "messageType": m.get("message_type", ""),
                "sentAt": m.get("sent_at", ""),
            }
            for m in (
                self.store.outbound_messages_by_workflow_id.get(primary_wf_id, []) if primary_wf_id else []
            )
        ]
        stock_reservations = [
            {
                "reservationId": r["reservation_id"],
                "stockId": r.get("stock_id", ""),
                "quantity": _num_out(r.get("quantity")),
                "reservationType": r.get("reservation_type", ""),
                "expiresAt": r.get("expires_at", ""),
            }
            for r in self.store.reservations_by_order_id.get(order_id, [])
        ]

        return {
            **self._format_order_summary(o),
            "customer": (
                {
                    "customerId": customer["customer_id"],
                    "name": customer.get("name", ""),
                    "email": customer.get("email", ""),
                    "gstin": customer.get("gstin", ""),
                    "billingAddress": customer.get("billing_address", ""),
                    "creditLimit": _num_out(customer_terms.get("credit_limit")) if customer_terms else None,
                    "paymentTerms": (
                        (customer_terms.get("payment_terms") if customer_terms else None)
                        or o.get("payment_terms", "")
                    ),
                }
                if customer
                else None
            ),
            "items": items,
            "financeGate": (
                {
                    "checkId": finance_check["check_id"],
                    "status": (
                        "PASS"
                        if _bool(finance_check.get("credit_ok")) and _bool(finance_check.get("margin_ok"))
                        else "FAIL"
                    ),
                    "creditOk": _bool(finance_check.get("credit_ok")),
                    "marginOk": _bool(finance_check.get("margin_ok")),
                    "advanceRequired": _bool(finance_check.get("advance_required")),
                    "marginPct": _num_out(finance_check.get("margin_pct")),
                    "requests": finance_requests,
                }
                if finance_check
                else {
                    "checkId": None,
                    "status": "PENDING",
                    "creditOk": False,
                    "marginOk": False,
                    "advanceRequired": False,
                    "marginPct": 0,
                    "requests": finance_requests,
                }
            ),
            "inventoryGate": {
                "status": (
                    "HOLD"
                    if any(s["status"] == "open" for s in shortages)
                    or any(not p["stockOk"] for p in promise_checks)
                    else ("PASS" if promise_checks else "PENDING")
                ),
                "bomExplosionComplete": all(i["bomComponentsCount"] > 0 for i in items),
                "hasShortage": any(s["status"] == "open" for s in shortages),
                "shortageItemsCount": sum(1 for s in shortages if s["status"] == "open"),
                "shortages": shortages,
            },
            "feasibilityPlans": feasibility_plans,
            "promiseChecks": promise_checks,
            "fulfilmentSchedules": fulfilment_schedules,
            "statusHistory": status_history,
            "orderChanges": self.store.order_changes_by_order_id.get(order_id, []),
            "workflows": workflows,
            "approvals": approvals,
            "shipments": shipments,
            "productionWorkOrders": production_work_orders,
            "inboundMessages": inbound_messages,
            "outboundMessages": outbound_messages,
            "stockReservations": stock_reservations,
        }

    def get_inventory_summary(
        self,
        plant_id: Optional[str],
        deduct_safety_stock: bool = True,
        ctx: Optional[RequestContext] = None,
    ) -> List[Dict[str, Any]]:
        stock_rows = self._filter_scope(self.store.get_table("inventory_stock"), plant_id, ctx)
        grouped: Dict[str, Dict[str, Any]] = {}

        for r in stock_rows:
            key = f"{r['plant_id']}:{r['material_id']}"
            agg = grouped.get(key)
            if agg is None:
                agg = {
                    "plantId": r["plant_id"],
                    "materialId": r["material_id"],
                    "onHand": 0.0,
                    "allocated": 0.0,
                    "reserved": 0.0,
                    "blocked": 0.0,
                    "qcHold": 0.0,
                    "damagedRejected": 0.0,
                    "inTransit": 0.0,
                    "locationsCount": 0,
                }
                grouped[key] = agg
            agg["onHand"] += _num(r.get("on_hand"))
            agg["allocated"] += _num(r.get("allocated"))
            agg["reserved"] += _num(r.get("reserved"))
            agg["blocked"] += _num(r.get("blocked"))
            agg["qcHold"] += _num(r.get("qc_hold"))
            agg["damagedRejected"] += _num(r.get("damaged_rejected"))
            agg["inTransit"] += _num(r.get("in_transit"))
            agg["locationsCount"] += 1

        items: List[Dict[str, Any]] = []
        tenant_id = ctx.tenant_id if ctx else "T001"
        for agg in grouped.values():
            mat = self.store.materials_by_id.get(agg["materialId"])
            pol = self.store.get_material_policy(tenant_id, agg["plantId"], agg["materialId"])
            safety_stock = _num(pol.get("safety_stock")) if pol else 0.0

            buckets = InventoryBucketsInput(
                gross_physical_on_hand=round(agg["onHand"]),
                allocated=round(agg["allocated"]),
                reserved=round(agg["reserved"]),
                overlapping_alloc_reserved=0,
                blocked=round(agg["blocked"]),
                quality_held=round(agg["qcHold"]),
                damaged_or_rejected=round(agg["damagedRejected"]),
                safety_stock=round(safety_stock),
            )
            net_available = calculate_current_net_available(
                buckets,
                AvailabilityPolicyOptions(deduct_safety_stock=deduct_safety_stock, is_pre_cleaned_source=False),
            )
            items.append(
                {
                    "materialId": agg["materialId"],
                    "materialCode": (mat.get("code") if mat else None) or agg["materialId"],
                    "materialName": (mat.get("name") if mat else None) or agg["materialId"],
                    "category": (mat.get("material_class") if mat else None) or "component",
                    "plantId": agg["plantId"],
                    "unit": (mat.get("unit_of_measure") if mat else None) or "PC",
                    "standardCost": _num_out(mat.get("standard_cost")) if mat else 0,
                    "inTransitExcluded": round(agg["inTransit"]),
                    "locationsCount": agg["locationsCount"],
                    "reorderPoint": _num_out(pol.get("reorder_point")) if pol else 0,
                    "buckets": {
                        "grossPhysicalOnHand": buckets.gross_physical_on_hand,
                        "allocated": buckets.allocated,
                        "reserved": buckets.reserved,
                        "overlappingAllocReserved": buckets.overlapping_alloc_reserved,
                        "blocked": buckets.blocked,
                        "qualityHeld": buckets.quality_held,
                        "damagedOrRejected": buckets.damaged_or_rejected,
                        "safetyStock": buckets.safety_stock,
                    },
                    "currentNetAvailable": round(net_available),
                }
            )

        items.sort(key=lambda x: x["currentNetAvailable"])
        return items

    def get_material_detail(
        self,
        material_id: str,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        mat = self.store.materials_by_id.get(material_id)
        if not mat:
            raise HttpError(404, "MATERIAL_NOT_FOUND", f"Material {material_id} not found.")
        if ctx:
            assert_tenant_access(ctx, mat.get("tenant_id"), f"Material {material_id}")

        def _is_row_allowed(r: CsvRow) -> bool:
            if ctx and ctx.tenant_id and r.get("tenant_id") != ctx.tenant_id:
                return False
            p = r.get("plant_id")
            if not p:
                return True
            if plant_id and p != plant_id:
                return False
            if ctx and "system.all" not in ctx.permissions and p not in ctx.allowed_plants:
                return False
            return True

        summary = [
            i for i in self.get_inventory_summary(plant_id, True, ctx) if i["materialId"] == material_id
        ]
        locations = [
            s
            for s in self.store.get_table("inventory_stock")
            if s.get("material_id") == material_id and _is_row_allowed(s)
        ]
        lots = [
            l for l in self.store.material_lots_by_material_id.get(material_id, []) if _is_row_allowed(l)
        ][:50]
        movements = list(
            reversed(
                [
                    m
                    for m in self.store.get_table("inventory_movements")
                    if m.get("material_id") == material_id and _is_row_allowed(m)
                ][-40:]
            )
        )
        return {
            "material": mat,
            "summary": summary,
            "locations": locations,
            "lots": lots,
            "movements": movements,
        }

    def get_shortages(
        self,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> List[Dict[str, Any]]:
        rows = self._filter_scope(self.store.get_table("shortage_alerts"), plant_id, ctx)
        sorted_rows = sorted(rows, key=lambda s: s.get("created_at", ""), reverse=True)
        sorted_rows.sort(key=lambda s: 0 if s.get("status") == "open" else 1)

        out: List[Dict[str, Any]] = []
        for s in sorted_rows[:100]:
            mat = self.store.materials_by_id.get(s.get("material_id", ""))
            ord_row = self.store.orders_by_id.get(s.get("order_id", ""))
            impacts = self.store.shortage_impacts_by_alert_id.get(s["alert_id"], [])
            out.append(
                {
                    "id": s["alert_id"],
                    "materialId": s["material_id"],
                    "materialName": (mat.get("name") if mat else None) or s["material_id"],
                    "orderId": s.get("order_id", ""),
                    "plantId": s.get("plant_id", ""),
                    "shortageDate": s.get("shortage_date", ""),
                    "deficitQuantity": _num_out(s.get("qty_short")),
                    "uom": (mat.get("unit_of_measure") if mat else None) or "PC",
                    "alertType": s.get("alert_type", ""),
                    "affectedOrdersCount": max(1, len(impacts)),
                    "revenueAtRiskInr": (
                        _num_out(ord_row.get("total_amount"))
                        if ord_row
                        else _num(s.get("qty_short")) * _num(mat.get("standard_cost") if mat else "500", 500.0)
                    ),
                    "status": (s.get("status") or "").upper(),
                    "createdAt": s.get("created_at", ""),
                }
            )
        return out

    def get_inventory_ledger(
        self,
        *,
        plant_id: Optional[str],
        material_id: Optional[str] = None,
        page: int = 1,
        limit: int = 25,
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        rows = self._filter_scope(self.store.get_table("inventory_movements"), plant_id, ctx)
        if material_id:
            rows = [m for m in rows if m.get("material_id") == material_id]

        total = len(rows)
        start = max(0, total - page * limit)
        end = max(0, total - (page - 1) * limit)
        slice_rows = list(reversed(rows[start:end]))
        return {
            "items": [
                {
                    **m,
                    "materialName": (
                        (self.store.materials_by_id.get(m.get("material_id", "")) or {}).get("name")
                        or m.get("material_id", "")
                    ),
                }
                for m in slice_rows
            ],
            "pagination": {
                "total": total,
                "page": page,
                "limit": limit,
                "totalPages": max(1, math.ceil(total / limit)),
            },
        }

    def get_transfers(
        self,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> List[Dict[str, Any]]:
        rows: List[CsvRow] = []
        for t in self.store.get_table("transfer_proposals"):
            if ctx and ctx.tenant_id and t.get("tenant_id") != ctx.tenant_id:
                continue
            if plant_id:
                if (
                    t.get("from_plant") != plant_id
                    and t.get("to_plant") != plant_id
                    and t.get("plant_id") != plant_id
                ):
                    continue
            elif ctx and "system.all" not in ctx.permissions:
                if (
                    t.get("plant_id") not in ctx.allowed_plants
                    and t.get("from_plant") not in ctx.allowed_plants
                    and t.get("to_plant") not in ctx.allowed_plants
                ):
                    continue
            rows.append(t)

        return [
            {
                **t,
                "materialName": (
                    (self.store.materials_by_id.get(t.get("material_id", "")) or {}).get("name")
                    or t.get("material_id", "")
                ),
                "quantity": _num_out(t.get("quantity")),
                "version": self.store.get_version(f"transfer:{t['transfer_id']}"),
            }
            for t in reversed(rows)
        ]

    def get_inventory_overview(
        self,
        plant_id: Optional[str],
        deduct_safety_stock: bool = True,
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        target_plant = plant_id or (ctx.plant_id if ctx else None) or "P01"
        fg_warehouse = "W04" if target_plant == "P02" else "W02"
        rm_warehouse = "W03" if target_plant == "P02" else "W01"

        # 1. Raw Materials (with bin locations & stock status)
        raw_items = self.get_inventory_summary(plant_id, deduct_safety_stock, ctx)
        stock_rows = self._filter_scope(self.store.get_table("inventory_stock"), plant_id, ctx)
        bins_by_mat: Dict[str, List[str]] = {}
        for s in stock_rows:
            mid = s.get("material_id", "")
            loc = s.get("location_id", "")
            if mid and loc and loc not in bins_by_mat.setdefault(mid, []):
                bins_by_mat[mid].append(loc)

        raw_materials: List[Dict[str, Any]] = []
        raw_on_hand_total = 0
        raw_net_total = 0
        raw_qc_hold_total = 0
        raw_low_count = 0
        for item in raw_items:
            b = item["buckets"]
            qc_blocked = b["qualityHeld"] + b["blocked"] + b["damagedOrRejected"]
            net = item["currentNetAvailable"]
            rop = item.get("reorderPoint", 0)
            if net < 0:
                stock_status = "DEFICIT"
                raw_low_count += 1
            elif rop > 0 and net <= rop:
                stock_status = "BELOW_REORDER"
                raw_low_count += 1
            elif qc_blocked > 0:
                stock_status = "QC_HOLD"
            else:
                stock_status = "HEALTHY"
            raw_on_hand_total += b["grossPhysicalOnHand"]
            raw_net_total += net
            raw_qc_hold_total += qc_blocked
            raw_materials.append(
                {
                    **item,
                    "warehouseId": rm_warehouse,
                    "locations": bins_by_mat.get(item["materialId"], []),
                    "qcHoldAndBlocked": qc_blocked,
                    "stockStatus": stock_status,
                }
            )

        # 2. Finished Goods (all products with warehouse, production, order commitments)
        bom_to_prod: Dict[str, str] = {}
        for b in self.store.get_table("bill_of_materials"):
            bom_to_prod[b.get("bom_id", "")] = b.get("product_id", "")

        pwo_rows = self._filter_scope(self.store.get_table("production_work_orders"), plant_id, ctx)
        produced_by_prod: Dict[str, float] = {}
        in_prod_by_prod: Dict[str, float] = {}
        active_pwos: List[Dict[str, Any]] = []
        for pwo in pwo_rows:
            pid = bom_to_prod.get(pwo.get("bom_id", ""), "")
            qty = _num(pwo.get("quantity"))
            st = (pwo.get("status") or "").lower()
            if st == "completed" and pid:
                produced_by_prod[pid] = produced_by_prod.get(pid, 0.0) + qty
            elif st in ("planned", "in_progress"):
                if pid:
                    in_prod_by_prod[pid] = in_prod_by_prod.get(pid, 0.0) + qty
                prod = self.store.products_by_id.get(pid) if pid else None
                active_pwos.append(
                    {
                        "pwoId": pwo.get("pwo_id", ""),
                        "orderId": pwo.get("order_id", ""),
                        "productId": pid,
                        "productName": (prod.get("name") if prod else None) or pid or pwo.get("bom_id", ""),
                        "quantity": _num_out(pwo.get("quantity")),
                        "status": st.upper(),
                        "targetDate": pwo.get("target_date", ""),
                    }
                )

        order_items = self._filter_scope(self.store.get_table("customer_order_items"), plant_id, ctx)
        dispatched_by_prod: Dict[str, float] = {}
        committed_by_prod: Dict[str, float] = {}
        for it in order_items:
            pid = it.get("product_id", "")
            qty = _num(it.get("quantity"))
            st = (it.get("line_status") or "").lower()
            if st in ("shipped", "delivered"):
                dispatched_by_prod[pid] = dispatched_by_prod.get(pid, 0.0) + qty
            elif st in ("open", "confirmed", "in_production"):
                committed_by_prod[pid] = committed_by_prod.get(pid, 0.0) + qty

        mov_rows = self._filter_scope(self.store.get_table("inventory_movements"), plant_id, ctx)
        fg_adj_by_prod: Dict[str, float] = {}
        for mv in mov_rows:
            if mv.get("movement_type") in ("fg_receipt", "fg_adjustment", "fg_issue"):
                pid = mv.get("material_id", "")
                fg_adj_by_prod[pid] = fg_adj_by_prod.get(pid, 0.0) + _num(mv.get("quantity"))

        price_by_prod: Dict[str, float] = {}
        for pl in self.store.get_table("price_lists"):
            pid = pl.get("product_id", "")
            if pid and (pl.get("price_tier") == "A" or pid not in price_by_prod):
                price_by_prod[pid] = _num(pl.get("unit_price"))

        finished_goods: List[Dict[str, Any]] = []
        fg_ready_total = 0
        fg_in_prod_total = 0
        fg_committed_total = 0
        for p in self.store.get_table("products"):
            pid = p.get("product_id", "")
            produced = produced_by_prod.get(pid, 0.0)
            dispatched = dispatched_by_prod.get(pid, 0.0)
            adj = fg_adj_by_prod.get(pid, 0.0)
            ready = max(0, round(produced - dispatched + adj))
            in_prod = round(in_prod_by_prod.get(pid, 0.0))
            committed = round(committed_by_prod.get(pid, 0.0))
            if ready >= committed and ready > 0:
                fg_status = "READY"
            elif ready > 0:
                fg_status = "LOW_STOCK"
            elif committed > 0 or in_prod > 0:
                fg_status = "BUILD_NEEDED"
            else:
                fg_status = "NO_STOCK"
            fg_ready_total += ready
            fg_in_prod_total += in_prod
            fg_committed_total += committed
            finished_goods.append(
                {
                    "productId": pid,
                    "sku": p.get("sku", pid),
                    "name": p.get("name", pid),
                    "warehouseId": fg_warehouse,
                    "zone": "FG-A / DISPATCH",
                    "readyUnits": ready,
                    "inProductionUnits": in_prod,
                    "committedUnits": committed,
                    "dispatchedUnits": round(dispatched),
                    "unitPrice": round(price_by_prod.get(pid, 14999)),
                    "status": fg_status,
                }
            )
        finished_goods.sort(key=lambda x: (-(x["readyUnits"]), -(x["committedUnits"]), x["productId"]))

        # 3. Typical Inventory Workflow Datasets
        receiving = self.get_inbound_receipts(plant_id=plant_id, page=1, limit=15, ctx=ctx)["items"]
        qc_held_materials = [rm for rm in raw_materials if rm["qcHoldAndBlocked"] > 0]

        cc_rows = self._filter_scope(self.store.get_table("cycle_counts"), plant_id, ctx)
        cycle_counts = []
        for cc in list(reversed(cc_rows))[:15]:
            mid = cc.get("material_id", "")
            mat = self.store.materials_by_id.get(mid)
            prod = self.store.products_by_id.get(mid)
            cycle_counts.append(
                {
                    "countId": cc.get("count_id", ""),
                    "materialId": mid,
                    "materialName": (mat.get("name") if mat else None) or (prod.get("name") if prod else None) or mid,
                    "locationId": cc.get("location_id", ""),
                    "systemQty": _num_out(cc.get("system_qty")),
                    "countedQty": _num_out(cc.get("counted_qty")),
                    "varianceQty": _num_out(cc.get("variance_qty")),
                    "countDate": cc.get("count_date", ""),
                    "countedBy": cc.get("counted_by", ""),
                }
            )

        shortages = self.get_shortages(plant_id, ctx)
        open_shortages_count = sum(1 for s in shortages if s["status"] in ("OPEN", "SOURCING_INITIATED"))

        rep_rows = self._filter_scope(self.store.get_table("replenishment_proposals"), plant_id, ctx)
        replenishments = [
            {
                "proposalId": r.get("proposal_id", ""),
                "materialId": r.get("material_id", ""),
                "materialName": ((self.store.materials_by_id.get(r.get("material_id", "")) or {}).get("name")) or r.get("material_id", ""),
                "qtyNeeded": _num_out(r.get("qty_needed")),
                "rationale": r.get("rationale", ""),
                "status": (r.get("status") or "").upper(),
                "createdAt": r.get("created_at", ""),
            }
            for r in list(reversed(rep_rows))[:15]
        ]

        res_rows = self._filter_scope(self.store.get_table("stock_reservations"), plant_id, ctx)
        reservations = [
            {
                "reservationId": r.get("reservation_id", ""),
                "orderId": r.get("order_id", ""),
                "bomId": r.get("bom_id", ""),
                "quantity": _num_out(r.get("quantity")),
                "reservationType": (r.get("reservation_type") or "soft").upper(),
                "expiresAt": r.get("expires_at", ""),
            }
            for r in list(reversed(res_rows))[:15]
        ]

        transfers = self.get_transfers(plant_id, ctx)
        pending_transfers_count = sum(
            1 for t in transfers if (t.get("status") or "").lower() in ("proposed", "approved", "execution_requested")
        )
        movements = self.get_inventory_ledger(plant_id=plant_id, page=1, limit=25, ctx=ctx)["items"]

        storage_locations = [
            {
                "locationId": loc.get("location_id", ""),
                "warehouseId": loc.get("warehouse_id", ""),
                "zone": loc.get("zone", ""),
                "bin": loc.get("bin", ""),
            }
            for loc in self.store.get_table("storage_locations")
            if loc.get("warehouse_id") in (fg_warehouse, rm_warehouse)
        ]

        return {
            "plantId": target_plant,
            "finishedGoodsWarehouse": fg_warehouse,
            "rawMaterialWarehouse": rm_warehouse,
            "storageLocations": storage_locations,
            "totals": {
                "finishedGoodsSkus": len(finished_goods),
                "finishedGoodsReadyUnits": fg_ready_total,
                "finishedGoodsInProduction": fg_in_prod_total,
                "finishedGoodsCommitted": fg_committed_total,
                "rawMaterialCount": len(raw_materials),
                "rawMaterialOnHandUnits": raw_on_hand_total,
                "rawMaterialNetAvailableUnits": raw_net_total,
                "rawMaterialQcHoldUnits": raw_qc_hold_total,
                "rawMaterialLowCount": raw_low_count,
                "openShortagesCount": open_shortages_count,
                "pendingTransfersCount": pending_transfers_count,
                "pendingQcCount": sum(1 for g in receiving if g.get("qmsDisposition") in ("QUARANTINE", "FAIL")),
            },
            "finishedGoods": finished_goods,
            "rawMaterials": raw_materials,
            "workflow": {
                "receivingGrns": receiving,
                "activeWorkOrders": active_pwos[:15],
                "qcHeldMaterials": qc_held_materials,
                "cycleCounts": cycle_counts,
                "shortages": shortages[:25],
                "replenishments": replenishments,
                "reservations": reservations,
                "transfers": transfers[:25],
                "movements": movements,
            },
        }

    def get_rfqs(
        self,
        *,
        plant_id: Optional[str],
        page: int = 1,
        limit: int = 25,
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        rows = self._filter_scope(self.store.get_table("rfqs"), plant_id, ctx)
        sorted_rows = list(reversed(rows))
        total = len(sorted_rows)
        offset = (page - 1) * limit
        slice_rows = sorted_rows[offset : offset + limit]

        pos = self.store.get_table("purchase_orders")
        items: List[Dict[str, Any]] = []
        for rfq in slice_rows:
            quotes = []
            for q in self.store.quotes_by_rfq_id.get(rfq["rfq_id"], []):
                sup = self.store.suppliers_by_id.get(q.get("supplier_id", ""))
                scores = self.store.scorecards_by_supplier_id.get(q.get("supplier_id", ""), [])
                latest_score = scores[-1] if scores else None
                risk_tier = sup.get("risk_tier") if sup else ""
                quotes.append(
                    {
                        "quoteId": q["quote_id"],
                        "supplierId": q.get("supplier_id", ""),
                        "supplierName": (sup.get("name") if sup else None) or q.get("supplier_id", ""),
                        "supplierCountry": (sup.get("country") if sup else None) or "IN",
                        "unitPriceInr": _num_out(q.get("price")),
                        "leadTimeDays": _num_out(q.get("lead_time")),
                        "freightInr": _num_out(q.get("freight")),
                        "landedCostInr": _num_out(q.get("landed_cost")),
                        "qualityRating": round(100 - _num(latest_score.get("reject_rate"))) if latest_score else 96,
                        "esgScore": 92 if risk_tier == "A" else (84 if risk_tier == "B" else 76),
                        "isRecommended": _bool(q.get("is_selected")),
                    }
                )

            awards = self.store.awards_by_rfq_id.get(rfq["rfq_id"], [])
            award = next(
                (a for a in awards if not ctx or not ctx.tenant_id or a.get("tenant_id") == ctx.tenant_id),
                None,
            )
            po = next(
                (
                    p
                    for p in pos
                    if p.get("rfq_id") == rfq["rfq_id"]
                    and (not ctx or not ctx.tenant_id or p.get("tenant_id") == ctx.tenant_id)
                ),
                None,
            )
            po_lines = self.store.po_lines_by_po_id.get(po["po_id"], []) if po else []
            mat_id = po_lines[0].get("material_id", "MAT-0001") if po_lines else "MAT-0001"
            mat = self.store.materials_by_id.get(mat_id)
            decided_user = self.store.users_by_id.get(award.get("decided_by", "")) if award else None

            target_qty = (
                _num_out(award.get("awarded_quantity"))
                if award
                else (sum(_num(l.get("quantity")) for l in po_lines) or 1000)
            )
            if isinstance(target_qty, float) and target_qty.is_integer():
                target_qty = int(target_qty)

            items.append(
                {
                    "id": rfq["rfq_id"],
                    "rfqNumber": rfq["rfq_id"],
                    "proposalId": rfq.get("proposal_id", ""),
                    "plantId": rfq.get("plant_id", ""),
                    "materialId": mat_id,
                    "materialName": (mat.get("name") if mat else None) or "Electronic Assembly Component",
                    "targetQuantity": target_qty,
                    "requiredDate": rfq.get("deadline", ""),
                    "status": (rfq.get("status") or "").upper(),
                    "quotes": quotes,
                    "awardDecision": (
                        {
                            "awardId": award["award_id"],
                            "quoteId": award.get("quote_id", ""),
                            "recommendedBy": award.get("recommended_by", ""),
                            "decidedBy": (
                                f"{decided_user['name']} ({decided_user['role']})"
                                if decided_user
                                else award.get("decided_by", "")
                            ),
                            "reason": award.get("reason", ""),
                            "decidedAt": award.get("decided_at", ""),
                        }
                        if award
                        else None
                    ),
                    "linkedPoId": po["po_id"] if po else None,
                }
            )

        return {
            "items": items,
            "pagination": {
                "total": total,
                "page": page,
                "limit": limit,
                "totalPages": max(1, math.ceil(total / limit)),
            },
        }

    def get_purchase_orders(
        self,
        *,
        plant_id: Optional[str],
        page: int = 1,
        limit: int = 25,
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        rows = self._filter_scope(self.store.get_table("purchase_orders"), plant_id, ctx)
        sorted_rows = sorted(rows, key=lambda p: p.get("created_at", ""), reverse=True)
        sorted_rows.sort(key=lambda p: 0 if p.get("status") != "closed" else 1)

        total = len(sorted_rows)
        offset = (page - 1) * limit
        items = []
        for po in sorted_rows[offset : offset + limit]:
            sup = self.store.suppliers_by_id.get(po.get("supplier_id", ""))
            lines = self.store.po_lines_by_po_id.get(po["po_id"], [])
            items.append(
                {
                    **po,
                    "supplierName": (sup.get("name") if sup else None) or po.get("supplier_id", ""),
                    "totalCost": _num_out(po.get("total_cost")),
                    "linesCount": len(lines),
                    "lines": lines,
                }
            )
        return {
            "items": items,
            "pagination": {
                "total": total,
                "page": page,
                "limit": limit,
                "totalPages": max(1, math.ceil(total / limit)),
            },
        }

    def get_approvals(
        self,
        *,
        plant_id: Optional[str],
        scope: str,
        status: Optional[str] = None,
        page: int = 1,
        limit: int = 25,
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        rows = self._filter_scope(self.store.get_table("approval_requests"), plant_id, ctx)
        if status and status != "ALL":
            status_low = status.lower()
            rows = [a for a in rows if (a.get("status") or "").lower() == status_low]

        sorted_rows = sorted(rows, key=lambda a: a.get("requested_at", ""), reverse=True)
        sorted_rows.sort(key=lambda a: 0 if a.get("status") == "pending" else 1)

        total = len(sorted_rows)
        offset = (page - 1) * limit
        items = []
        for a in sorted_rows[offset : offset + limit]:
            steps = self.store.approval_steps_by_approval_id.get(a["approval_id"], [])
            usr = self.store.users_by_id.get(a.get("approver_user_id", ""))
            subj_type = a.get("subject_type", "")
            items.append(
                {
                    "id": a["approval_id"],
                    "taskId": a.get("task_id", ""),
                    "subjectType": subj_type,
                    "subjectReference": a.get("subject_id", ""),
                    "title": f"{subj_type.replace('_', ' ').upper()}: {a.get('subject_id', '')}",
                    "amountInr": _num_out(a.get("amount")),
                    "approvalLevel": a.get("approval_level", ""),
                    "status": "ACTIONABLE" if a.get("status") == "pending" else (a.get("status") or "").upper(),
                    "assignedUserId": a.get("approver_user_id", ""),
                    "assignedUserName": (usr.get("name") if usr else None) or a.get("approver_user_id", ""),
                    "assignedRole": (
                        steps[0].get("approver_role")
                        if steps
                        else ((usr.get("role") if usr else None) or "Order Commitment Approver")
                    ),
                    "reason": a.get("decision_reason") or None,
                    "requestedAt": a.get("requested_at", ""),
                    "responseAt": a.get("response_at") or None,
                    "dueAt": a.get("due_at", ""),
                    "plantId": a.get("plant_id", ""),
                    "version": self.store.get_version(f"approval:{a['approval_id']}"),
                    "steps": steps,
                }
            )

        return {
            "items": items,
            "pagination": {
                "total": total,
                "page": page,
                "limit": limit,
                "totalPages": max(1, math.ceil(total / limit)),
            },
        }

    def get_inbound_receipts(
        self,
        *,
        plant_id: Optional[str],
        page: int = 1,
        limit: int = 25,
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        grns = self._filter_scope(self.store.get_table("goods_receipt_notes"), plant_id, ctx)
        sorted_rows = sorted(grns, key=lambda g: g.get("arrival_date", ""), reverse=True)
        sorted_rows.sort(key=lambda g: 0 if g.get("status") == "partially_accepted" else 1)

        total = len(sorted_rows)
        offset = (page - 1) * limit
        items = []
        for g in sorted_rows[offset : offset + limit]:
            po = self.store.po_by_id.get(g.get("po_id", ""))
            sup = self.store.suppliers_by_id.get(po.get("supplier_id", "")) if po else None
            lines = self.store.grn_lines_by_grn_id.get(g["grn_id"], [])
            received_qty = sum(_num(l.get("qty_received")) for l in lines)
            rejected_qty = sum(_num(l.get("qty_rejected")) for l in lines)
            qc_list = [
                self.store.qc_by_grn_line_id[l["grn_line_id"]]
                for l in lines
                if l["grn_line_id"] in self.store.qc_by_grn_line_id
            ]
            has_fail = any(q.get("result") == "fail" for q in qc_list)
            has_conditional = any(q.get("result") == "conditional" for q in qc_list)
            qms_disposition = "FAIL" if has_fail else ("QUARANTINE" if has_conditional else "PASS")
            items.append(
                {
                    "id": g["grn_id"],
                    "grnNumber": g["grn_id"],
                    "poNumber": g.get("po_id", ""),
                    "asnNumber": g.get("asn_id", ""),
                    "supplierName": (
                        (sup.get("name") if sup else None)
                        or (po.get("supplier_id") if po else None)
                        or "Unknown Supplier"
                    ),
                    "plantId": g.get("plant_id", ""),
                    "receivedAt": g.get("arrival_date", ""),
                    "receivedQty": int(received_qty) if float(received_qty).is_integer() else received_qty,
                    "discrepancyQty": int(rejected_qty) if float(rejected_qty).is_integer() else rejected_qty,
                    "status": g.get("status", ""),
                    "qmsDisposition": qms_disposition,
                    "quarantineReleased": g.get("status") == "accepted" and has_conditional,
                }
            )

        return {
            "items": items,
            "pagination": {
                "total": total,
                "page": page,
                "limit": limit,
                "totalPages": max(1, math.ceil(total / limit)),
            },
        }

    def get_shipments(
        self,
        *,
        plant_id: Optional[str],
        page: int = 1,
        limit: int = 25,
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        rows = self._filter_scope(self.store.get_table("shipments"), plant_id, ctx)
        sorted_rows = sorted(rows, key=lambda s: s.get("dispatch_date", ""), reverse=True)
        sorted_rows.sort(key=lambda s: 0 if s.get("status") == "in_transit" else 1)

        total = len(sorted_rows)
        offset = (page - 1) * limit
        items = []
        for s in sorted_rows[offset : offset + limit]:
            ord_row = self.store.orders_by_id.get(s.get("order_id", ""))
            cust = self.store.customers_by_id.get(ord_row.get("customer_id", "")) if ord_row else None
            carrier = self.store.carriers_by_id.get(s.get("carrier_id", ""))
            pkgs = self.store.packages_by_shipment_id.get(s["shipment_id"], [])
            ewb = self.store.eway_by_shipment_id.get(s["shipment_id"])
            pod = self.store.pod_by_shipment_id.get(s["shipment_id"])
            total_units = sum(_num(p.get("quantity")) for p in pkgs)
            items.append(
                {
                    "id": s["shipment_id"],
                    "shipmentNumber": s["shipment_id"],
                    "orderNumber": s.get("order_id", ""),
                    "customerName": (
                        (cust.get("name") if cust else None)
                        or (ord_row.get("customer_id") if ord_row else None)
                        or "Customer"
                    ),
                    "carrierName": (carrier.get("name") if carrier else None) or s.get("carrier_id", ""),
                    "plantId": s.get("plant_id", ""),
                    "dispatchDate": s.get("dispatch_date", ""),
                    "eta": s.get("eta", ""),
                    "vehicleNo": s.get("vehicle_no", ""),
                    "packagesCount": len(pkgs),
                    "totalUnits": int(total_units) if float(total_units).is_integer() else total_units,
                    "truckBookingApproved": s.get("status") not in ("planned", "pending_booking"),
                    "eWayBillNumber": ewb.get("ewb_no") if ewb else "Pending",
                    "status": s.get("status", ""),
                    "podStatus": (
                        ("VERIFIED" if pod.get("discrepancy_status") == "none" else "DISPUTED")
                        if pod
                        else "PENDING"
                    ),
                }
            )

        return {
            "items": items,
            "pagination": {
                "total": total,
                "page": page,
                "limit": limit,
                "totalPages": max(1, math.ceil(total / limit)),
            },
        }

    def get_shipment_detail(
        self,
        shipment_id: str,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        s = self.store.shipments_by_id.get(shipment_id)
        if not s:
            raise HttpError(404, "SHIPMENT_NOT_FOUND", f"Shipment {shipment_id} not found.")
        if ctx:
            assert_entity_scope(ctx, s, f"Shipment {shipment_id}", plant_id)
        elif plant_id and s.get("plant_id") != plant_id:
            raise HttpError(
                403,
                "PLANT_SCOPE_FORBIDDEN",
                f"Shipment {shipment_id} belongs to plant {s.get('plant_id')}",
            )

        carrier = self.store.carriers_by_id.get(s.get("carrier_id", ""))
        ewb = self.store.eway_by_shipment_id.get(s["shipment_id"])
        pod = self.store.pod_by_shipment_id.get(s["shipment_id"])
        tracking = self.store.tracking_by_shipment_id.get(s["shipment_id"], [])
        pkgs = self.store.packages_by_shipment_id.get(s["shipment_id"], [])

        return {
            "id": s["shipment_id"],
            "orderId": s.get("order_id", ""),
            "plantId": s.get("plant_id", ""),
            "carrierName": (carrier.get("name") if carrier else None) or s.get("carrier_id", ""),
            "vehicleNo": s.get("vehicle_no", ""),
            "dispatchDate": s.get("dispatch_date", ""),
            "eta": s.get("eta", ""),
            "status": s.get("status", ""),
            "eWayBillNumber": ewb.get("ewb_no") if ewb else "Pending",
            "packages": pkgs,
            "trackingEvents": tracking,
            "pod": (
                {
                    "podId": pod["pod_id"],
                    "deliveredAt": pod.get("delivered_at", ""),
                    "signedBy": pod.get("signed_by", ""),
                    "receiverDesignation": pod.get("receiver_designation", ""),
                    "receiverOrganisation": pod.get("receiver_organisation", ""),
                    "discrepancyStatus": pod.get("discrepancy_status", ""),
                }
                if pod
                else None
            ),
        }

    def get_pod_detail(
        self,
        pod_id: str,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        pod = self.store.pod_by_id.get(pod_id)
        if not pod:
            raise HttpError(404, "POD_NOT_FOUND", f"Proof of Delivery {pod_id} not found.")
        if ctx:
            assert_entity_scope(ctx, pod, f"POD {pod_id}", plant_id)
        elif plant_id and pod.get("plant_id") != plant_id:
            raise HttpError(
                403,
                "PLANT_SCOPE_FORBIDDEN",
                f"POD {pod_id} belongs to plant {pod.get('plant_id')}",
            )
        shp = self.store.shipments_by_id.get(pod.get("shipment_id", ""))
        return {
            "podId": pod["pod_id"],
            "shipmentId": pod.get("shipment_id", ""),
            "orderId": shp.get("order_id") if shp else None,
            "documentId": pod.get("document_id", ""),
            "deliveredAt": pod.get("delivered_at", ""),
            "signedBy": pod.get("signed_by", ""),
            "receiverDesignation": pod.get("receiver_designation", ""),
            "receiverOrganisation": pod.get("receiver_organisation", ""),
            "discrepancyStatus": pod.get("discrepancy_status", ""),
            "plantId": pod.get("plant_id", ""),
        }

    def get_agent_operations(
        self,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        agents = [
            a
            for a in self.store.get_table("agents")
            if not ctx or not ctx.tenant_id or a.get("tenant_id") == ctx.tenant_id
        ]
        tasks = self._filter_scope(self.store.get_table("workflow_tasks"), plant_id, ctx)
        llm_calls = self._filter_scope(self.store.get_table("llm_calls"), plant_id, ctx)
        exceptions = self._filter_scope(self.store.get_table("workflow_exceptions"), plant_id, ctx)

        agent_stats = []
        for ag in agents:
            ag_id = ag["agent_id"]
            ag_tasks = [t for t in tasks if t.get("agent_id") == ag_id]
            ag_calls = [c for c in llm_calls if c.get("agent_id") == ag_id]
            avg_latency = (
                round(sum(_num(c.get("latency_ms")) for c in ag_calls) / len(ag_calls))
                if ag_calls
                else 250
            )
            latest_task = ag_tasks[-1] if ag_tasks else None
            is_active = _bool(ag.get("is_active"))
            agent_stats.append(
                {
                    "id": ag_id,
                    "name": ag.get("name", ""),
                    "domain": (ag.get("domain") or "").upper(),
                    "isActive": is_active,
                    "tasksCompleted": len(ag_tasks),
                    "avgLatencyMs": avg_latency,
                    "status": "HEALTHY" if is_active else "INACTIVE",
                    "currentTask": (
                        latest_task.get("llm_reasoning_summary")
                        if latest_task and latest_task.get("llm_reasoning_summary")
                        else f"Monitoring {ag.get('domain', '')} domain queue"
                    ),
                }
            )

        return {
            "agents": agent_stats,
            "exceptionsCount": len(exceptions),
            "openExceptionsCount": sum(1 for e in exceptions if e.get("status") != "resolved"),
            "recentExceptions": list(reversed(exceptions[-15:])),
        }

    def get_agent_pipeline(
        self,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        inbound = self._filter_scope(self.store.get_table("inbound_messages"), plant_id, ctx)
        channel_counts = {
            "email": sum(1 for m in inbound if (m.get("channel") or "").lower() == "email"),
            "portal": sum(1 for m in inbound if (m.get("channel") or "").lower() == "portal"),
            "EDI": sum(1 for m in inbound if (m.get("channel") or "").upper() == "EDI"),
            "ERP": sum(1 for m in inbound if (m.get("channel") or "").upper() == "ERP"),
        }
        orders = self._filter_scope(self.store.get_table("customer_orders"), plant_id, ctx)
        docs_count = len(self._filter_scope(self.store.get_table("trade_documents"), plant_id, ctx))
        workflows = self._filter_scope(self.store.get_table("workflows"), plant_id, ctx)
        tasks = self._filter_scope(self.store.get_table("workflow_tasks"), plant_id, ctx)
        llm_calls = self._filter_scope(self.store.get_table("llm_calls"), plant_id, ctx)
        policy_rules = self._filter_scope(self.store.get_table("policy_rules"), plant_id, ctx)
        finance_checks = self._filter_scope(self.store.get_table("finance_checks"), plant_id, ctx)
        reservations = self._filter_scope(self.store.get_table("stock_reservations"), plant_id, ctx)
        purchase_orders = self._filter_scope(self.store.get_table("purchase_orders"), plant_id, ctx)
        shipments = self._filter_scope(self.store.get_table("shipments"), plant_id, ctx)
        approvals = self._filter_scope(self.store.get_table("approval_requests"), plant_id, ctx)
        outbound = self._filter_scope(self.store.get_table("outbound_messages"), plant_id, ctx)
        events = self._filter_scope(self.store.get_table("workflow_events"), plant_id, ctx)
        grounding = self._filter_scope(self.store.get_table("grounding_checks"), plant_id, ctx)
        passed_grounding = sum(1 for g in grounding if _bool(g.get("passed")))

        def _agent_metric(agent_id: str, fallback_name: str, domain: str) -> Dict[str, Any]:
            ag = self.store.agents_by_id.get(agent_id)
            ag_tasks = [t for t in tasks if t.get("agent_id") == agent_id]
            ag_calls = [c for c in llm_calls if c.get("agent_id") == agent_id]
            avg_lat = (
                round(sum(_num(c.get("latency_ms")) for c in ag_calls) / len(ag_calls))
                if ag_calls
                else 180
            )
            return {
                "agentId": agent_id,
                "name": (ag.get("name") if ag else None) or fallback_name,
                "domain": domain,
                "tasksCount": len(ag_tasks),
                "avgLatencyMs": avg_lat,
                "isActive": _bool(ag.get("is_active")) if ag else True,
            }

        return {
            "plantId": plant_id or "ALL",
            "triggerCount": len(orders),
            "sources": [
                {"id": "email", "label": "Email", "count": channel_counts["email"]},
                {"id": "portal", "label": "Portal", "count": channel_counts["portal"]},
                {"id": "EDI", "label": "EDI / API", "count": channel_counts["EDI"]},
                {"id": "ERP", "label": "ERP", "count": channel_counts["ERP"]},
            ],
            "intake": {
                **_agent_metric("A-INT", "Intake Watcher", "intake"),
                "documentsExtracted": docs_count,
                "messagesIngested": len(inbound),
            },
            "orchestrator": {
                **_agent_metric("A-ORC", "Orchestrator", "orchestration"),
                "workflowsTotal": len(workflows),
                "workflowsActive": sum(1 for w in workflows if w.get("status") != "completed"),
            },
            "specialists": [
                _agent_metric("A-INV", "Inventory", "inventory"),
                _agent_metric("A-RFQ", "RFQ", "rfq"),
                _agent_metric("A-SUP", "Supplier", "supplier"),
                _agent_metric("A-LOG", "Logistics", "logistics"),
                _agent_metric("A-ORD", "Order & Context", "order"),
            ],
            "policyCheck": {
                "activeRulesCount": sum(1 for r in policy_rules if _bool(r.get("active"))),
                "financeChecksCount": len(finance_checks),
                "passedCount": sum(
                    1 for f in finance_checks if _bool(f.get("credit_ok")) and _bool(f.get("margin_ok"))
                ),
            },
            "actions": {
                "reserveStockCount": len(reservations),
                "purchaseOrdersCount": len(purchase_orders),
                "shipmentsCount": len(shipments),
                "approvalsTotalCount": len(approvals),
                "approvalsPendingCount": sum(1 for a in approvals if a.get("status") == "pending"),
                "confirmationsSentCount": len(outbound),
            },
            "auditOutcomes": {
                "eventsLoggedCount": len(events),
                "groundingTotalCount": len(grounding),
                "groundingPassedPct": (
                    round((passed_grounding / len(grounding)) * 100.0, 1) if grounding else 100
                ),
            },
        }

    def get_audit_telemetry(
        self,
        *,
        plant_id: Optional[str],
        page: int = 1,
        limit: int = 25,
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        calls = self._filter_scope(self.store.get_table("llm_calls"), plant_id, ctx)
        total = len(calls)
        start = max(0, total - page * limit)
        end = max(0, total - (page - 1) * limit)
        slice_rows = list(reversed(calls[start:end]))

        items = []
        for c in slice_rows:
            agent = self.store.agents_by_id.get(c.get("agent_id", ""))
            grd = self.store.grounding_checks_by_task_id.get(c.get("task_id", ""))
            tools = self.store.tool_executions_by_task_id.get(c.get("task_id", ""), [])
            tokens_used = _num(c.get("input_tokens")) + _num(c.get("output_tokens"))
            items.append(
                {
                    "id": c["call_id"],
                    "taskId": c.get("task_id", ""),
                    "workflowId": c.get("task_id", ""),
                    "agentId": c.get("agent_id", ""),
                    "agentName": (agent.get("name") if agent else None) or c.get("agent_id", ""),
                    "toolName": (tools[0].get("tool_name") if tools else None) or c.get("prompt_version", ""),
                    "model": f"{c.get('provider', '')}/{c.get('model', '')}",
                    "tokensUsed": int(tokens_used) if float(tokens_used).is_integer() else tokens_used,
                    "costInr": round(_num(c.get("cost_usd")) * 84.0, 2),
                    "latencyMs": _num_out(c.get("latency_ms")),
                    "groundingScore": 1.0 if (grd and _bool(grd.get("passed"))) else 0.85,
                    "timestamp": c.get("created_at", ""),
                }
            )

        return {
            "items": items,
            "pagination": {
                "total": total,
                "page": page,
                "limit": limit,
                "totalPages": max(1, math.ceil(total / limit)),
            },
        }

    def get_suppliers(self, ctx: Optional[RequestContext] = None) -> List[Dict[str, Any]]:
        sup_mats: Dict[str, List[Dict[str, Any]]] = {}
        for sm in self.store.get_table("supplier_materials"):
            sid = sm.get("supplier_id", "")
            mid = sm.get("material_id", "")
            mat = self.store.materials_by_id.get(mid)
            if sid and mid:
                sup_mats.setdefault(sid, []).append(
                    {
                        "materialId": mid,
                        "code": (mat.get("code") if mat else None) or mid,
                        "name": (mat.get("name") if mat else None) or mid,
                        "unitPrice": _num_out(sm.get("unit_price") or (mat.get("standard_cost") if mat else 0)),
                        "leadTimeDays": _num_out(sm.get("lead_time_days"), 7),
                    }
                )
        delays_by_sup: Dict[str, int] = {}
        for d in self.store.get_table("supplier_delay_events"):
            sid = d.get("supplier_id", "")
            if sid:
                delays_by_sup[sid] = delays_by_sup.get(sid, 0) + 1
        pos_by_sup: Dict[str, int] = {}
        for po in self.store.get_table("purchase_orders"):
            sid = po.get("supplier_id", "")
            if sid and (po.get("status") or "").lower() not in ("closed", "cancelled"):
                pos_by_sup[sid] = pos_by_sup.get(sid, 0) + 1
        risk_by_sup: Dict[str, str] = {}
        for ra in self.store.get_table("supplier_risk_assessments"):
            sid = ra.get("supplier_id", "")
            if sid:
                risk_by_sup[sid] = ra.get("overall_risk_level") or ra.get("risk_level") or ""

        out = []
        for s in self.store.get_table("suppliers"):
            if ctx and ctx.tenant_id and s.get("tenant_id") != ctx.tenant_id:
                continue
            sid = s["supplier_id"]
            scores = self.store.scorecards_by_supplier_id.get(sid, [])
            latest = scores[-1] if scores else None
            out.append(
                {
                    **s,
                    "onTimePct": _num_out(latest.get("on_time_pct")) if latest else 95,
                    "fillRate": _num_out(latest.get("fill_rate")) if latest else 98,
                    "rejectRate": _num_out(latest.get("reject_rate")) if latest else 0.5,
                    "suppliedMaterials": sup_mats.get(sid, []),
                    "openDelaysCount": delays_by_sup.get(sid, 0),
                    "activePosCount": pos_by_sup.get(sid, 0),
                    "riskAssessment": risk_by_sup.get(sid) or f"Tier {s.get('risk_tier', 'B')}",
                }
            )
        return out

    def get_production_readiness(
        self,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        work_centers = self._filter_scope(self.store.get_table("work_centers"), plant_id, ctx)
        bom_to_prod: Dict[str, str] = {
            b.get("bom_id", ""): b.get("product_id", "")
            for b in self.store.get_table("bill_of_materials")
        }
        all_pwos = self._filter_scope(self.store.get_table("production_work_orders"), plant_id, ctx)
        sorted_pwos = sorted(all_pwos, key=lambda r: r.get("created_at", ""), reverse=True)
        sorted_pwos.sort(
            key=lambda r: 0
            if (r.get("status") or "").lower() == "in_progress"
            else (1 if (r.get("status") or "").lower() == "planned" else 2)
        )

        enriched_pwos = []
        for r in sorted_pwos[:80]:
            pid = bom_to_prod.get(r.get("bom_id", ""), "")
            prod = self.store.products_by_id.get(pid) if pid else None
            ord_row = self.store.orders_by_id.get(r.get("order_id", ""))
            cust = self.store.customers_by_id.get(ord_row.get("customer_id", "")) if ord_row else None
            enriched_pwos.append(
                {
                    **r,
                    "productId": pid,
                    "sku": (prod.get("sku") if prod else None) or pid,
                    "productName": (prod.get("name") if prod else None) or pid or r.get("bom_id", ""),
                    "customerName": (cust.get("name") if cust else None) or (ord_row.get("customer_id") if ord_row else ""),
                }
            )

        summary = {
            "total": len(all_pwos),
            "planned": sum(1 for r in all_pwos if (r.get("status") or "").lower() == "planned"),
            "inProgress": sum(1 for r in all_pwos if (r.get("status") or "").lower() == "in_progress"),
            "completed": sum(1 for r in all_pwos if (r.get("status") or "").lower() == "completed"),
            "totalDailyCapacity": sum(_num_out(w.get("daily_capacity")) for w in work_centers),
        }
        return {"workCenters": work_centers, "workOrders": enriched_pwos, "summary": summary}

    def advance_work_order(
        self,
        pwo_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
    ) -> Dict[str, Any]:
        pwo = next(
            (w for w in self.store.get_table("production_work_orders") if w.get("pwo_id") == pwo_id),
            None,
        )
        if not pwo:
            raise HttpError(404, "PWO_NOT_FOUND", f"Work order {pwo_id} not found.")
        assert_entity_scope(ctx, pwo, f"Work Order {pwo_id}")

        action = str(payload.get("action") or "").upper()
        if action not in ("START", "COMPLETE"):
            raise HttpError(400, "INVALID_PWO_ACTION", "action must be START or COMPLETE.")

        now = self._now_str()
        next_status = "in_progress" if action == "START" else "completed"
        start_date = pwo.get("start_date") or now[:10]
        finish_date = now[:10] if action == "COMPLETE" else pwo.get("finish_date", "")

        bom = self.store.boms_by_id.get(pwo.get("bom_id", ""))
        product_id = (bom.get("product_id") if bom else None) or ""
        plant_id = pwo.get("plant_id") or ctx.plant_id or "P01"
        fg_loc = "LOC-W04-FG-A" if plant_id == "P02" else "LOC-W02-FG-A"
        qty = _num_out(pwo.get("quantity"), 0)

        def _tx_fn(tx: StoreTransaction) -> None:
            next_pwo: CsvRow = {
                **pwo,
                "status": next_status,
                "start_date": start_date,
                "finish_date": finish_date,
                "updated_at": now,
            }
            tx.upsert("production_work_orders", next_pwo, pwo)

            if action == "COMPLETE" and product_id and qty > 0:
                mov_id = f"MOV-{self._next_seq_number('inventory_movements', 'movement_id', 'MOV-'):07d}"
                tx.upsert(
                    "inventory_movements",
                    {
                        "movement_id": mov_id,
                        "material_id": product_id,
                        "location_id": fg_loc,
                        "lot_id": "",
                        "movement_type": "fg_receipt",
                        "quantity": str(int(round(qty))),
                        "reference": pwo_id,
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": now,
                        "updated_at": now,
                    },
                    None,
                )

            ord_row = self.store.orders_by_id.get(pwo.get("order_id", ""))
            if ord_row and action == "START" and (ord_row.get("status") or "").lower() in ("confirmed", "promised"):
                tx.upsert(
                    "customer_orders",
                    {**ord_row, "status": "in_production", "updated_at": now},
                    ord_row,
                )

        self.store.run_transaction(self._actor(ctx), f"PWO_{action}", _tx_fn)
        return {
            "pwoId": pwo_id,
            "status": next_status,
            "message": (
                f"Started work order {pwo_id}"
                if action == "START"
                else f"Completed {pwo_id} and moved {qty:,} units into {fg_loc}"
            ),
        }

    def get_admin_directory(self, ctx: Optional[RequestContext] = None) -> Dict[str, Any]:
        return {
            "tenants": [
                t
                for t in self.store.get_table("tenants")
                if not ctx or not ctx.tenant_id or t.get("tenant_id") == ctx.tenant_id
            ],
            "plants": self._filter_scope(self.store.get_table("plants"), None, ctx),
            "users": self._filter_scope(self.store.get_table("users_and_roles"), None, ctx),
            "policies": self._filter_scope(self.store.get_table("policy_rules"), None, ctx),
            "slaPolicies": self._filter_scope(self.store.get_table("sla_policies"), None, ctx),
        }

    def get_exceptions(
        self,
        *,
        plant_id: Optional[str],
        status: Optional[str] = None,
        page: int = 1,
        limit: int = 25,
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        rows = self._filter_scope(self.store.get_table("workflow_exceptions"), plant_id, ctx)
        if status and status != "ALL":
            status_low = status.lower()
            rows = [e for e in rows if (e.get("status") or "").lower() == status_low]

        sorted_rows = sorted(rows, key=lambda e: e.get("created_at", ""), reverse=True)
        sorted_rows.sort(key=lambda e: 0 if e.get("status") != "resolved" else 1)

        mapped = []
        for e in sorted_rows:
            wf = self.store.workflows_by_id.get(e.get("workflow_id", ""))
            mapped.append(
                {
                    "id": e["exception_id"],
                    "exceptionId": e["exception_id"],
                    "workflowId": e.get("workflow_id", ""),
                    "orderId": wf.get("order_id") if wf else None,
                    "taskId": e.get("task_id", ""),
                    "exceptionType": e.get("exception_type", ""),
                    "recommendation": e.get("recommendation", ""),
                    "status": e.get("status", ""),
                    "resolvedBy": e.get("resolved_by") or None,
                    "resolvedAt": e.get("resolved_at") or None,
                    "plantId": e.get("plant_id", ""),
                    "createdAt": e.get("created_at", ""),
                }
            )
        return self._paginate(mapped, page, limit)

    def get_integration_health(
        self,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        inbound = self._filter_scope(self.store.get_table("inbound_messages"), plant_id, ctx)
        outbound = self._filter_scope(self.store.get_table("outbound_messages"), plant_id, ctx)
        failed_tools = [
            t
            for t in self._filter_scope(self.store.get_table("agent_tool_executions"), plant_id, ctx)
            if t.get("status") != "success"
        ]
        open_exceptions = [
            e
            for e in self._filter_scope(self.store.get_table("workflow_exceptions"), plant_id, ctx)
            if e.get("status") != "resolved"
        ]
        return {
            "connectors": [
                {
                    "id": "CONN-EMAIL",
                    "name": "Email Intake Gateway",
                    "protocol": "IMAP/SMTP",
                    "status": "HEALTHY",
                    "messagesCount": sum(1 for m in inbound if m.get("channel") == "email"),
                    "errorRatePct": 0.2,
                },
                {
                    "id": "CONN-PORTAL",
                    "name": "B2B Customer Portal Webhook",
                    "protocol": "HTTPS/REST",
                    "status": "HEALTHY",
                    "messagesCount": sum(1 for m in inbound if m.get("channel") == "portal"),
                    "errorRatePct": 0.0,
                },
                {
                    "id": "CONN-EDI",
                    "name": "ANSI X12 / EDIFACT Broker",
                    "protocol": "AS2/EDI",
                    "status": "HEALTHY",
                    "messagesCount": sum(1 for m in inbound if m.get("channel") == "EDI"),
                    "errorRatePct": 0.4,
                },
                {
                    "id": "CONN-ERP",
                    "name": "Enterprise ERP OData Sync",
                    "protocol": "RFC/REST",
                    "status": "HEALTHY",
                    "messagesCount": sum(1 for m in inbound if m.get("channel") == "ERP"),
                    "errorRatePct": 0.1,
                },
                {
                    "id": "CONN-OUT",
                    "name": "Outbound Dispatch Notifier",
                    "protocol": "SMTP/Webhook",
                    "status": "HEALTHY",
                    "messagesCount": len(outbound),
                    "errorRatePct": 0.0,
                },
            ],
            "dlqCount": len(failed_tools) + len(open_exceptions),
            "failedTools": list(reversed(failed_tools[-20:])),
        }

    def get_delegations(
        self,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> List[Dict[str, Any]]:
        rows = self._filter_scope(self.store.get_table("approval_delegations"), plant_id, ctx)
        out = []
        for d in rows:
            delegator = self.store.users_by_id.get(d.get("delegator_user_id", ""))
            delegate = self.store.users_by_id.get(d.get("delegate_user_id", ""))
            out.append(
                {
                    "delegationId": d["delegation_id"],
                    "delegatorUserId": d.get("delegator_user_id", ""),
                    "delegatorName": (delegator.get("name") if delegator else None) or d.get("delegator_user_id", ""),
                    "delegateUserId": d.get("delegate_user_id", ""),
                    "delegateName": (delegate.get("name") if delegate else None) or d.get("delegate_user_id", ""),
                    "scope": d.get("scope", ""),
                    "validFrom": d.get("valid_from", ""),
                    "validTo": d.get("valid_to", ""),
                    "reason": d.get("reason", ""),
                    "status": d.get("status", ""),
                    "plantId": d.get("plant_id", ""),
                }
            )
        return out

    def get_analytics_overview(
        self,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        orders = self._filter_scope(self.store.get_table("customer_orders"), plant_id, ctx)
        shortages = self._filter_scope(self.store.get_table("shortage_alerts"), plant_id, ctx)
        shipments = self._filter_scope(self.store.get_table("shipments"), plant_id, ctx)
        pods = self._filter_scope(self.store.get_table("proof_of_delivery"), plant_id, ctx)
        llm_calls = self._filter_scope(self.store.get_table("llm_calls"), plant_id, ctx)
        grounding = self._filter_scope(self.store.get_table("grounding_checks"), plant_id, ctx)
        suppliers = self.get_suppliers(ctx)

        orders_by_status: Dict[str, int] = {}
        for o in orders:
            k = (o.get("status") or "").lower()
            orders_by_status[k] = orders_by_status.get(k, 0) + 1

        open_shortages = sum(1 for s in shortages if s.get("status") == "open")
        total_cost_usd = sum(_num(c.get("cost_usd")) for c in llm_calls)
        avg_latency_ms = (
            round(sum(_num(c.get("latency_ms")) for c in llm_calls) / len(llm_calls))
            if llm_calls
            else 0
        )
        grounding_passed_pct = (
            round((sum(1 for g in grounding if _bool(g.get("passed"))) / len(grounding)) * 100.0, 1)
            if grounding
            else 100
        )
        total_tokens = sum(
            _num(c.get("input_tokens")) + _num(c.get("output_tokens")) for c in llm_calls
        )

        return {
            "plantId": plant_id or "ALL",
            "orders": {
                "total": len(orders),
                "byStatus": [{"status": st, "count": cnt} for st, cnt in orders_by_status.items()],
            },
            "inventory": {
                "totalShortageAlerts": len(shortages),
                "openShortages": open_shortages,
                "estimatedRiskInr": open_shortages * 1450000,
            },
            "suppliers": {
                "total": len(suppliers),
                "avgOtifPct": round(
                    sum(x["onTimePct"] for x in suppliers) / max(1, len(suppliers)), 1
                ),
                "avgFillRatePct": round(
                    sum(x["fillRate"] for x in suppliers) / max(1, len(suppliers)), 1
                ),
                "highRiskCount": sum(
                    1 for s in suppliers if str(s.get("risk_tier", "")).lower() == "high"
                ),
            },
            "logistics": {
                "totalShipments": len(shipments),
                "inTransit": sum(1 for s in shipments if s.get("status") == "in_transit"),
                "delivered": sum(1 for s in shipments if s.get("status") == "delivered"),
                "podsVerified": sum(1 for p in pods if p.get("discrepancy_status") == "none"),
                "podsDisputed": sum(1 for p in pods if p.get("discrepancy_status") != "none"),
            },
            "agents": {
                "totalLlmCalls": len(llm_calls),
                "totalTokens": int(total_tokens) if float(total_tokens).is_integer() else total_tokens,
                "totalCostInr": round(total_cost_usd * 84.0, 2),
                "avgLatencyMs": avg_latency_ms,
                "groundingPassedPct": grounding_passed_pct,
            },
        }

    # ------------------------------------------------------------------
    # Mutation Helpers & Business Workflows (Step 3)
    # ------------------------------------------------------------------
    @staticmethod
    def _actor(ctx: RequestContext) -> TransactionActor:
        return TransactionActor(
            tenant_id=ctx.tenant_id,
            plant_id=ctx.plant_id,
            user_id=ctx.user_id,
            role=ctx.role,
        )

    @staticmethod
    def _now_str() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    def _next_seq_number(self, table_name: str, pk_field: str, prefix: str) -> int:
        rows = self.store.get_table(table_name)
        max_num = len(rows)
        for r in rows:
            val = r.get(pk_field) or ""
            if val.startswith(prefix):
                try:
                    parsed = int(val[len(prefix) :])
                    if parsed > max_num:
                        max_num = parsed
                except ValueError:
                    pass
        return max_num + 1

    def _lookup_idempotent_replay(
        self,
        ctx: RequestContext,
        operation: str,
        target_id: str,
        idempotency_key: Optional[str],
        request_hash: str,
    ) -> Optional[Any]:
        if not idempotency_key:
            return None
        scoped_key = build_scoped_idempotency_key(
            ctx.tenant_id, ctx.user_id, operation, target_id, idempotency_key
        )
        cached = self.store.idempotency_store.get(scoped_key)
        if not cached:
            return None
        if cached.request_hash != request_hash:
            raise HttpError(
                422,
                "IDEMPOTENCY_PAYLOAD_MISMATCH",
                f'Idempotency-Key "{idempotency_key}" was already used with a different request payload.',
            )
        return cached.response_value

    @staticmethod
    def _parse_order_quantity(raw_qty: Any) -> int | float:
        if raw_qty is None:
            return 1000
        if isinstance(raw_qty, bool):
            raise HttpError(400, "INVALID_ORDER_QUANTITY", "quantity must be a positive number.")
        if isinstance(raw_qty, str):
            stripped = raw_qty.strip()
            if not stripped:
                return 1000
            try:
                parsed = float(stripped)
            except ValueError as exc:
                raise HttpError(400, "INVALID_ORDER_QUANTITY", "quantity must be a positive number.") from exc
            if parsed != parsed or abs(parsed) == float("inf") or parsed <= 0:
                raise HttpError(400, "INVALID_ORDER_QUANTITY", "quantity must be a positive number.")
            return int(parsed) if parsed.is_integer() else parsed
        if isinstance(raw_qty, (int, float)):
            num = float(raw_qty)
            if num != num or abs(num) == float("inf") or num <= 0:
                raise HttpError(400, "INVALID_ORDER_QUANTITY", "quantity must be a positive number.")
            return int(num) if isinstance(raw_qty, int) or num.is_integer() else num
        raise HttpError(400, "INVALID_ORDER_QUANTITY", "quantity must be a positive number.")

    def create_order(self, payload: Dict[str, Any], ctx: RequestContext) -> Dict[str, Any]:
        plant_id = payload.get("plantId") or ctx.plant_id or (ctx.allowed_plants[0] if ctx.allowed_plants else "P01")
        assert_plant_access(ctx, plant_id, f"Target plant {plant_id}")

        raw_customer_id = str(payload.get("customerId") or "").strip()
        raw_customer_name = str(payload.get("customerName") or "").strip()
        customer_id = raw_customer_id or "CUS-0001"
        if not raw_customer_id and raw_customer_name:
            matched_cust = next(
                (
                    c
                    for c in self.store.customers_by_id.values()
                    if raw_customer_name.lower() in (c.get("name") or "").lower()
                ),
                None,
            )
            if matched_cust:
                customer_id = matched_cust["customer_id"]
        customer = self.store.customers_by_id.get(customer_id)
        if customer:
            assert_tenant_access(ctx, customer.get("tenant_id"), f"Customer {customer_id}")

        product_id = payload.get("productId") or "PRD-001"
        quantity = self._parse_order_quantity(payload.get("quantity"))
        raw_unit_price = payload.get("unitPrice")
        unit_price = float(raw_unit_price) if raw_unit_price is not None and str(raw_unit_price).strip() else 14999
        raw_total = quantity * unit_price
        total_amount = int(raw_total) if float(raw_total).is_integer() else round(raw_total, 2)
        customer_po_no = str(payload.get("customerPoNo") or "").strip()
        requested_date = payload.get("requestedDate") or "2026-12-28"
        ship_to = payload.get("shipTo") or ""
        intake_channel = str(payload.get("intakeChannel") or "manual").lower()
        if intake_channel not in ("email", "manual", "excel"):
            intake_channel = "manual"
        order_type = str(payload.get("orderType") or ("confirmed" if customer_po_no and payload.get("confirmImmediate") else "enquiry")).lower()
        initial_status = (
            order_type
            if order_type in ("enquiry", "quotation_sent", "po_issued", "confirmed", "received")
            else "enquiry"
        )
        fulfilment_plan = payload.get("fulfilmentPlan")
        if fulfilment_plan not in ("FINISHED_GOODS", "PRODUCTION"):
            fulfilment_plan = None
        email_sender = str(payload.get("emailSender") or "").strip()
        email_subject = str(payload.get("emailSubject") or "").strip()
        idempotency_key = payload.get("idempotencyKey")

        operation = "POST:/orders"
        request_hash = json.dumps(
            {
                "customerId": customer_id,
                "customerPoNo": customer_po_no,
                "productId": product_id,
                "quantity": quantity,
                "requestedDate": requested_date,
                "plantId": plant_id,
                "shipTo": ship_to,
                "intakeChannel": intake_channel,
                "orderType": initial_status,
            },
            sort_keys=False,
        )
        replayed = self._lookup_idempotent_replay(ctx, operation, plant_id, idempotency_key, request_hash)
        if replayed is not None:
            return replayed

        now = self._now_str()
        doc_prefix = "DOC-EML" if intake_channel == "email" else ("DOC-XLS" if intake_channel == "excel" else "DOC-MAN")

        def _tx_fn(tx: StoreTransaction) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
            in_tx_replay = self._lookup_idempotent_replay(ctx, operation, plant_id, idempotency_key, request_hash)
            if in_tx_replay is not None:
                return None, in_tx_replay
            next_num = self._next_seq_number("customer_orders", "order_id", "SO-")
            order_id = f"SO-{next_num:06d}"
            new_row: CsvRow = {
                "order_id": order_id,
                "customer_id": customer_id,
                "customer_po_no": customer_po_no or f"ENQ-{next_num:04d}",
                "source_document_id": f"{doc_prefix}-{next_num}",
                "requested_date": requested_date,
                "promised_date": requested_date if initial_status in ("quotation_sent", "po_issued", "confirmed") else "",
                "feasibility_status": "feasible" if initial_status == "confirmed" else "pending",
                "total_amount": str(total_amount),
                "currency_code": "INR",
                "status": initial_status,
                "ship_to": ship_to or (customer.get("billing_address") if customer else None) or "Chennai, TN",
                "priority": "normal",
                "payment_terms": "Net 30",
                "tenant_id": ctx.tenant_id,
                "plant_id": plant_id,
                "created_at": now,
                "updated_at": now,
            }
            boms = self.store.boms_by_product_id.get(product_id, [])
            item_row: CsvRow = {
                "item_id": f"ITM-MAN-{next_num}",
                "order_id": order_id,
                "product_id": product_id,
                "quantity": str(quantity),
                "unit_price": str(unit_price),
                "uom": "PC",
                "line_status": "open",
                "bom_id": boms[0]["bom_id"] if boms else "BOM-0001",
                "tenant_id": ctx.tenant_id,
                "plant_id": plant_id,
                "created_at": now,
                "updated_at": now,
            }
            wf_id = f"WF-MAN-{next_num}"
            wf_ctx: Dict[str, Any] = {
                "plant_id": plant_id,
                "customer_id": customer_id,
                "total_units": quantity,
                "intake_channel": intake_channel,
            }
            if fulfilment_plan:
                wf_ctx["fulfilment_plan"] = fulfilment_plan
            if raw_customer_name and not raw_customer_id:
                wf_ctx["custom_customer_name"] = raw_customer_name
            if email_sender:
                wf_ctx["email_sender"] = email_sender
            if email_subject:
                wf_ctx["email_subject"] = email_subject
            wf_row: CsvRow = {
                "workflow_id": wf_id,
                "order_id": order_id,
                "status": "in_progress",
                "shared_context": json.dumps(wf_ctx),
                "started_at": now,
                "tenant_id": ctx.tenant_id,
                "plant_id": plant_id,
                "created_at": now,
                "updated_at": now,
            }

            tx.upsert("customer_orders", new_row, None)
            tx.set_version(f"order:{order_id}", 1)
            tx.upsert("customer_order_items", item_row, None)
            tx.upsert("workflows", wf_row, None)

            summary = self._format_order_summary(new_row, [item_row])
            if idempotency_key:
                tx.save_idempotency(
                    raw_key=idempotency_key,
                    operation=operation,
                    target_id=plant_id,
                    request_hash=request_hash,
                    status_code=201,
                    response=summary,
                )

            def _after() -> None:
                live_order = self.store.get_live_row("customer_orders", order_id) or new_row
                live_item = self.store.get_live_row("customer_order_items", item_row["item_id"]) or item_row
                live_wf = self.store.get_live_row("workflows", wf_id) or wf_row
                self.store.orders_by_id[order_id] = live_order
                self.store.order_items_by_order_id[order_id] = [live_item]
                self.store.workflows_by_id[wf_id] = live_wf
                self.store.workflows_by_order_id[order_id] = [live_wf]

            tx.on_after_commit(_after)
            return order_id, None

        created_order_id, tx_replayed = self.store.run_transaction(self._actor(ctx), "CREATE_ORDER", _tx_fn)
        if tx_replayed is not None:
            return tx_replayed
        live_created = self.store.orders_by_id.get(created_order_id or "")
        if not live_created:
            raise HttpError(
                500,
                "ORDER_COMMIT_FAILED",
                f"Order {created_order_id} was not materialized after commit.",
            )
        return self._format_order_summary(live_created)

    def get_order_catalog(
        self,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        products = [
            {
                "productId": p.get("product_id", ""),
                "sku": p.get("sku", ""),
                "name": p.get("name", ""),
            }
            for p in self.store.get_table("products")
        ]
        customers = [
            {
                "customerId": c.get("customer_id", ""),
                "name": c.get("name", ""),
                "email": c.get("email", ""),
                "billingAddress": c.get("billing_address", ""),
            }
            for c in self.store.get_table("customers")
        ]
        inbound_rows = [
            m
            for m in self._filter_scope(self.store.get_table("inbound_messages"), plant_id, ctx)
            if (m.get("channel") or "").lower() == "email"
        ]
        inbound_emails: List[Dict[str, Any]] = []
        for m in sorted(inbound_rows, key=lambda r: r.get("received_at", ""), reverse=True)[:30]:
            wf_id = m.get("workflow_id", "")
            wf = self.store.workflows_by_id.get(wf_id) if wf_id else None
            wf_ctx = _safe_json_parse(wf.get("shared_context")) if wf else {}
            if not isinstance(wf_ctx, dict):
                wf_ctx = {}
            linked_order_id = (wf.get("order_id") if wf else None) or ""
            linked_order = self.store.orders_by_id.get(linked_order_id) if linked_order_id else None
            linked_items = self.store.order_items_by_order_id.get(linked_order_id, []) if linked_order_id else []

            cust_id = (
                (linked_order.get("customer_id") if linked_order else None)
                or wf_ctx.get("customer_id")
                or "CUS-0001"
            )
            cust = self.store.customers_by_id.get(cust_id)
            cust_name = (cust.get("name") if cust else None) or cust_id

            first_item = linked_items[0] if linked_items else None
            prod_id = (first_item.get("product_id") if first_item else None) or "PRD-001"
            prod = self.store.products_by_id.get(prod_id)
            if not first_item and isinstance(wf_ctx.get("skus"), list) and wf_ctx["skus"]:
                sku_candidate = str(wf_ctx["skus"][0])
                matched_prod = next(
                    (p for p in self.store.products_by_id.values() if p.get("sku") == sku_candidate),
                    None,
                )
                if matched_prod:
                    prod = matched_prod
                    prod_id = matched_prod["product_id"]
            sku = (prod.get("sku") if prod else None) or prod_id
            prod_name = (prod.get("name") if prod else None) or prod_id

            total_qty = sum(_num_out(it.get("quantity")) for it in linked_items) if linked_items else _num_out(wf_ctx.get("total_units"), 1000)
            req_date = (
                (linked_order.get("requested_date") if linked_order else None)
                or str(wf_ctx.get("requested_date") or "2026-12-28")
            )
            po_no = (linked_order.get("customer_po_no") if linked_order else None) or ""
            sender = m.get("sender", "")
            derived_flow = self._derive_order_flow(linked_order) if linked_order else None
            mail_kind = (
                "Enquiry"
                if (derived_flow and derived_flow["orderCategory"] == "not_confirmed" and not po_no)
                else ("PO Order" if po_no else "Enquiry")
            )
            subject = (
                m.get("subject")
                or (
                    f"{mail_kind}: {sku} x {int(total_qty) if float(total_qty).is_integer() else total_qty}"
                    + (f" ({po_no})" if po_no else f" — {cust_name}")
                )
            )
            body_text = (
                f"From: {cust_name} <{sender}>\n"
                f"Subject: {subject}\n\n"
                f"Dear Team,\n"
                f"Please process our {mail_kind.lower()} for {int(total_qty) if float(total_qty).is_integer() else total_qty} units of "
                f"{prod_name} ({sku}) with requested delivery by {req_date}."
                + (f"\nReference PO: {po_no}" if po_no else "\nKindly share quotation with completion date and pricing.")
            )
            inbound_emails.append(
                {
                    "messageId": m.get("message_id", ""),
                    "sender": sender,
                    "subject": subject,
                    "channel": m.get("channel", "email"),
                    "receivedAt": m.get("received_at", ""),
                    "workflowId": wf_id,
                    "customerId": cust_id,
                    "customerName": cust_name,
                    "productId": prod_id,
                    "productName": prod_name,
                    "sku": sku,
                    "quantity": int(total_qty) if float(total_qty).is_integer() else total_qty,
                    "requestedDate": req_date,
                    "customerPoNo": po_no,
                    "orderId": linked_order_id,
                    "orderStatus": (linked_order.get("status") if linked_order else None) or "unrecorded",
                    "flowStage": derived_flow["flowStage"] if derived_flow else "ENQUIRY",
                    "mailKind": mail_kind,
                    "preview": f"{cust_name} · {int(total_qty) if float(total_qty).is_integer() else total_qty} units · {sku}",
                    "body": body_text,
                }
            )
        return {
            "products": products,
            "customers": customers,
            "inboundEmails": inbound_emails,
        }

    def advance_order_flow(
        self,
        order_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
    ) -> Dict[str, Any]:
        order = self.store.orders_by_id.get(order_id)
        if not order:
            raise HttpError(404, "ORDER_NOT_FOUND", f"Order {order_id} not found.")
        assert_entity_scope(ctx, order, f"Order {order_id}")
        action = str(payload.get("action") or "").upper()
        if not action:
            raise HttpError(400, "INVALID_FLOW_ACTION", "action is required.")

        now = self._now_str()
        workflows = self.store.workflows_by_order_id.get(order_id, [])
        primary_wf = workflows[0] if workflows else None
        existing_ctx = _safe_json_parse(primary_wf.get("shared_context")) if primary_wf else {}
        if not isinstance(existing_ctx, dict):
            existing_ctx = {}

        next_status = order.get("status", "")
        next_po = order.get("customer_po_no", "")
        next_promised = order.get("promised_date", "")
        next_feasibility = order.get("feasibility_status", "pending")
        next_ctx = {**existing_ctx}

        if action == "SEND_QUOTATION":
            next_status = "quotation_sent"
            if payload.get("estimatedCompletionDate"):
                next_promised = str(payload["estimatedCompletionDate"])
                next_ctx["estimated_completion_date"] = next_promised
            elif not next_promised:
                next_promised = order.get("requested_date") or "2026-12-28"
                next_ctx["estimated_completion_date"] = next_promised
            if payload.get("quotedCost") is not None:
                next_ctx["quoted_cost"] = payload["quotedCost"]
            if payload.get("fulfilmentPlan") in ("FINISHED_GOODS", "PRODUCTION"):
                next_ctx["fulfilment_plan"] = payload["fulfilmentPlan"]
        elif action == "RECORD_PO":
            next_status = "po_issued"
            if payload.get("customerPoNo"):
                next_po = str(payload["customerPoNo"]).strip()
        elif action == "CONFIRM_ORDER":
            next_status = "confirmed"
            next_feasibility = "feasible"
            if payload.get("customerPoNo"):
                next_po = str(payload["customerPoNo"]).strip()
            if payload.get("fulfilmentPlan") in ("FINISHED_GOODS", "PRODUCTION"):
                next_ctx["fulfilment_plan"] = payload["fulfilmentPlan"]
                next_ctx["active_stage_override"] = (
                    "IN_WAREHOUSE"
                    if payload["fulfilmentPlan"] == "FINISHED_GOODS"
                    else "GETTING_RAW_MATERIAL"
                )
        elif action == "SET_PLAN":
            plan = payload.get("fulfilmentPlan")
            if plan not in ("FINISHED_GOODS", "PRODUCTION"):
                raise HttpError(400, "INVALID_PLAN", "fulfilmentPlan must be FINISHED_GOODS or PRODUCTION.")
            next_ctx["fulfilment_plan"] = plan
            next_ctx.pop("active_stage_override", None)
        elif action == "UPDATE_STAGE":
            stage = str(payload.get("stage") or "").upper()
            if stage == "IN_WAREHOUSE":
                next_status = "confirmed"
                next_ctx["fulfilment_plan"] = "FINISHED_GOODS"
                next_ctx["active_stage_override"] = "IN_WAREHOUSE"
            elif stage == "IN_TRANSIT":
                next_status = "shipped"
                next_ctx["fulfilment_plan"] = "FINISHED_GOODS"
                next_ctx["active_stage_override"] = "IN_TRANSIT"
            elif stage == "GETTING_RAW_MATERIAL":
                next_status = "confirmed"
                next_ctx["fulfilment_plan"] = "PRODUCTION"
                next_ctx["active_stage_override"] = "GETTING_RAW_MATERIAL"
            elif stage == "IN_PRODUCTION":
                next_status = "in_production"
                next_ctx["fulfilment_plan"] = "PRODUCTION"
                next_ctx["active_stage_override"] = "IN_PRODUCTION"
            elif stage == "IN_TRANSPORTATION":
                next_status = "shipped"
                next_ctx["fulfilment_plan"] = "PRODUCTION"
                next_ctx["active_stage_override"] = "IN_TRANSPORTATION"
            elif stage == "DELIVERED_TO_CUSTOMER":
                next_status = "delivered"
                next_ctx["active_stage_override"] = "DELIVERED_TO_CUSTOMER"
            else:
                raise HttpError(400, "INVALID_STAGE", f"Unsupported stage: {stage}")
        else:
            raise HttpError(400, "INVALID_FLOW_ACTION", f"Unsupported action: {action}")

        def _tx_fn(tx: StoreTransaction) -> None:
            next_order: CsvRow = {
                **order,
                "status": next_status,
                "customer_po_no": next_po,
                "promised_date": next_promised,
                "feasibility_status": next_feasibility,
                "updated_at": now,
            }
            tx.upsert("customer_orders", next_order, order)
            tx.bump_version(f"order:{order_id}")

            if primary_wf:
                next_wf: CsvRow = {
                    **primary_wf,
                    "shared_context": json.dumps(next_ctx),
                    "updated_at": now,
                }
                tx.upsert("workflows", next_wf, primary_wf)
                tx.on_after_commit(
                    lambda: (
                        self.store.workflows_by_id.__setitem__(
                            primary_wf["workflow_id"],
                            self.store.get_live_row("workflows", primary_wf["workflow_id"]) or next_wf,
                        ),
                        self.store.workflows_by_order_id.__setitem__(
                            order_id,
                            [self.store.get_live_row("workflows", primary_wf["workflow_id"]) or next_wf],
                        ),
                    )
                )
            else:
                wf_id = f"WF-FLOW-{order_id}"
                new_wf: CsvRow = {
                    "workflow_id": wf_id,
                    "order_id": order_id,
                    "status": "in_progress",
                    "shared_context": json.dumps(next_ctx),
                    "started_at": now,
                    "tenant_id": order.get("tenant_id") or ctx.tenant_id,
                    "plant_id": order.get("plant_id") or "",
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("workflows", new_wf, None)
                tx.on_after_commit(
                    lambda: (
                        self.store.workflows_by_id.__setitem__(wf_id, new_wf),
                        self.store.workflows_by_order_id.__setitem__(order_id, [new_wf]),
                    )
                )

            tx.on_after_commit(
                lambda: self.store.orders_by_id.__setitem__(
                    order_id,
                    self.store.get_live_row("customer_orders", order_id) or next_order,
                )
            )

        self.store.run_transaction(self._actor(ctx), "ADVANCE_ORDER_FLOW", _tx_fn)
        return self.get_order_detail(order_id, None, ctx)

    def validate_order(self, order_id: str, ctx: RequestContext) -> Dict[str, Any]:
        order = self.store.orders_by_id.get(order_id)
        if not order:
            raise HttpError(404, "ORDER_NOT_FOUND", f"Order {order_id} not found.")
        assert_entity_scope(ctx, order, f"Order {order_id}")
        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> None:
            fin = self.store.finance_checks_by_order_id.get(order_id)
            if not fin:
                new_fin: CsvRow = {
                    "check_id": f"FIN-LIVE-{order_id}",
                    "order_id": order_id,
                    "credit_ok": "True",
                    "margin_ok": "True",
                    "advance_required": "False",
                    "margin_pct": "21.5",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": order.get("plant_id", ""),
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("finance_checks", new_fin, None)
                tx.on_after_commit(
                    lambda: self.store.finance_checks_by_order_id.__setitem__(
                        order_id,
                        self.store.get_live_row("finance_checks", new_fin["check_id"]) or new_fin,
                    )
                )

            next_order: CsvRow = {
                **order,
                "feasibility_status": "feasible",
                "status": "confirmed" if order.get("status") in ("received", "draft", "enquiry", "quotation_sent", "po_issued") else order.get("status", ""),
                "updated_at": now,
            }
            tx.upsert("customer_orders", next_order, order)
            tx.bump_version(f"order:{order_id}")

        self.store.run_transaction(self._actor(ctx), "VALIDATE_ORDER", _tx_fn)
        return self.get_order_detail(order_id, None, ctx)

    def create_transfer_proposal(self, body: Dict[str, Any], ctx: RequestContext) -> Dict[str, Any]:
        material_id = body.get("materialId")
        from_plant = body.get("fromPlant")
        to_plant = body.get("toPlant")
        quantity = body.get("quantity")
        if not material_id or not from_plant or not to_plant or not quantity:
            raise HttpError(
                400,
                "INVALID_TRANSFER",
                "materialId, fromPlant, toPlant and quantity are required.",
            )
        assert_plant_access(ctx, from_plant, f"Source plant {from_plant}")
        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
            tr_id = f"TRP-{self._next_seq_number('transfer_proposals', 'transfer_id', 'TRP-'):06d}"
            row: CsvRow = {
                "transfer_id": tr_id,
                "material_id": str(material_id),
                "from_plant": str(from_plant),
                "to_plant": str(to_plant),
                "quantity": str(quantity),
                "status": "proposed",
                "run_id": "UI-PROPOSAL",
                "tenant_id": ctx.tenant_id,
                "plant_id": str(from_plant),
                "created_at": now,
                "updated_at": now,
            }
            tx.upsert("transfer_proposals", row, None)
            tx.set_version(f"transfer:{tr_id}", 1)
            tx.on_after_commit(
                lambda: self.store.transfers_by_id.__setitem__(
                    tr_id,
                    self.store.get_live_row("transfer_proposals", tr_id) or row,
                )
            )
            mat = self.store.materials_by_id.get(str(material_id))
            return {
                **row,
                "materialName": (mat.get("name") if mat else None) or str(material_id),
                "quantity": quantity,
                "version": 1,
            }

        return self.store.run_transaction(self._actor(ctx), "CREATE_TRANSFER_PROPOSAL", _tx_fn)

    def request_transfer_execution(self, transfer_id: str, ctx: RequestContext) -> Dict[str, Any]:
        tr = self.store.transfers_by_id.get(transfer_id)
        if not tr:
            raise HttpError(404, "TRANSFER_NOT_FOUND", f"Transfer {transfer_id} not found.")
        assert_entity_scope(
            ctx,
            {"tenant_id": tr.get("tenant_id"), "plant_id": tr.get("from_plant") or tr.get("plant_id")},
            f"Transfer {transfer_id}",
        )
        if tr.get("status") == "execution_requested":
            return {**tr, "version": self.store.get_version(f"transfer:{transfer_id}")}

        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
            next_row: CsvRow = {**tr, "status": "execution_requested", "updated_at": now}
            tx.upsert("transfer_proposals", next_row, tr)
            version = tx.bump_version(f"transfer:{transfer_id}")
            return {**next_row, "version": version}

        return self.store.run_transaction(self._actor(ctx), "REQUEST_TRANSFER_EXECUTION", _tx_fn)

    def perform_inventory_workflow_action(
        self,
        payload: Dict[str, Any],
        ctx: RequestContext,
    ) -> Dict[str, Any]:
        action = str(payload.get("action") or "").upper()
        plant_id = payload.get("plantId") or ctx.plant_id or (ctx.allowed_plants[0] if ctx.allowed_plants else "P01")
        assert_plant_access(ctx, plant_id, f"Plant {plant_id}")
        now = self._now_str()
        fg_loc = "LOC-W04-FG-A" if plant_id == "P02" else "LOC-W02-FG-A"

        if action == "RECEIVE_FG":
            product_id = str(payload.get("productId") or "").strip()
            qty = _num(payload.get("quantity"))
            reference = str(payload.get("reference") or "FG-PUTAWAY").strip()
            if not product_id or product_id not in self.store.products_by_id or qty <= 0:
                raise HttpError(400, "INVALID_FG_RECEIPT", "Valid productId and positive quantity are required.")

            def _tx_fg(tx: StoreTransaction) -> str:
                mov_id = f"MOV-{self._next_seq_number('inventory_movements', 'movement_id', 'MOV-'):07d}"
                mov_row: CsvRow = {
                    "movement_id": mov_id,
                    "material_id": product_id,
                    "location_id": fg_loc,
                    "lot_id": "",
                    "movement_type": "fg_receipt",
                    "quantity": str(round(qty)),
                    "reference": reference,
                    "tenant_id": ctx.tenant_id,
                    "plant_id": plant_id,
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("inventory_movements", mov_row, None)
                return mov_id

            mov_id = self.store.run_transaction(self._actor(ctx), "RECEIVE_FG_STOCK", _tx_fg)
            return {
                "action": action,
                "movementId": mov_id,
                "message": f"Put away {round(qty):,} units of {product_id} into {fg_loc}",
                "overview": self.get_inventory_overview(plant_id, True, ctx),
            }

        if action == "CYCLE_COUNT":
            item_type = str(payload.get("itemType") or "raw_material")
            item_id = str(payload.get("itemId") or "").strip()
            raw_counted = payload.get("countedQty")
            if raw_counted is None or str(raw_counted).strip() == "" or float(raw_counted) < 0:
                raise HttpError(400, "INVALID_CYCLE_COUNT", "countedQty must be zero or positive.")
            counted_qty = float(raw_counted)

            if item_type == "finished_good":
                if item_id not in self.store.products_by_id:
                    raise HttpError(404, "PRODUCT_NOT_FOUND", f"Product {item_id} not found.")
                ov = self.get_inventory_overview(plant_id, True, ctx)
                fg_item = next((g for g in ov["finishedGoods"] if g["productId"] == item_id), None)
                system_qty = float(fg_item["readyUnits"] if fg_item else 0)
                variance = round(counted_qty - system_qty, 3)

                def _tx_cc_fg(tx: StoreTransaction) -> str:
                    mov_id = f"MOV-{self._next_seq_number('inventory_movements', 'movement_id', 'MOV-'):07d}"
                    cnt_id = f"CNT-{self._next_seq_number('cycle_counts', 'count_id', 'CNT-'):05d}"
                    tx.upsert(
                        "inventory_movements",
                        {
                            "movement_id": mov_id,
                            "material_id": item_id,
                            "location_id": fg_loc,
                            "lot_id": "",
                            "movement_type": "fg_adjustment",
                            "quantity": str(round(variance)),
                            "reference": cnt_id,
                            "tenant_id": ctx.tenant_id,
                            "plant_id": plant_id,
                            "created_at": now,
                            "updated_at": now,
                        },
                        None,
                    )
                    tx.upsert(
                        "cycle_counts",
                        {
                            "count_id": cnt_id,
                            "material_id": item_id,
                            "location_id": fg_loc,
                            "lot_id": "",
                            "system_qty": str(system_qty),
                            "counted_qty": str(counted_qty),
                            "variance_qty": str(variance),
                            "adjustment_movement_id": mov_id,
                            "counted_by": ctx.user_id,
                            "count_date": now,
                            "tenant_id": ctx.tenant_id,
                            "plant_id": plant_id,
                            "created_at": now,
                            "updated_at": now,
                        },
                        None,
                    )
                    return cnt_id

                cnt_id = self.store.run_transaction(self._actor(ctx), "CYCLE_COUNT_FG", _tx_cc_fg)
                return {
                    "action": action,
                    "countId": cnt_id,
                    "message": f"Cycle count {cnt_id} saved for {item_id} (variance {variance:+.0f})",
                    "overview": self.get_inventory_overview(plant_id, True, ctx),
                }

            mat_stocks = [
                s
                for s in self._filter_scope(self.store.get_table("inventory_stock"), plant_id, ctx)
                if s.get("material_id") == item_id
            ]
            if not mat_stocks:
                raise HttpError(404, "MATERIAL_STOCK_NOT_FOUND", f"Stock for {item_id} in {plant_id} not found.")
            system_qty = sum(_num(s.get("on_hand")) for s in mat_stocks)
            variance = round(counted_qty - system_qty, 3)
            primary = mat_stocks[0]
            new_primary_on_hand = max(0.0, _num(primary.get("on_hand")) + variance)

            def _tx_cc_rm(tx: StoreTransaction) -> str:
                mov_id = f"MOV-{self._next_seq_number('inventory_movements', 'movement_id', 'MOV-'):07d}"
                cnt_id = f"CNT-{self._next_seq_number('cycle_counts', 'count_id', 'CNT-'):05d}"
                tx.upsert(
                    "inventory_stock",
                    {
                        **primary,
                        "on_hand": str(round(new_primary_on_hand, 3)),
                        "updated_at": now,
                    },
                    primary,
                )
                tx.upsert(
                    "inventory_movements",
                    {
                        "movement_id": mov_id,
                        "material_id": item_id,
                        "location_id": primary.get("location_id", ""),
                        "lot_id": primary.get("lot_id", ""),
                        "movement_type": "adjustment",
                        "quantity": str(variance),
                        "reference": cnt_id,
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": now,
                        "updated_at": now,
                    },
                    None,
                )
                tx.upsert(
                    "cycle_counts",
                    {
                        "count_id": cnt_id,
                        "material_id": item_id,
                        "location_id": primary.get("location_id", ""),
                        "lot_id": "",
                        "system_qty": str(round(system_qty, 3)),
                        "counted_qty": str(round(counted_qty, 3)),
                        "variance_qty": str(variance),
                        "adjustment_movement_id": mov_id,
                        "counted_by": ctx.user_id,
                        "count_date": now,
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": now,
                        "updated_at": now,
                    },
                    None,
                )
                return cnt_id

            cnt_id = self.store.run_transaction(self._actor(ctx), "CYCLE_COUNT_RM", _tx_cc_rm)
            return {
                "action": action,
                "countId": cnt_id,
                "message": f"Cycle count {cnt_id} updated {item_id} stock (variance {variance:+.1f})",
                "overview": self.get_inventory_overview(plant_id, True, ctx),
            }

        if action == "RELEASE_QC_HOLD":
            material_id = str(payload.get("materialId") or "").strip()
            held_rows = [
                s
                for s in self._filter_scope(self.store.get_table("inventory_stock"), plant_id, ctx)
                if s.get("material_id") == material_id
                and (_num(s.get("qc_hold")) > 0 or _num(s.get("blocked")) > 0)
            ]
            if not held_rows:
                raise HttpError(400, "NO_QC_HOLD", f"No held or blocked stock found for {material_id}.")

            released_units = sum(_num(s.get("qc_hold")) + _num(s.get("blocked")) for s in held_rows)

            def _tx_release(tx: StoreTransaction) -> None:
                for row in held_rows:
                    tx.upsert(
                        "inventory_stock",
                        {
                            **row,
                            "qc_hold": "0",
                            "blocked": "0",
                            "updated_at": now,
                        },
                        row,
                    )
                mov_id = f"MOV-{self._next_seq_number('inventory_movements', 'movement_id', 'MOV-'):07d}"
                tx.upsert(
                    "inventory_movements",
                    {
                        "movement_id": mov_id,
                        "material_id": material_id,
                        "location_id": held_rows[0].get("location_id", ""),
                        "lot_id": held_rows[0].get("lot_id", ""),
                        "movement_type": "adjustment",
                        "quantity": "0",
                        "reference": "QC-HOLD-RELEASE",
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": now,
                        "updated_at": now,
                    },
                    None,
                )

            self.store.run_transaction(self._actor(ctx), "RELEASE_QC_HOLD", _tx_release)
            return {
                "action": action,
                "message": f"Released {round(released_units):,} held/blocked units of {material_id}",
                "overview": self.get_inventory_overview(plant_id, True, ctx),
            }

        if action == "TRIGGER_REPLENISHMENT":
            material_id = str(payload.get("materialId") or "").strip()
            qty = _num(payload.get("quantity"), 1000.0)
            alert_id = str(payload.get("alertId") or "").strip()
            if not material_id or qty <= 0:
                raise HttpError(400, "INVALID_REPLENISHMENT", "materialId and positive quantity are required.")

            deadline = str(payload.get("deadline") or "2026-12-28")
            mat_name = ((self.store.materials_by_id.get(material_id) or {}).get("name")) or material_id

            def _tx_repl(tx: StoreTransaction) -> str:
                prp_id = f"PRP-{self._next_seq_number('replenishment_proposals', 'proposal_id', 'PRP-'):06d}"
                tx.upsert(
                    "replenishment_proposals",
                    {
                        "proposal_id": prp_id,
                        "material_id": material_id,
                        "qty_needed": str(int(round(qty))),
                        "rationale": f"Inventory replenishment triggered for {mat_name} before {deadline}",
                        "status": "approved",
                        "run_id": "UI-INVENTORY",
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": now,
                        "updated_at": now,
                    },
                    None,
                )
                if alert_id:
                    alert = next(
                        (a for a in self.store.get_table("shortage_alerts") if a.get("alert_id") == alert_id),
                        None,
                    )
                    if alert:
                        tx.upsert(
                            "shortage_alerts",
                            {**alert, "status": "sourcing_initiated", "updated_at": now},
                            alert,
                        )
                return prp_id

            prp_id = self.store.run_transaction(self._actor(ctx), "TRIGGER_REPLENISHMENT", _tx_repl)
            return {
                "action": action,
                "proposalId": prp_id,
                "message": f"Created replenishment {prp_id} for {int(round(qty)):,} {material_id}",
                "overview": self.get_inventory_overview(plant_id, True, ctx),
            }

        if action == "ADD_INVENTORY_ITEM":
            item_type = str(payload.get("itemType") or "raw_material")
            qty = _num(payload.get("quantity"), 0.0)
            if qty < 0:
                raise HttpError(400, "INVALID_QUANTITY", "quantity must be zero or positive.")

            if item_type == "finished_good":
                sku = str(payload.get("sku") or "").strip()
                name = str(payload.get("name") or "").strip()
                unit_price = max(1, int(round(_num(payload.get("unitPrice"), 14999.0))))
                reference = str(payload.get("reference") or "OPENING-FG").strip()
                if not sku or not name:
                    raise HttpError(400, "INVALID_FINISHED_GOOD", "SKU and product name are required.")

                def _tx_add_fg(tx: StoreTransaction) -> Tuple[str, str]:
                    next_prd_num = self._next_seq_number("products", "product_id", "PRD-")
                    prod_id = f"PRD-{next_prd_num:03d}"
                    pl_id = f"PL-{self._next_seq_number('price_lists', 'price_list_id', 'PL-'):04d}"
                    bom_id = f"BOM-{self._next_seq_number('bill_of_materials', 'bom_id', 'BOM-'):04d}"

                    prod_row: CsvRow = {
                        "product_id": prod_id,
                        "sku": sku,
                        "name": name,
                        "description": name,
                        "hsn_code": "85171300",
                        "tenant_id": ctx.tenant_id,
                        "plant_id": "",
                        "created_at": now,
                        "updated_at": now,
                    }
                    pl_row: CsvRow = {
                        "price_list_id": pl_id,
                        "product_id": prod_id,
                        "price_tier": "A",
                        "unit_price": str(unit_price),
                        "currency_code": "INR",
                        "valid_from": now[:10],
                        "valid_to": "2028-12-31",
                        "tenant_id": ctx.tenant_id,
                        "plant_id": "",
                        "created_at": now,
                        "updated_at": now,
                    }
                    bom_row: CsvRow = {
                        "bom_id": bom_id,
                        "product_id": prod_id,
                        "version": "v1.0",
                        "is_active": "True",
                        "valid_from": now[:10],
                        "valid_to": "",
                        "tenant_id": ctx.tenant_id,
                        "plant_id": "",
                        "created_at": now,
                        "updated_at": now,
                    }
                    tx.upsert("products", prod_row, None)
                    tx.upsert("price_lists", pl_row, None)
                    tx.upsert("bill_of_materials", bom_row, None)

                    if qty > 0:
                        mov_id = f"MOV-{self._next_seq_number('inventory_movements', 'movement_id', 'MOV-'):07d}"
                        tx.upsert(
                            "inventory_movements",
                            {
                                "movement_id": mov_id,
                                "material_id": prod_id,
                                "location_id": fg_loc,
                                "lot_id": "",
                                "movement_type": "fg_receipt",
                                "quantity": str(int(round(qty))),
                                "reference": reference,
                                "tenant_id": ctx.tenant_id,
                                "plant_id": plant_id,
                                "created_at": now,
                                "updated_at": now,
                            },
                            None,
                        )

                    def _after_fg() -> None:
                        live_prod = self.store.get_live_row("products", prod_id) or prod_row
                        live_bom = self.store.get_live_row("bill_of_materials", bom_id) or bom_row
                        self.store.products_by_id[prod_id] = live_prod
                        self.store.boms_by_id[bom_id] = live_bom
                        self.store.boms_by_product_id.setdefault(prod_id, []).append(live_bom)

                    tx.on_after_commit(_after_fg)
                    return prod_id, bom_id

                prod_id, _ = self.store.run_transaction(self._actor(ctx), "ADD_FINISHED_GOOD", _tx_add_fg)
                return {
                    "action": action,
                    "productId": prod_id,
                    "message": f"Added finished good {sku} ({prod_id}) with {int(round(qty)):,} ready units to DB",
                    "overview": self.get_inventory_overview(plant_id, True, ctx),
                }

            # Raw Material (new material + stock + policy + movement OR add stock to existing material)
            existing_mat_id = str(payload.get("materialId") or "").strip()
            location_id = str(payload.get("locationId") or ("LOC-W03-ESD" if plant_id == "P02" else "LOC-W01-ESD")).strip()
            qc_hold_qty = max(0.0, _num(payload.get("qcHoldQty"), 0.0))

            if existing_mat_id and existing_mat_id in self.store.materials_by_id:
                existing_stock = next(
                    (
                        s
                        for s in self._filter_scope(self.store.get_table("inventory_stock"), plant_id, ctx)
                        if s.get("material_id") == existing_mat_id and s.get("location_id") == location_id
                    ),
                    None,
                )

                def _tx_add_existing_rm(tx: StoreTransaction) -> str:
                    if existing_stock:
                        next_on_hand = _num(existing_stock.get("on_hand")) + qty
                        next_qc = _num(existing_stock.get("qc_hold")) + qc_hold_qty
                        tx.upsert(
                            "inventory_stock",
                            {
                                **existing_stock,
                                "on_hand": str(round(next_on_hand, 3)),
                                "qc_hold": str(round(next_qc, 3)),
                                "updated_at": now,
                            },
                            existing_stock,
                        )
                        stk_id = existing_stock["stock_id"]
                    else:
                        stk_id = f"STK-{self._next_seq_number('inventory_stock', 'stock_id', 'STK-'):06d}"
                        tx.upsert(
                            "inventory_stock",
                            {
                                "stock_id": stk_id,
                                "location_id": location_id,
                                "material_id": existing_mat_id,
                                "lot_id": "",
                                "on_hand": str(round(qty, 3)),
                                "allocated": "0",
                                "reserved": "0",
                                "damaged_rejected": "0",
                                "blocked": "0",
                                "qc_hold": str(round(qc_hold_qty, 3)),
                                "in_transit": "0",
                                "tenant_id": ctx.tenant_id,
                                "plant_id": plant_id,
                                "created_at": now,
                                "updated_at": now,
                            },
                            None,
                        )
                    mov_id = f"MOV-{self._next_seq_number('inventory_movements', 'movement_id', 'MOV-'):07d}"
                    tx.upsert(
                        "inventory_movements",
                        {
                            "movement_id": mov_id,
                            "material_id": existing_mat_id,
                            "location_id": location_id,
                            "lot_id": "",
                            "movement_type": "receipt",
                            "quantity": str(round(qty, 3)),
                            "reference": str(payload.get("reference") or "MANUAL-STOCK-IN").strip(),
                            "tenant_id": ctx.tenant_id,
                            "plant_id": plant_id,
                            "created_at": now,
                            "updated_at": now,
                        },
                        None,
                    )
                    return stk_id

                self.store.run_transaction(self._actor(ctx), "ADD_RM_STOCK", _tx_add_existing_rm)
                return {
                    "action": action,
                    "materialId": existing_mat_id,
                    "message": f"Added {qty:,.0f} units of {existing_mat_id} at {location_id} to DB",
                    "overview": self.get_inventory_overview(plant_id, True, ctx),
                }

            code = str(payload.get("code") or "").strip()
            name = str(payload.get("name") or "").strip()
            mat_class = str(payload.get("materialClass") or "electronics").strip()
            unit = str(payload.get("unit") or "PC").strip()
            std_cost = max(1, int(round(_num(payload.get("standardCost"), 500.0))))
            safety_stock = max(0, int(round(_num(payload.get("safetyStock"), 100.0))))
            reorder_point = max(0, int(round(_num(payload.get("reorderPoint"), 250.0))))
            if not code or not name:
                raise HttpError(400, "INVALID_MATERIAL", "Material code and name are required.")

            def _tx_add_new_rm(tx: StoreTransaction) -> str:
                mat_id = f"MAT-{self._next_seq_number('materials', 'material_id', 'MAT-'):04d}"
                pol_id = f"MPOL-{self._next_seq_number('material_policies', 'policy_id', 'MPOL-'):04d}"
                stk_id = f"STK-{self._next_seq_number('inventory_stock', 'stock_id', 'STK-'):06d}"
                mov_id = f"MOV-{self._next_seq_number('inventory_movements', 'movement_id', 'MOV-'):07d}"

                mat_row: CsvRow = {
                    "material_id": mat_id,
                    "code": code,
                    "name": name,
                    "unit_of_measure": unit,
                    "material_class": mat_class,
                    "tracking_level": "none",
                    "shelf_life_days": "",
                    "standard_cost": str(std_cost),
                    "currency_code": "INR",
                    "hsn_code": "85423100",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": "",
                    "created_at": now,
                    "updated_at": now,
                }
                pol_row: CsvRow = {
                    "policy_id": pol_id,
                    "material_id": mat_id,
                    "safety_stock": str(safety_stock),
                    "max_stock": str(max(reorder_point * 2, safety_stock * 4, int(round(qty)) * 2, 1000)),
                    "reorder_point": str(reorder_point),
                    "tenant_id": ctx.tenant_id,
                    "plant_id": plant_id,
                    "created_at": now,
                    "updated_at": now,
                }
                stk_row: CsvRow = {
                    "stock_id": stk_id,
                    "location_id": location_id,
                    "material_id": mat_id,
                    "lot_id": "",
                    "on_hand": str(round(qty, 3)),
                    "allocated": "0",
                    "reserved": "0",
                    "damaged_rejected": "0",
                    "blocked": "0",
                    "qc_hold": str(round(qc_hold_qty, 3)),
                    "in_transit": "0",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": plant_id,
                    "created_at": now,
                    "updated_at": now,
                }
                mov_row: CsvRow = {
                    "movement_id": mov_id,
                    "material_id": mat_id,
                    "location_id": location_id,
                    "lot_id": "",
                    "movement_type": "opening",
                    "quantity": str(round(qty, 3)),
                    "reference": str(payload.get("reference") or "OPENING-STOCK").strip(),
                    "tenant_id": ctx.tenant_id,
                    "plant_id": plant_id,
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("materials", mat_row, None)
                tx.upsert("material_policies", pol_row, None)
                tx.upsert("inventory_stock", stk_row, None)
                tx.upsert("inventory_movements", mov_row, None)

                def _after_rm() -> None:
                    live_mat = self.store.get_live_row("materials", mat_id) or mat_row
                    live_pol = self.store.get_live_row("material_policies", pol_id) or pol_row
                    self.store.materials_by_id[mat_id] = live_mat
                    self.store.material_policies_by_key[f"{ctx.tenant_id}:{plant_id}:{mat_id}"] = live_pol

                tx.on_after_commit(_after_rm)
                return mat_id

            mat_id = self.store.run_transaction(self._actor(ctx), "ADD_RAW_MATERIAL", _tx_add_new_rm)
            return {
                "action": action,
                "materialId": mat_id,
                "message": f"Added raw material {code} ({mat_id}) with {qty:,.0f} {unit} at {location_id} to DB",
                "overview": self.get_inventory_overview(plant_id, True, ctx),
            }

        raise HttpError(400, "UNSUPPORTED_ACTION", f"Unsupported inventory workflow action: {action}")

    def decide_approval(
        self,
        approval_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
    ) -> Dict[str, Any]:
        approval = self.store.approvals_by_id.get(approval_id)
        if not approval:
            raise HttpError(404, "APPROVAL_NOT_FOUND", f"Approval request {approval_id} not found.")
        assert_entity_scope(ctx, approval, f"Approval {approval_id}")

        decision = str(payload.get("decision") or "")
        reason = str(payload.get("reason") or "")
        expected_version = payload.get("expectedVersion")
        idempotency_key = payload.get("idempotencyKey")

        operation = "POST:/approvals/decisions"
        request_hash = json.dumps(
            {"decision": decision, "reason": reason, "expectedVersion": expected_version},
            sort_keys=False,
        )
        scoped_key = (
            build_scoped_idempotency_key(
                ctx.tenant_id, ctx.user_id, operation, approval_id, idempotency_key
            )
            if idempotency_key
            else None
        )

        if scoped_key:
            cached = self.store.idempotency_store.get(scoped_key)
            if cached:
                if cached.request_hash == "__LEGACY_UNHASHED__":
                    cached_resp = cached.response_value if isinstance(cached.response_value, dict) else {}
                    expected_status = (
                        "APPROVED"
                        if decision == "APPROVE"
                        else ("REJECTED" if decision == "REJECT" else "INFO_REQUESTED")
                    )
                    if cached_resp.get("status") and cached_resp.get("status") != expected_status:
                        raise HttpError(
                            422,
                            "IDEMPOTENCY_PAYLOAD_MISMATCH",
                            f'Legacy Idempotency-Key "{idempotency_key}" does not match decision "{decision}".',
                        )
                    return cached.response_value
                if cached.request_hash != request_hash:
                    raise HttpError(
                        422,
                        "IDEMPOTENCY_PAYLOAD_MISMATCH",
                        f'Idempotency-Key "{idempotency_key}" was already used with a different request payload.',
                    )
                return cached.response_value

        current_version = self.store.get_version(f"approval:{approval_id}")
        if current_version != expected_version:
            raise HttpError(
                409,
                "VERSION_CONFLICT",
                f"409 Conflict: Expected version v{expected_version}, but active version is v{current_version}.",
            )

        if approval.get("status") in ("approved", "rejected"):
            raise HttpError(
                409,
                "APPROVAL_ALREADY_DECIDED",
                f'Approval request {approval_id} is already finalized with status "{approval.get("status")}".',
            )

        if decision in ("REJECT", "REQUEST_INFO") and not reason.strip():
            raise HttpError(
                422,
                "REASON_REQUIRED",
                "A decision rationale reason is mandatory for Reject or Request Info.",
            )

        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
            if scoped_key:
                cached_tx = self.store.idempotency_store.get(scoped_key)
                if cached_tx:
                    if cached_tx.request_hash != request_hash:
                        raise HttpError(
                            422,
                            "IDEMPOTENCY_PAYLOAD_MISMATCH",
                            f'Idempotency-Key "{idempotency_key}" was already used with a different request payload.',
                        )
                    return cached_tx.response_value

            next_status = (
                "approved"
                if decision == "APPROVE"
                else ("rejected" if decision == "REJECT" else "info_requested")
            )
            next_approval: CsvRow = {
                **approval,
                "status": next_status,
                "decision_reason": reason or f"Decided by {ctx.role}",
                "response_at": now,
                "updated_at": now,
            }
            tx.upsert("approval_requests", next_approval, approval)

            if decision == "APPROVE" and approval.get("subject_type") in (
                "order_promise",
                "discount_exception",
            ):
                ord_row = self.store.orders_by_id.get(approval.get("subject_id", ""))
                if ord_row:
                    next_ord: CsvRow = {
                        **ord_row,
                        "status": "promised",
                        "promised_date": ord_row.get("promised_date") or ord_row.get("requested_date", ""),
                        "updated_at": now,
                    }
                    tx.upsert("customer_orders", next_ord, ord_row)
                    tx.bump_version(f"order:{ord_row['order_id']}")

            next_version = tx.bump_version(f"approval:{approval_id}")
            result = {
                "id": approval["approval_id"],
                "status": next_status.upper(),
                "decisionReason": next_approval["decision_reason"],
                "responseAt": next_approval["response_at"],
                "version": next_version,
            }
            if idempotency_key:
                tx.save_idempotency(
                    raw_key=idempotency_key,
                    operation=operation,
                    target_id=approval_id,
                    request_hash=request_hash,
                    status_code=200,
                    response=result,
                )
            return result

        return self.store.run_transaction(self._actor(ctx), "DECIDE_APPROVAL", _tx_fn)

    def release_quarantine(
        self,
        grn_id: str,
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        grn = self.store.grns_by_id.get(grn_id)
        if not grn:
            raise HttpError(404, "GRN_NOT_FOUND", f"Receipt {grn_id} not found.")
        assert_entity_scope(ctx, grn, f"GRN {grn_id}")

        operation = "POST:/inbound/receipts/qms-release"
        request_hash = json.dumps({"grnId": grn_id})
        replayed = self._lookup_idempotent_replay(ctx, operation, grn_id, idempotency_key, request_hash)
        if replayed is not None:
            return replayed

        lines = self.store.grn_lines_by_grn_id.get(grn_id, [])
        has_conditional = any(
            (self.store.qc_by_grn_line_id.get(line["grn_line_id"]) or {}).get("result") == "conditional"
            for line in lines
        )
        if grn.get("status") == "accepted" and not has_conditional:
            return {
                "id": grn["grn_id"],
                "qmsDisposition": "PASS",
                "quarantineReleased": True,
                "releasedQty": 0,
                "alreadyReleased": True,
            }

        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
            released_qty = 0.0
            for line in lines:
                qc = self.store.qc_by_grn_line_id.get(line["grn_line_id"])
                if qc and qc.get("result") == "conditional":
                    next_qc: CsvRow = {**qc, "result": "pass", "updated_at": now}
                    tx.upsert("qc_inspections", next_qc, qc)
                    released_qty += _num(line.get("qty_received"))

            next_grn: CsvRow = {**grn, "status": "accepted", "updated_at": now}
            tx.upsert("goods_receipt_notes", next_grn, grn)

            mov: CsvRow = {
                "movement_id": f"MOV-QMS-{int(time.time() * 1000)}",
                "material_id": "MAT-0001",
                "movement_type": "QMS_RELEASE_TO_USABLE",
                "quantity": str(int(released_qty) if float(released_qty).is_integer() else released_qty),
                "reference_id": grn_id,
                "tenant_id": ctx.tenant_id,
                "plant_id": grn.get("plant_id", ""),
                "created_at": now,
                "updated_at": now,
            }
            tx.upsert("inventory_movements", mov, None)

            result = {
                "id": grn["grn_id"],
                "qmsDisposition": "PASS",
                "quarantineReleased": True,
                "releasedQty": int(released_qty) if float(released_qty).is_integer() else released_qty,
            }
            if idempotency_key:
                tx.save_idempotency(
                    raw_key=idempotency_key,
                    operation=operation,
                    target_id=grn_id,
                    request_hash=request_hash,
                    status_code=200,
                    response=result,
                )
            return result

        return self.store.run_transaction(self._actor(ctx), "RELEASE_QUARANTINE", _tx_fn)

    def resolve_exception(
        self,
        exception_id: str,
        reason: str,
        ctx: RequestContext,
    ) -> Dict[str, Any]:
        ex = self.store.workflow_exceptions_by_id.get(exception_id)
        if not ex:
            raise HttpError(404, "EXCEPTION_NOT_FOUND", f"Exception {exception_id} not found.")
        assert_entity_scope(ctx, ex, f"Exception {exception_id}")
        if ex.get("status") == "resolved":
            return {
                "id": ex["exception_id"],
                "status": ex["status"],
                "resolvedBy": ex.get("resolved_by") or None,
                "resolvedAt": ex.get("resolved_at") or None,
                "recommendation": ex.get("recommendation", ""),
            }

        now = self._now_str()
        trimmed = reason.strip()
        next_rec = f"{ex.get('recommendation', '')} [Resolution: {trimmed}]" if trimmed else ex.get("recommendation", "")

        def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
            next_row: CsvRow = {
                **ex,
                "status": "resolved",
                "resolved_by": ctx.user_id,
                "resolved_at": now,
                "updated_at": now,
                "recommendation": next_rec,
            }
            tx.upsert("workflow_exceptions", next_row, ex)
            return {
                "id": next_row["exception_id"],
                "status": next_row["status"],
                "resolvedBy": next_row["resolved_by"],
                "resolvedAt": next_row["resolved_at"],
                "recommendation": next_row["recommendation"],
            }

        return self.store.run_transaction(self._actor(ctx), "RESOLVE_EXCEPTION", _tx_fn)

    def retry_agent_task(self, task_id: str, ctx: RequestContext) -> Dict[str, Any]:
        tasks = self.store.get_table("workflow_tasks")
        task = next(
            (t for t in tasks if t.get("task_id") == task_id or t.get("workflow_id") == task_id),
            None,
        )
        if not task:
            raise HttpError(404, "TASK_NOT_FOUND", f"Agent task or run {task_id} not found.")
        assert_entity_scope(ctx, task, f"Task {task_id}")
        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
            next_task: CsvRow = {**task, "status": "completed", "updated_at": now}
            tx.upsert("workflow_tasks", next_task, task)

            evt_id = f"EVT-RETRY-{int(time.time() * 1000)}"
            evt: CsvRow = {
                "event_id": evt_id,
                "workflow_id": task.get("workflow_id", ""),
                "event_type": "technical_retry_completed",
                "payload": json.dumps({"task_id": task["task_id"], "retried_by": ctx.user_id}),
                "created_at": now,
                "tenant_id": ctx.tenant_id,
                "plant_id": (
                    task.get("plant_id")
                    or ctx.plant_id
                    or (ctx.allowed_plants[0] if ctx.allowed_plants else "P01")
                ),
            }
            tx.upsert("workflow_events", evt, None)
            tx.on_after_commit(
                lambda: self.store.push_group(
                    self.store.workflow_events_by_workflow_id,
                    task.get("workflow_id", ""),
                    self.store.get_live_row("workflow_events", evt_id) or evt,
                )
            )
            return {
                "taskId": task["task_id"],
                "workflowId": task.get("workflow_id", ""),
                "status": next_task["status"],
                "retriedBy": ctx.user_id,
                "retriedAt": now,
            }

        return self.store.run_transaction(self._actor(ctx), "RETRY_AGENT_TASK", _tx_fn)

    def create_delegation(self, payload: Dict[str, Any], ctx: RequestContext) -> Dict[str, Any]:
        delegate_user_id = payload.get("delegateUserId")
        valid_from = payload.get("validFrom")
        valid_to = payload.get("validTo")
        if not delegate_user_id or not valid_from or not valid_to:
            raise HttpError(
                400,
                "INVALID_DELEGATION",
                "delegateUserId, validFrom, and validTo are required.",
            )
        plant_id = ctx.plant_id or (ctx.allowed_plants[0] if ctx.allowed_plants else "P01")
        assert_plant_access(ctx, plant_id, f"Plant {plant_id}")
        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> str:
            dlg_id = f"DLG-{self._next_seq_number('approval_delegations', 'delegation_id', 'DLG-'):06d}"
            row: CsvRow = {
                "delegation_id": dlg_id,
                "delegator_user_id": str(payload.get("delegatorUserId") or ctx.user_id),
                "delegate_user_id": str(delegate_user_id),
                "scope": str(payload.get("scope") or "all_assigned_approvals"),
                "valid_from": str(valid_from),
                "valid_to": str(valid_to),
                "reason": str(payload.get("reason") or "Planned delegation"),
                "status": "active",
                "tenant_id": ctx.tenant_id,
                "plant_id": plant_id,
                "created_at": now,
                "updated_at": now,
            }
            tx.upsert("approval_delegations", row, None)
            return dlg_id

        del_id = self.store.run_transaction(self._actor(ctx), "CREATE_DELEGATION", _tx_fn)
        created = next((d for d in self.get_delegations(None, ctx) if d["delegationId"] == del_id), None)
        if not created:
            raise HttpError(500, "DELEGATION_COMMIT_FAILED", f"Delegation {del_id} not materialized.")
        return created

    def revoke_delegation(self, delegation_id: str, ctx: RequestContext) -> Dict[str, Any]:
        row = next(
            (d for d in self.store.get_table("approval_delegations") if d.get("delegation_id") == delegation_id),
            None,
        )
        if not row:
            raise HttpError(404, "DELEGATION_NOT_FOUND", f"Delegation {delegation_id} not found.")
        assert_entity_scope(ctx, row, f"Delegation {delegation_id}")
        if row.get("status") == "revoked":
            return {"delegationId": row["delegation_id"], "status": row["status"]}

        def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
            next_row: CsvRow = {**row, "status": "revoked", "updated_at": self._now_str()}
            tx.upsert("approval_delegations", next_row, row)
            return {"delegationId": row["delegation_id"], "status": next_row["status"]}

        return self.store.run_transaction(self._actor(ctx), "REVOKE_DELEGATION", _tx_fn)

    def create_rfq(self, payload: Dict[str, Any], ctx: RequestContext) -> Dict[str, Any]:
        material_id = payload.get("materialId")
        quantity = payload.get("quantity")
        deadline = payload.get("deadline")
        if not material_id or not deadline or not (isinstance(quantity, (int, float)) and quantity > 0):
            raise HttpError(
                400,
                "INVALID_RFQ",
                "materialId, positive quantity, and deadline are required.",
            )
        plant_id = payload.get("plantId") or ctx.plant_id or (ctx.allowed_plants[0] if ctx.allowed_plants else "P01")
        assert_plant_access(ctx, plant_id, f"Plant {plant_id}")
        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
            rfq_id = f"RFQ-{self._next_seq_number('rfqs', 'rfq_id', 'RFQ-'):06d}"
            rfq_row: CsvRow = {
                "rfq_id": rfq_id,
                "proposal_id": f"PRP-{int(time.time() * 1000)}",
                "deadline": str(deadline),
                "status": "open",
                "tenant_id": ctx.tenant_id,
                "plant_id": plant_id,
                "created_at": now,
                "updated_at": now,
            }
            tx.upsert("rfqs", rfq_row, None)

            suppliers = [
                s for s in self.store.get_table("suppliers") if s.get("tenant_id") == ctx.tenant_id
            ][:2]
            next_qt_num = self._next_seq_number("supplier_quotes", "quote_id", "QT-")
            quote_rows: List[CsvRow] = []
            for idx, sup in enumerate(suppliers):
                unit_price = 585 if idx == 0 else 610
                freight = 3.5 if idx == 0 else 2.0
                qt_id = f"QT-{next_qt_num + idx:06d}"
                q_row: CsvRow = {
                    "quote_id": qt_id,
                    "rfq_id": rfq_id,
                    "supplier_id": sup["supplier_id"],
                    "price": str(unit_price),
                    "currency_code": "INR",
                    "lead_time": str(5 if idx == 0 else 4),
                    "freight": str(freight),
                    "duty_tax": "0.0",
                    "landed_cost": str(unit_price + freight),
                    "payment_terms": "Net 30",
                    "valid_until": str(deadline),
                    "is_selected": "False",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": plant_id,
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("supplier_quotes", q_row, None)
                quote_rows.append(q_row)

            def _after() -> None:
                self.store.rfqs_by_id[rfq_id] = self.store.get_live_row("rfqs", rfq_id) or rfq_row
                self.store.quotes_by_rfq_id[rfq_id] = [
                    self.store.get_live_row("supplier_quotes", q["quote_id"]) or q for q in quote_rows
                ]

            tx.on_after_commit(_after)
            mat = self.store.materials_by_id.get(str(material_id))
            return {
                "id": rfq_id,
                "rfqNumber": rfq_id,
                "plantId": plant_id,
                "materialId": str(material_id),
                "materialName": (mat.get("name") if mat else None) or str(material_id),
                "targetQuantity": quantity,
                "requiredDate": str(deadline),
                "status": "OPEN",
                "quotesCount": len(quote_rows),
            }

        return self.store.run_transaction(self._actor(ctx), "CREATE_RFQ", _tx_fn)

    def create_award_decision(self, payload: Dict[str, Any], ctx: RequestContext) -> Dict[str, Any]:
        rfq_id = str(payload.get("rfqId") or "")
        quote_id = str(payload.get("quoteId") or "")
        reason = str(payload.get("reason") or "")
        idempotency_key = payload.get("idempotencyKey")

        rfq = self.store.rfqs_by_id.get(rfq_id)
        if not rfq:
            raise HttpError(404, "RFQ_NOT_FOUND", f"RFQ {rfq_id} not found.")
        assert_entity_scope(ctx, rfq, f"RFQ {rfq_id}")

        operation = "POST:/procurement/awards"
        request_hash = json.dumps({"rfqId": rfq_id, "quoteId": quote_id, "reason": reason}, sort_keys=False)
        replayed = self._lookup_idempotent_replay(ctx, operation, rfq_id, idempotency_key, request_hash)
        if replayed is not None:
            return replayed

        if rfq.get("status") == "awarded":
            raise HttpError(409, "RFQ_ALREADY_AWARDED", f"RFQ {rfq_id} has already been awarded.")

        quotes = self.store.quotes_by_rfq_id.get(rfq_id, [])
        quote = next((q for q in quotes if q.get("quote_id") == quote_id), None)
        if not quote:
            raise HttpError(404, "QUOTE_NOT_FOUND", f"Quote {quote_id} not found for RFQ {rfq_id}.")

        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
            for q in quotes:
                next_q: CsvRow = {
                    **q,
                    "is_selected": "True" if q.get("quote_id") == quote_id else "False",
                    "updated_at": now,
                }
                tx.upsert("supplier_quotes", next_q, q)

            award_id = f"AWD-{self._next_seq_number('award_decisions', 'award_id', 'AWD-'):06d}"
            award_row: CsvRow = {
                "award_id": award_id,
                "rfq_id": rfq_id,
                "quote_id": quote_id,
                "reason": reason or "Buyer L1 selected best landed cost / lead-time balance",
                "decided_by": ctx.user_id,
                "run_id": f"TSK-BUYER-{int(time.time() * 1000)}",
                "recommended_by": "A-RFQ",
                "recommended_at": now,
                "decided_at": now,
                "awarded_quantity": "1000.0",
                "tenant_id": ctx.tenant_id,
                "plant_id": rfq.get("plant_id", ""),
                "created_at": now,
                "updated_at": now,
            }
            tx.upsert("award_decisions", award_row, None)

            next_rfq: CsvRow = {**rfq, "status": "awarded", "updated_at": now}
            tx.upsert("rfqs", next_rfq, rfq)

            po_id = f"PO-{self._next_seq_number('purchase_orders', 'po_id', 'PO-'):06d}"
            po_row: CsvRow = {
                "po_id": po_id,
                "rfq_id": rfq_id,
                "supplier_id": quote.get("supplier_id", ""),
                "budget_id": "BUD-0001",
                "approval_id": f"APR-PO-{int(time.time() * 1000)}",
                "total_cost": str(_num(quote.get("landed_cost")) * 1000),
                "currency_code": quote.get("currency_code") or "INR",
                "status": "pending_approval",
                "tenant_id": ctx.tenant_id,
                "plant_id": rfq.get("plant_id", ""),
                "created_at": now,
                "updated_at": now,
            }
            tx.upsert("purchase_orders", po_row, None)

            def _after() -> None:
                live_award = self.store.get_live_row("award_decisions", award_id) or award_row
                live_po = self.store.get_live_row("purchase_orders", po_id) or po_row
                self.store.push_group(self.store.awards_by_rfq_id, rfq_id, live_award)
                self.store.po_by_id[po_id] = live_po

            tx.on_after_commit(_after)

            result = {
                "awardId": award_id,
                "rfqId": rfq_id,
                "quoteId": quote_id,
                "poId": po_id,
                "poStatus": po_row["status"],
                "decidedBy": ctx.user_id,
            }
            if idempotency_key:
                tx.save_idempotency(
                    raw_key=idempotency_key,
                    operation=operation,
                    target_id=rfq_id,
                    request_hash=request_hash,
                    status_code=201,
                    response=result,
                )
            return result

        return self.store.run_transaction(self._actor(ctx), "CREATE_AWARD_DECISION", _tx_fn)

    def approve_purchase_order(self, po_id: str, ctx: RequestContext) -> Dict[str, Any]:
        po = self.store.po_by_id.get(po_id)
        if not po:
            raise HttpError(404, "PO_NOT_FOUND", f"Purchase Order {po_id} not found.")
        assert_entity_scope(ctx, po, f"Purchase Order {po_id}")
        if po.get("status") == "approved":
            return {
                "poId": po["po_id"],
                "status": po["status"],
                "approvedBy": ctx.user_id,
                "approvedAt": po.get("updated_at", ""),
                "alreadyApproved": True,
            }
        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
            next_po: CsvRow = {**po, "status": "approved", "updated_at": now}
            tx.upsert("purchase_orders", next_po, po)
            return {
                "poId": po["po_id"],
                "status": next_po["status"],
                "approvedBy": ctx.user_id,
                "approvedAt": now,
            }

        return self.store.run_transaction(self._actor(ctx), "APPROVE_PURCHASE_ORDER", _tx_fn)

    def record_receipt(self, payload: Dict[str, Any], ctx: RequestContext) -> Dict[str, Any]:
        po_id = payload.get("poId")
        received_qty = payload.get("receivedQty")
        if not po_id or not (isinstance(received_qty, (int, float)) and received_qty > 0):
            raise HttpError(400, "INVALID_GRN", "poId and positive receivedQty are required.")

        plant_id = payload.get("plantId") or ctx.plant_id or (ctx.allowed_plants[0] if ctx.allowed_plants else "P01")
        assert_plant_access(ctx, plant_id, f"Plant {plant_id}")
        existing_po = self.store.po_by_id.get(str(po_id))
        if existing_po:
            assert_entity_scope(ctx, existing_po, f"Purchase Order {po_id}")

        rejected_qty = payload.get("rejectedQty") or 0
        qc_result = payload.get("qcResult") or "pass"
        grn_status = "accepted" if qc_result == "pass" else "quarantined"
        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
            grn_id = f"GRN-{self._next_seq_number('goods_receipt_notes', 'grn_id', 'GRN-'):06d}"
            grn_row: CsvRow = {
                "grn_id": grn_id,
                "po_id": str(po_id),
                "asn_id": str(payload.get("asnId") or f"ASN-{int(time.time() * 1000)}"),
                "arrival_date": now[:10],
                "status": grn_status,
                "tenant_id": ctx.tenant_id,
                "plant_id": plant_id,
                "created_at": now,
                "updated_at": now,
            }
            tx.upsert("goods_receipt_notes", grn_row, None)

            ts = int(time.time() * 1000)
            line_id = f"GRNL-{ts}"
            line_row: CsvRow = {
                "grn_line_id": line_id,
                "grn_id": grn_id,
                "po_line_id": "POL-NEW",
                "qty_received": str(received_qty),
                "qty_rejected": str(rejected_qty),
                "tenant_id": ctx.tenant_id,
                "plant_id": plant_id,
                "created_at": now,
                "updated_at": now,
            }
            tx.upsert("grn_lines", line_row, None)

            insp_id = f"INSP-{ts}"
            qc_row: CsvRow = {
                "inspection_id": insp_id,
                "grn_line_id": line_id,
                "inspector_user_id": ctx.user_id,
                "result": str(qc_result),
                "notes": "Recorded via Inbound Dock Workbench",
                "tenant_id": ctx.tenant_id,
                "plant_id": plant_id,
                "created_at": now,
                "updated_at": now,
            }
            tx.upsert("qc_inspections", qc_row, None)

            def _after() -> None:
                self.store.grns_by_id[grn_id] = self.store.get_live_row("goods_receipt_notes", grn_id) or grn_row
                self.store.grn_lines_by_grn_id[grn_id] = [
                    self.store.get_live_row("grn_lines", line_id) or line_row
                ]
                self.store.qc_by_grn_line_id[line_id] = (
                    self.store.get_live_row("qc_inspections", insp_id) or qc_row
                )

            tx.on_after_commit(_after)

            return {
                "id": grn_id,
                "grnNumber": grn_id,
                "poNumber": grn_row["po_id"],
                "status": grn_status,
                "qmsDisposition": (
                    "PASS" if qc_result == "pass" else ("QUARANTINE" if qc_result == "conditional" else "FAIL")
                ),
                "receivedQty": received_qty,
                "discrepancyQty": rejected_qty,
            }

        return self.store.run_transaction(self._actor(ctx), "RECORD_RECEIPT", _tx_fn)

    def approve_shipment_booking(self, shipment_id: str, ctx: RequestContext) -> Dict[str, Any]:
        shp = self.store.shipments_by_id.get(shipment_id)
        if not shp:
            raise HttpError(404, "SHIPMENT_NOT_FOUND", f"Shipment {shipment_id} not found.")
        assert_entity_scope(ctx, shp, f"Shipment {shipment_id}")
        if shp.get("status") not in ("planned", "pending_booking"):
            return {
                "shipmentId": shp["shipment_id"],
                "status": shp.get("status", ""),
                "truckBookingApproved": True,
                "approvedBy": ctx.user_id,
                "approvedAt": shp.get("updated_at", ""),
            }
        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
            next_shp: CsvRow = {**shp, "status": "dispatched", "updated_at": now}
            tx.upsert("shipments", next_shp, shp)
            return {
                "shipmentId": shp["shipment_id"],
                "status": next_shp["status"],
                "truckBookingApproved": True,
                "approvedBy": ctx.user_id,
                "approvedAt": now,
            }

        return self.store.run_transaction(self._actor(ctx), "APPROVE_SHIPMENT_BOOKING", _tx_fn)

    def create_shipment(self, payload: Dict[str, Any], ctx: RequestContext) -> Dict[str, Any]:
        order_id = str(payload.get("orderId") or "").strip()
        if not order_id or order_id not in self.store.orders_by_id:
            raise HttpError(404, "ORDER_NOT_FOUND", f"Order {order_id} not found.")
        ord_row = self.store.orders_by_id[order_id]
        assert_entity_scope(ctx, ord_row, f"Order {order_id}")

        plant_id = ord_row.get("plant_id") or ctx.plant_id or "P01"
        carrier_id = str(payload.get("carrierId") or "CAR-001").strip()
        vehicle_no = str(payload.get("vehicleNo") or "TN-01-SCM-4401").strip()
        eta = str(payload.get("eta") or ord_row.get("promised_date") or "2026-12-30").strip()
        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> str:
            shp_num = self._next_seq_number("shipments", "shipment_id", "SHP-")
            shp_id = f"SHP-{shp_num:06d}"
            shp_row: CsvRow = {
                "shipment_id": shp_id,
                "order_id": order_id,
                "carrier_id": carrier_id,
                "tracking_number": str(900000 + shp_num),
                "dispatch_date": now[:10],
                "eta": eta,
                "lr_number": f"LR-{shp_num:06d}",
                "vehicle_no": vehicle_no,
                "status": "pending_booking",
                "tenant_id": ctx.tenant_id,
                "plant_id": plant_id,
                "created_at": now,
                "updated_at": now,
            }
            tx.upsert("shipments", shp_row, None)

            def _after() -> None:
                live = self.store.get_live_row("shipments", shp_id) or shp_row
                self.store.shipments_by_id[shp_id] = live
                self.store.shipments_by_order_id.setdefault(order_id, []).append(live)

            tx.on_after_commit(_after)
            return shp_id

        shp_id = self.store.run_transaction(self._actor(ctx), "CREATE_SHIPMENT", _tx_fn)
        return self.get_shipment_detail(shp_id, None, ctx)

    def record_shipment_delivery(
        self,
        shipment_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
    ) -> Dict[str, Any]:
        shp = self.store.shipments_by_id.get(shipment_id)
        if not shp:
            raise HttpError(404, "SHIPMENT_NOT_FOUND", f"Shipment {shipment_id} not found.")
        assert_entity_scope(ctx, shp, f"Shipment {shipment_id}")

        signed_by = str(payload.get("signedBy") or "").strip()
        if not signed_by:
            raise HttpError(400, "INVALID_POD", "signedBy is required for Digital POD.")
        designation = str(payload.get("receiverDesignation") or "Receiving Manager").strip()
        ord_row = self.store.orders_by_id.get(shp.get("order_id", ""))
        cust = self.store.customers_by_id.get(ord_row.get("customer_id", "")) if ord_row else None
        org = str(
            payload.get("receiverOrganisation")
            or (cust.get("name") if cust else None)
            or "Customer Warehouse"
        ).strip()
        discrepancy = str(payload.get("discrepancyStatus") or "none").lower()
        if discrepancy not in ("none", "shortage", "damaged", "discrepancy"):
            discrepancy = "none"
        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> None:
            pod_id = f"POD-{self._next_seq_number('proof_of_delivery', 'pod_id', 'POD-'):06d}"
            pod_row: CsvRow = {
                "pod_id": pod_id,
                "shipment_id": shipment_id,
                "document_id": f"DOC-POD-{shipment_id}",
                "delivered_at": now,
                "signed_by": signed_by,
                "receiver_designation": designation,
                "receiver_organisation": org,
                "discrepancy_status": discrepancy,
                "tenant_id": shp.get("tenant_id") or ctx.tenant_id,
                "plant_id": shp.get("plant_id") or "",
                "created_at": now,
                "updated_at": now,
            }
            next_shp: CsvRow = {**shp, "status": "delivered", "updated_at": now}
            tx.upsert("proof_of_delivery", pod_row, None)
            tx.upsert("shipments", next_shp, shp)
            if ord_row:
                tx.upsert("customer_orders", {**ord_row, "status": "delivered", "updated_at": now}, ord_row)

            def _after() -> None:
                live_pod = self.store.get_live_row("proof_of_delivery", pod_id) or pod_row
                live_shp = self.store.get_live_row("shipments", shipment_id) or next_shp
                self.store.pod_by_id[pod_id] = live_pod
                self.store.pod_by_shipment_id[shipment_id] = live_pod
                self.store.shipments_by_id[shipment_id] = live_shp
                if ord_row:
                    self.store.orders_by_id[ord_row["order_id"]] = (
                        self.store.get_live_row("customer_orders", ord_row["order_id"]) or ord_row
                    )

            tx.on_after_commit(_after)

        self.store.run_transaction(self._actor(ctx), "RECORD_SHIPMENT_POD", _tx_fn)
        return self.get_shipment_detail(shipment_id, None, ctx)

    def invite_user(self, payload: Dict[str, Any], ctx: RequestContext) -> CsvRow:
        name = payload.get("name")
        email = payload.get("email")
        role = payload.get("role")
        if not name or not email or not role:
            raise HttpError(400, "INVALID_USER", "name, email, and role are required.")
        plant_id = payload.get("plantId") or ctx.plant_id or (ctx.allowed_plants[0] if ctx.allowed_plants else "P01")
        assert_plant_access(ctx, plant_id, f"Plant {plant_id}")
        now = self._now_str()

        def _tx_fn(tx: StoreTransaction) -> CsvRow:
            user_id = f"USR-{self._next_seq_number('users_and_roles', 'user_id', 'USR-'):03d}"
            user_row: CsvRow = {
                "user_id": user_id,
                "name": str(name),
                "email": str(email),
                "role": str(role),
                "tenant_id": ctx.tenant_id,
                "plant_id": plant_id,
                "is_active": "True",
                "created_at": now,
                "updated_at": now,
            }
            grant_row: CsvRow = {
                "user_id": user_id,
                "plant_id": plant_id,
                "tenant_id": ctx.tenant_id,
                "created_at": now,
            }
            tx.upsert("users_and_roles", user_row, None)
            tx.upsert("user_plants", grant_row, None)

            def _after() -> None:
                self.store.users_by_id[user_id] = (
                    self.store.get_live_row("users_and_roles", user_id) or user_row
                )
                u_list = self.store.user_plants_by_user_id.setdefault(user_id, [])
                if plant_id not in u_list:
                    u_list.append(plant_id)
                ut_list = self.store.user_plants_by_user_tenant.setdefault(f"{user_id}:{ctx.tenant_id}", [])
                if plant_id not in ut_list:
                    ut_list.append(plant_id)

            tx.on_after_commit(_after)
            return user_row

        return self.store.run_transaction(self._actor(ctx), "INVITE_USER", _tx_fn)

    def assign_user_role(self, user_id: str, role: str, ctx: RequestContext) -> CsvRow:
        user = self.store.users_by_id.get(user_id)
        if not user:
            raise HttpError(404, "USER_NOT_FOUND", f"User {user_id} not found.")
        user_plants = self.store.get_user_plants(user_id, user.get("tenant_id", ""))
        primary_plant = user.get("plant_id") or (user_plants[0] if user_plants else None)
        assert_entity_scope(
            ctx,
            {"tenant_id": user.get("tenant_id"), "plant_id": primary_plant},
            f"User {user_id}",
        )

        def _tx_fn(tx: StoreTransaction) -> CsvRow:
            next_user: CsvRow = {**user, "role": role, "updated_at": self._now_str()}
            tx.upsert("users_and_roles", next_user, user)
            return next_user

        return self.store.run_transaction(self._actor(ctx), "ASSIGN_USER_ROLE", _tx_fn)

    def update_policy_rule(
        self,
        rule_id: str,
        patch: Dict[str, Any],
        ctx: RequestContext,
    ) -> CsvRow:
        rule = next(
            (r for r in self.store.get_table("policy_rules") if r.get("rule_id") == rule_id),
            None,
        )
        if not rule:
            raise HttpError(404, "POLICY_NOT_FOUND", f"Policy rule {rule_id} not found.")
        assert_entity_scope(ctx, rule, f"Policy {rule_id}")

        def _tx_fn(tx: StoreTransaction) -> CsvRow:
            active_val = (
                ("True" if patch["active"] else "False")
                if "active" in patch and patch["active"] is not None
                else rule.get("active", "True")
            )
            limit_val = (
                str(patch["limitAmount"])
                if "limitAmount" in patch and patch["limitAmount"] is not None
                else rule.get("limit_amount", "")
            )
            next_rule: CsvRow = {
                **rule,
                "active": active_val,
                "limit_amount": limit_val,
                "updated_at": self._now_str(),
            }
            tx.upsert("policy_rules", next_rule, rule)
            return next_rule

        return self.store.run_transaction(self._actor(ctx), "UPDATE_POLICY_RULE", _tx_fn)

