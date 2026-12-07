from __future__ import annotations

from contextlib import ExitStack, contextmanager
import hashlib
import json
import math
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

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
        self._locks_guard = threading.Lock()
        self._entity_locks: Dict[str, threading.RLock] = {}
        self._rfq_material_hints: Dict[str, Tuple[str, float]] = {}
        self._approval_requesters: Dict[str, str] = {}

    @contextmanager
    def _entity_lock(self, key: str) -> Iterator[None]:
        with self._locks_guard:
            lock = self._entity_locks.get(key)
            if lock is None:
                lock = threading.RLock()
                self._entity_locks[key] = lock
        with lock:
            yield

    @contextmanager
    def _distributed_lock(
        self,
        keys: Sequence[str],
        *,
        refresh_tables: Sequence[str] = (),
        row_locks: Sequence[Tuple[str, str]] = (),
        tenant_id: Optional[str] = None,
    ) -> Iterator[None]:
        sorted_keys = sorted(set(keys))
        eff_tenant_id = tenant_id
        if eff_tenant_id is None and sorted_keys and ":" in sorted_keys[0]:
            parts = sorted_keys[0].split(":")
            if len(parts) >= 2 and parts[1]:
                eff_tenant_id = parts[1]
        with ExitStack() as stack:
            for key in sorted_keys:
                stack.enter_context(self._entity_lock(key))
            with self.store.distributed_transaction(
                sorted_keys,
                refresh_tables=refresh_tables,
                row_locks=row_locks,
                tenant_id=eff_tenant_id,
            ):
                yield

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
    def _in_tenant(row: Optional[CsvRow], ctx: Optional[RequestContext], *, allow_global: bool = False) -> Optional[CsvRow]:
        if row is None or not ctx or not ctx.tenant_id:
            return row
        row_tid = row.get("tenant_id")
        if not row_tid or row_tid == ctx.tenant_id or (allow_global and row_tid == "GLOBAL"):
            return row
        return None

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
            round((on_time_count / len(fulfilled_orders)) * 100.0, 1) if fulfilled_orders else 0.0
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
                else 0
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
        if ctx and ctx.tenant_id and hasattr(self.store, "ensure_order_detail_loaded"):
            self.store.ensure_order_detail_loaded(ctx.tenant_id, order_id)
        o = (
            self.store.get_tenant_row("customer_orders", order_id, ctx.tenant_id)
            if ctx and ctx.tenant_id and hasattr(self.store, "get_tenant_row")
            else self.store.orders_by_id.get(order_id)
        )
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

        customer = (
            self.store.get_tenant_row("customers", o.get("customer_id", ""), ctx.tenant_id)
            if ctx and ctx.tenant_id and hasattr(self.store, "get_tenant_row")
            else self._in_tenant(self.store.customers_by_id.get(o.get("customer_id", "")), ctx)
        )
        customer_terms = self._in_tenant(self.store.customer_terms_by_customer_id.get(o.get("customer_id", "")), ctx)
        raw_items = [
            it
            for it in self.store.order_items_by_order_id.get(order_id, [])
            if not ctx or not ctx.tenant_id or not it.get("tenant_id") or it.get("tenant_id") == ctx.tenant_id
        ]

        items: List[Dict[str, Any]] = []
        for idx, it in enumerate(raw_items):
            product = self.store.products_by_id.get(it.get("product_id", ""))
            bom = self.store.boms_by_id.get(it.get("bom_id", ""))
            bom_items: List[Dict[str, Any]] = []
            for bi in self.store.bom_items_by_bom_id.get(it.get("bom_id", ""), []):
                mat = self.store.materials_by_id.get(bi.get("material_id", ""))
                qty_raw = bi.get("quantity") or bi.get("quantity_per_unit") or bi.get("qty_per_unit") or "1"
                scrap_val = _num_out(bi.get("scrap_factor"), 0.0)
                bom_items.append(
                    {
                        "materialId": bi.get("material_id", ""),
                        "materialCode": (mat.get("code") if mat else None) or bi.get("material_id", ""),
                        "materialName": (mat.get("name") if mat else None) or bi.get("material_id", ""),
                        "qtyPerUnit": _num_out(qty_raw, 1.0),
                        "scrapFactor": scrap_val,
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

        finance_check = self._in_tenant(self.store.finance_checks_by_order_id.get(order_id), ctx)
        finance_requests = [
            fr for fr in self.store.finance_requests_by_order_id.get(order_id, [])
            if self._in_tenant(fr, ctx) is not None
        ]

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
                    if self._in_tenant(st, ctx) is not None
                ],
            }
            for p in self.store.feasibility_plans_by_order_id.get(order_id, [])
            if self._in_tenant(p, ctx) is not None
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
            if self._in_tenant(pc, ctx) is not None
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
            if self._in_tenant(f, ctx) is not None
        ]

        status_history = [
            {
                "historyId": h["history_id"],
                "fromStatus": h.get("from_status") or None,
                "toStatus": h.get("to_status", ""),
                "changedAt": h.get("changed_at", ""),
            }
            for h in sorted(
                [x for x in self.store.order_status_history_by_order_id.get(order_id, []) if self._in_tenant(x, ctx) is not None],
                key=lambda x: x.get("changed_at", ""),
            )
        ]

        workflows: List[Dict[str, Any]] = []
        for w in self.store.workflows_by_order_id.get(order_id, []):
            if self._in_tenant(w, ctx) is None:
                continue
            tasks = []
            for t in self.store.workflow_tasks_by_workflow_id.get(w["workflow_id"], []):
                if self._in_tenant(t, ctx) is None:
                    continue
                agent = self._in_tenant(self.store.agents_by_id.get(t.get("agent_id", "")), ctx, allow_global=True)
                grd = self._in_tenant(self.store.grounding_checks_by_task_id.get(t["task_id"]), ctx)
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
            if self._in_tenant(imp, ctx) is not None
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
            if self._in_tenant(a, ctx) is not None
        ]

        shipments = []
        for s in self.store.shipments_by_order_id.get(order_id, []):
            if self._in_tenant(s, ctx) is None:
                continue
            carrier = self._in_tenant(self.store.carriers_by_id.get(s.get("carrier_id", "")), ctx, allow_global=True)
            pod = self._in_tenant(self.store.pod_by_shipment_id.get(s["shipment_id"]), ctx)
            ewb = self._in_tenant(self.store.eway_by_shipment_id.get(s["shipment_id"]), ctx)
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
            "fulfilmentProposals": [
                p for p in (
                    _safe_json_parse(c.get("new_value"))
                    for c in self.store.order_changes_by_order_id.get(order_id, [])
                    if c.get("tenant_id") == o.get("tenant_id")
                    and c.get("change_type") == "partial_fulfilment_proposal"
                )
                if isinstance(p, dict)
            ],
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
                if ctx and ctx.tenant_id and q.get("tenant_id") and q.get("tenant_id") != ctx.tenant_id:
                    continue
                sup = self._in_tenant(self.store.suppliers_by_id.get(q.get("supplier_id", "")), ctx)
                scores = [
                    sc
                    for sc in self.store.scorecards_by_supplier_id.get(q.get("supplier_id", ""), [])
                    if not ctx or not ctx.tenant_id or not sc.get("tenant_id") or sc.get("tenant_id") == ctx.tenant_id
                ]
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

        now_str = self._now_str()
        sla_by_type = {
            s.get("task_type"): s
            for s in self.store.get_table("sla_policies")
            if not ctx or not ctx.tenant_id or s.get("tenant_id") == ctx.tenant_id
        }

        total = len(sorted_rows)
        offset = (page - 1) * limit
        items = []
        for a in sorted_rows[offset : offset + limit]:
            steps = sorted(
                self.store.approval_steps_by_approval_id.get(a["approval_id"], []),
                key=lambda s: int(s.get("sequence") or 1),
            )
            active_step = next((s for s in steps if s.get("status") == "pending"), steps[-1] if steps else None)
            usr = self.store.users_by_id.get(a.get("approver_user_id", ""))
            subj_type = a.get("subject_type", "")
            due_at = a.get("due_at", "")
            is_overdue = bool(a.get("status") == "pending" and due_at and due_at < now_str)
            sla = sla_by_type.get(subj_type)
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
                        active_step.get("approver_role")
                        if active_step
                        else ((usr.get("role") if usr else None) or "Order Commitment Approver")
                    ),
                    "reason": a.get("decision_reason") or None,
                    "requestedAt": a.get("requested_at", ""),
                    "responseAt": a.get("response_at") or None,
                    "dueAt": due_at,
                    "escalatedAt": a.get("escalated_at") or None,
                    "isOverdue": is_overdue,
                    "escalationRole": (sla.get("escalation_role") if sla else None),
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

        released_grn_ids = {
            m.get("reference")
            for m in self.store.get_table("inventory_movements")
            if m.get("movement_type") == "QMS_RELEASE_TO_USABLE"
            and (not ctx or not ctx.tenant_id or m.get("tenant_id") == ctx.tenant_id)
            and m.get("reference")
        }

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
                    "quarantineReleased": g["grn_id"] in released_grn_ids,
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
                    "truckBookingApproved": self._is_shipment_booking_approved(s),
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
        s = (
            self.store.get_tenant_row("shipments", shipment_id, ctx.tenant_id)
            if ctx and ctx.tenant_id and hasattr(self.store, "get_tenant_row")
            else self.store.shipments_by_id.get(shipment_id)
        )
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

        carrier = (
            self.store.get_tenant_row("carriers", s.get("carrier_id", ""), ctx.tenant_id, include_global=True)
            if ctx and ctx.tenant_id and hasattr(self.store, "get_tenant_row")
            else self._in_tenant(self.store.carriers_by_id.get(s.get("carrier_id", "")), ctx, allow_global=True)
        )
        ewb = (
            self.store.get_tenant_row("eway_bills", s["shipment_id"], ctx.tenant_id)
            if ctx and ctx.tenant_id and hasattr(self.store, "get_tenant_row")
            else self._in_tenant(self.store.eway_by_shipment_id.get(s["shipment_id"]), ctx)
        ) or self._in_tenant(self.store.eway_by_shipment_id.get(s["shipment_id"]), ctx)
        pod = self._in_tenant(self.store.pod_by_shipment_id.get(s["shipment_id"]), ctx)
        tracking = [
            ev for ev in self.store.tracking_by_shipment_id.get(s["shipment_id"], [])
            if not ctx or not ctx.tenant_id or not ev.get("tenant_id") or ev.get("tenant_id") == ctx.tenant_id
        ]
        pkgs = [
            pk for pk in self.store.packages_by_shipment_id.get(s["shipment_id"], [])
            if not ctx or not ctx.tenant_id or not pk.get("tenant_id") or pk.get("tenant_id") == ctx.tenant_id
        ]

        return {
            "id": s["shipment_id"],
            "orderId": s.get("order_id", ""),
            "plantId": s.get("plant_id", ""),
            "carrierName": (carrier.get("name") if carrier else None) or s.get("carrier_id", ""),
            "vehicleNo": s.get("vehicle_no", ""),
            "dispatchDate": s.get("dispatch_date", ""),
            "eta": s.get("eta", ""),
            "status": s.get("status", ""),
            "truckBookingApproved": self._is_shipment_booking_approved(s),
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
        pod = (
            self.store.get_tenant_row("proof_of_delivery", pod_id, ctx.tenant_id)
            if ctx and ctx.tenant_id and hasattr(self.store, "get_tenant_row")
            else self.store.pod_by_id.get(pod_id)
        )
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
        shp = (
            self.store.get_tenant_row("shipments", pod.get("shipment_id", ""), ctx.tenant_id)
            if ctx and ctx.tenant_id and hasattr(self.store, "get_tenant_row")
            else self._in_tenant(self.store.shipments_by_id.get(pod.get("shipment_id", "")), ctx)
        )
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

    def _currency_rate_to_inr(self, currency_code: str, tenant_id: Optional[str] = None) -> float:
        code = str(currency_code or "INR").strip().upper()
        if code == "INR":
            return 1.0
        for c in self.store.get_table("currencies"):
            if tenant_id and c.get("tenant_id") and c.get("tenant_id") not in (tenant_id, "GLOBAL"):
                continue
            if str(c.get("currency_code") or "").strip().upper() == code:
                rate = _num(c.get("rate_to_inr"), 0.0)
                if rate > 0:
                    return rate
        defaults = {"USD": 84.6, "EUR": 91.4, "CNY": 11.7}
        return defaults.get(code, 1.0)

    def get_analytics_overview(
        self,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        orders = self._filter_scope(self.store.get_table("customer_orders"), plant_id, ctx)
        shortages = self._filter_scope(self.store.get_table("shortage_alerts"), plant_id, ctx)
        shipments = self._filter_scope(self.store.get_table("shipments"), plant_id, ctx)
        pods = self._filter_scope(self.store.get_table("proof_of_delivery"), plant_id, ctx)
        pos = self._filter_scope(self.store.get_table("purchase_orders"), plant_id, ctx)
        grns = self._filter_scope(self.store.get_table("goods_receipt_notes"), plant_id, ctx)
        budgets = self._filter_scope(self.store.get_table("financial_budgets"), plant_id, ctx)
        cycle_counts = self._filter_scope(self.store.get_table("cycle_counts"), plant_id, ctx)
        llm_calls = self._filter_scope(self.store.get_table("llm_calls"), plant_id, ctx)
        grounding = self._filter_scope(self.store.get_table("grounding_checks"), plant_id, ctx)
        suppliers = self.get_suppliers(ctx)
        tenant_id = ctx.tenant_id if ctx else None

        orders_by_status: Dict[str, int] = {}
        for o in orders:
            k = (o.get("status") or "").lower()
            orders_by_status[k] = orders_by_status.get(k, 0) + 1

        open_shortage_rows = [s for s in shortages if s.get("status") == "open"]
        open_shortages = len(open_shortage_rows)
        exposure_orders: set[str] = set()
        estimated_risk_inr = 0.0
        for s in open_shortage_rows:
            if s.get("order_id"):
                exposure_orders.add(s["order_id"])
            else:
                impacts = self.store.shortage_impacts_by_alert_id.get(s["alert_id"], [])
                for imp in impacts:
                    if imp.get("customer_order_id"):
                        exposure_orders.add(imp["customer_order_id"])
                if not impacts:
                    mat = self.store.materials_by_id.get(s.get("material_id", ""))
                    estimated_risk_inr += _num(s.get("qty_short")) * _num(
                        mat.get("standard_cost") if mat else "0", 0.0
                    )
        for oid in exposure_orders:
            ord_row = self.store.orders_by_id.get(oid)
            if ord_row:
                estimated_risk_inr += _num(ord_row.get("total_amount"))

        usd_to_inr = self._currency_rate_to_inr("USD", tenant_id)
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

        open_pos = [p for p in pos if str(p.get("status") or "").lower() not in ("closed", "cancelled", "rejected")]
        total_po_value_inr = sum(
            _num(p.get("total_cost")) * self._currency_rate_to_inr(str(p.get("currency_code") or "INR"), tenant_id)
            for p in pos
        )

        total_budget_inr = sum(_num(b.get("amount")) for b in budgets)
        total_spent_inr = sum(_num(b.get("spent")) for b in budgets)
        total_balance_inr = sum(_num(b.get("balance")) for b in budgets)

        cc_variances = [c for c in cycle_counts if abs(_num(c.get("variance_qty"))) > 1e-6]
        cc_unadjusted = [c for c in cc_variances if not str(c.get("adjustment_movement_id") or "").strip()]
        cc_net_var = sum(_num(c.get("variance_qty")) for c in cycle_counts)

        eligible_pod_shipments = [
            s for s in shipments
            if str(s.get("status") or "").lower() not in ("cancelled", "rejected")
        ]
        pod_shipment_ids = {p.get("shipment_id") for p in pods if p.get("shipment_id")}

        return {
            "plantId": plant_id or "ALL",
            "orders": {
                "total": len(orders),
                "byStatus": [{"status": st, "count": cnt} for st, cnt in orders_by_status.items()],
            },
            "inventory": {
                "totalShortageAlerts": len(shortages),
                "openShortages": open_shortages,
                "estimatedRiskInr": round(estimated_risk_inr, 2),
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
                "pendingBooking": sum(1 for s in shipments if s.get("status") in ("planned", "pending_booking")),
                "booked": sum(1 for s in shipments if s.get("status") == "booked"),
                "inTransit": sum(1 for s in shipments if s.get("status") == "in_transit"),
                "delivered": sum(1 for s in shipments if s.get("status") == "delivered"),
                "failedDelivery": sum(1 for s in shipments if s.get("status") == "failed_delivery"),
                "podDisputed": sum(1 for s in shipments if s.get("status") == "pod_disputed"),
                "cancelled": sum(1 for s in shipments if s.get("status") == "cancelled"),
                "rejected": sum(1 for s in shipments if s.get("status") == "rejected"),
                "podsVerified": sum(1 for p in pods if p.get("discrepancy_status") == "none"),
                "podsDisputed": sum(1 for p in pods if p.get("discrepancy_status") != "none"),
                "podsPending": sum(
                    1 for s in eligible_pod_shipments if s.get("shipment_id") not in pod_shipment_ids
                ),
            },
            "procurement": {
                "totalPos": len(pos),
                "openPos": len(open_pos),
                "totalPoValueInr": round(total_po_value_inr, 2),
                "totalGrns": len(grns),
            },
            "budgets": {
                "totalBudgetInr": round(total_budget_inr, 2),
                "totalSpentInr": round(total_spent_inr, 2),
                "totalBalanceInr": round(total_balance_inr, 2),
                "utilizationPct": round((total_spent_inr / total_budget_inr) * 100.0, 1) if total_budget_inr > 0 else 0.0,
            },
            "cycleCounts": {
                "totalCounts": len(cycle_counts),
                "varianceCount": len(cc_variances),
                "unadjustedVarianceCount": len(cc_unadjusted),
                "netVarianceQty": round(cc_net_var, 3),
            },
            "agents": {
                "totalLlmCalls": len(llm_calls),
                "totalTokens": int(total_tokens) if float(total_tokens).is_integer() else total_tokens,
                "totalCostInr": round(total_cost_usd * usd_to_inr, 2),
                "avgLatencyMs": avg_latency_ms,
                "groundingPassedPct": grounding_passed_pct,
            },
        }

    def get_reconciliation_report(
        self,
        plant_id: Optional[str],
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        """Read-only cross-domain reconciliation across inventory, in-transit, reservations, PO/GRN, shipments/POD, and budgets."""
        stock_rows = self._filter_scope(self.store.get_table("inventory_stock"), plant_id, ctx)
        movement_rows = self._filter_scope(self.store.get_table("inventory_movements"), plant_id, ctx)
        transfer_rows = [
            tr
            for tr in self.store.get_table("transfer_proposals")
            if (not ctx or not ctx.tenant_id or tr.get("tenant_id") == ctx.tenant_id)
            and (
                not plant_id
                or tr.get("from_plant") == plant_id
                or tr.get("to_plant") == plant_id
            )
        ]
        reservation_rows = self._filter_scope(self.store.get_table("stock_reservations"), plant_id, ctx)
        po_rows = self._filter_scope(self.store.get_table("purchase_orders"), plant_id, ctx)
        grn_line_rows = self._filter_scope(self.store.get_table("grn_lines"), plant_id, ctx)
        order_rows = self._filter_scope(self.store.get_table("customer_orders"), plant_id, ctx)
        shipment_rows = self._filter_scope(self.store.get_table("shipments"), plant_id, ctx)
        cycle_count_rows = self._filter_scope(self.store.get_table("cycle_counts"), plant_id, ctx)
        budget_rows = self._filter_scope(self.store.get_table("financial_budgets"), plant_id, ctx)

        # 1a. Physical inventory stock vs movement ledger by (plant_id, material_id, location_id)
        # Physical buckets = on_hand + qc_hold + blocked + damaged_rejected (excludes in_transit).
        # Bucket-neutral internal reclassifications (QMS_RELEASE_TO_USABLE) and in_transit-only
        # movements (transfer_cancel_out) contribute 0 to net physical stock.
        physical_inflow_types = {
            "opening",
            "receipt",
            "grn_receipt_usable",
            "grn_receipt_quarantine",
            "grn_receipt_rejected",
            "transfer_in",
            "transfer_damaged",
            "transfer_cancel_return",
        }
        physical_outflow_types = {"issue", "transfer_out"}
        physical_neutral_types = {"qms_release_to_usable", "transfer_cancel_out"}

        stock_by_key: Dict[Tuple[str, str, str], float] = {}
        for s in stock_rows:
            key = (str(s.get("plant_id") or ""), str(s.get("material_id") or ""), str(s.get("location_id") or ""))
            physical = (
                _num(s.get("on_hand"))
                + _num(s.get("qc_hold"))
                + _num(s.get("blocked"))
                + _num(s.get("damaged_rejected"))
            )
            stock_by_key[key] = stock_by_key.get(key, 0.0) + physical

        ledger_by_key: Dict[Tuple[str, str, str], float] = {}
        unsupported_by_key: Dict[Tuple[str, str, str], List[str]] = {}
        for m in movement_rows:
            key = (str(m.get("plant_id") or ""), str(m.get("material_id") or ""), str(m.get("location_id") or ""))
            mtype = str(m.get("movement_type") or "").strip().lower()
            qty = _num(m.get("quantity"))
            if mtype in physical_inflow_types:
                delta = abs(qty)
            elif mtype in physical_outflow_types:
                delta = -abs(qty)
            elif mtype == "adjustment":
                delta = qty
            elif mtype in physical_neutral_types:
                delta = 0.0
            else:
                unsupported_by_key.setdefault(key, []).append(mtype or "unknown")
                continue
            ledger_by_key[key] = ledger_by_key.get(key, 0.0) + delta

        all_inv_keys = sorted(set(stock_by_key.keys()) | set(ledger_by_key.keys()) | set(unsupported_by_key.keys()))
        inv_variances: List[Dict[str, Any]] = []
        inv_unverifiable: List[Dict[str, Any]] = []
        inv_reconciled = 0
        for key in all_inv_keys:
            sqty = stock_by_key.get(key, 0.0)
            lqty = ledger_by_key.get(key, 0.0)
            diff = round(sqty - lqty, 4)
            if key in unsupported_by_key:
                inv_unverifiable.append(
                    {
                        "plantId": key[0],
                        "materialId": key[1],
                        "locationId": key[2],
                        "status": "unverifiable",
                        "stockQty": round(sqty, 4),
                        "ledgerNetQty": round(lqty, 4),
                        "unsupportedMovementTypes": sorted(set(unsupported_by_key[key])),
                    }
                )
            elif abs(diff) > 1e-3:
                inv_variances.append(
                    {
                        "plantId": key[0],
                        "materialId": key[1],
                        "locationId": key[2],
                        "status": "variance",
                        "stockQty": round(sqty, 4),
                        "ledgerNetQty": round(lqty, 4),
                        "varianceQty": diff,
                    }
                )
            else:
                inv_reconciled += 1

        # 1b. Separate in_transit reconciliation: inventory_stock.in_transit vs active transfer_proposals
        # Recipient in_transit increases on dispatch_transfer and decreases on receive_transfer / cancel_transfer.
        in_transit_stock_by_pm: Dict[Tuple[str, str], float] = {}
        for s in stock_rows:
            pm = (str(s.get("plant_id") or ""), str(s.get("material_id") or ""))
            in_transit_stock_by_pm[pm] = in_transit_stock_by_pm.get(pm, 0.0) + _num(s.get("in_transit"))

        received_by_transfer: Dict[str, float] = {}
        for m in movement_rows:
            mtype = str(m.get("movement_type") or "").strip().lower()
            ref = str(m.get("reference") or "")
            if ref and mtype in ("transfer_in", "transfer_damaged"):
                received_by_transfer[ref] = received_by_transfer.get(ref, 0.0) + abs(_num(m.get("quantity")))

        expected_in_transit_by_pm: Dict[Tuple[str, str], float] = {}
        for tr in transfer_rows:
            tr_status = str(tr.get("status") or "").strip().lower()
            if tr_status not in ("in_transit", "partially_received"):
                continue
            to_plant = str(tr.get("to_plant") or "")
            if plant_id and to_plant != plant_id:
                continue
            mat_id = str(tr.get("material_id") or "")
            dispatched = _num(tr.get("quantity"))
            received = received_by_transfer.get(tr["transfer_id"], 0.0)
            outstanding = max(0.0, dispatched - received)
            pm = (to_plant, mat_id)
            expected_in_transit_by_pm[pm] = expected_in_transit_by_pm.get(pm, 0.0) + outstanding

        in_transit_reconciled = 0
        in_transit_variances: List[Dict[str, Any]] = []
        in_transit_unverifiable: List[Dict[str, Any]] = []
        for pm in sorted(set(in_transit_stock_by_pm.keys()) | set(expected_in_transit_by_pm.keys())):
            s_it = in_transit_stock_by_pm.get(pm, 0.0)
            e_it = expected_in_transit_by_pm.get(pm, 0.0)
            diff = round(s_it - e_it, 4)
            if abs(diff) <= 1e-3:
                in_transit_reconciled += 1
            elif e_it <= 1e-6 and s_it > 1e-3:
                # Seeded baseline in_transit with no active transfer_proposals record
                in_transit_unverifiable.append(
                    {
                        "plantId": pm[0],
                        "materialId": pm[1],
                        "status": "unverifiable",
                        "stockInTransitQty": round(s_it, 4),
                        "expectedTransferInTransitQty": 0.0,
                        "reason": "Stock in_transit present without active transfer_proposals record",
                    }
                )
            else:
                in_transit_variances.append(
                    {
                        "plantId": pm[0],
                        "materialId": pm[1],
                        "status": "variance",
                        "stockInTransitQty": round(s_it, 4),
                        "expectedTransferInTransitQty": round(e_it, 4),
                        "varianceQty": diff,
                    }
                )

        # 2. Stock reservations vs inventory_stock.reserved
        # Only active "hard" reservations consume inventory_stock.reserved.
        # "soft" reservations are planning commitments and are reported separately.
        hard_res_sum_by_stock: Dict[str, float] = {}
        soft_res_sum_by_stock: Dict[str, float] = {}
        soft_res_count = 0
        total_hard_reserved_qty = 0.0
        total_soft_reserved_qty = 0.0
        for r in reservation_rows:
            if str(r.get("status") or "").strip().lower() in ("cancelled", "released"):
                continue
            sid = str(r.get("stock_id") or "")
            qty = _num(r.get("quantity"))
            rtype = str(r.get("reservation_type") or "").strip().lower()
            if rtype == "hard":
                total_hard_reserved_qty += qty
                if sid:
                    hard_res_sum_by_stock[sid] = hard_res_sum_by_stock.get(sid, 0.0) + qty
            else:
                soft_res_count += 1
                total_soft_reserved_qty += qty
                if sid:
                    soft_res_sum_by_stock[sid] = soft_res_sum_by_stock.get(sid, 0.0) + qty

        stock_by_id = {str(s.get("stock_id") or ""): s for s in stock_rows if s.get("stock_id")}
        res_mismatches: List[Dict[str, Any]] = []
        res_matched = 0
        for sid in sorted(set(stock_by_id.keys()) | set(hard_res_sum_by_stock.keys())):
            srow = stock_by_id.get(sid)
            s_reserved = _num(srow.get("reserved")) if srow else 0.0
            r_sum = hard_res_sum_by_stock.get(sid, 0.0)
            diff = round(s_reserved - r_sum, 4)
            if abs(diff) > 1e-3:
                res_mismatches.append(
                    {
                        "stockId": sid,
                        "plantId": str(srow.get("plant_id") or "") if srow else "",
                        "materialId": str(srow.get("material_id") or "") if srow else "",
                        "stockReservedQty": round(s_reserved, 4),
                        "reservationsSumQty": round(r_sum, 4),
                        "hardReservationsSumQty": round(r_sum, 4),
                        "softReservationsSumQty": round(soft_res_sum_by_stock.get(sid, 0.0), 4),
                        "varianceQty": diff,
                    }
                )
            else:
                res_matched += 1

        # 3. Inbound PO lines vs GRN lines (received, accepted, rejected, quarantined, outstanding, over-received)
        grn_agg_by_pol: Dict[str, Dict[str, float]] = {}
        for gl in grn_line_rows:
            pol_id = str(gl.get("po_line_id") or "")
            if not pol_id:
                continue
            agg = grn_agg_by_pol.setdefault(
                pol_id, {"received": 0.0, "accepted": 0.0, "rejected": 0.0, "quarantined": 0.0}
            )
            r_qty = _num(gl.get("qty_received"))
            a_qty = _num(gl.get("qty_accepted"))
            rej_qty = _num(gl.get("qty_rejected"))
            q_qty = max(0.0, r_qty - a_qty - rej_qty)
            agg["received"] += r_qty
            agg["accepted"] += a_qty
            agg["rejected"] += rej_qty
            agg["quarantined"] += q_qty

        total_po_lines = 0
        fully_received_lines = 0
        fully_accepted_lines = 0
        open_po_lines = 0
        total_ordered_qty = 0.0
        total_received_qty = 0.0
        total_accepted_qty = 0.0
        total_rejected_qty = 0.0
        total_quarantined_qty = 0.0
        total_outstanding_qty = 0.0
        total_over_received_qty = 0.0
        over_received: List[Dict[str, Any]] = []
        po_line_details: List[Dict[str, Any]] = []

        for po in po_rows:
            if str(po.get("status") or "").lower() in ("cancelled", "rejected"):
                continue
            for pol in self.store.po_lines_by_po_id.get(po["po_id"], []):
                total_po_lines += 1
                ordered = _num(pol.get("quantity"))
                agg = grn_agg_by_pol.get(
                    pol["po_line_id"], {"received": 0.0, "accepted": 0.0, "rejected": 0.0, "quarantined": 0.0}
                )
                received = agg["received"]
                accepted = agg["accepted"]
                rejected = agg["rejected"]
                quarantined = agg["quarantined"]
                outstanding = max(0.0, ordered - received)
                over_recv = max(0.0, received - ordered)

                total_ordered_qty += ordered
                total_received_qty += received
                total_accepted_qty += accepted
                total_rejected_qty += rejected
                total_quarantined_qty += quarantined
                total_outstanding_qty += outstanding
                total_over_received_qty += over_recv

                if accepted >= ordered - 1e-3:
                    fully_accepted_lines += 1
                if over_recv > 1e-3:
                    over_received.append(
                        {
                            "poId": po["po_id"],
                            "poLineId": pol["po_line_id"],
                            "materialId": pol.get("material_id", ""),
                            "orderedQty": round(ordered, 4),
                            "receivedQty": round(received, 4),
                            "acceptedQty": round(accepted, 4),
                            "rejectedQty": round(rejected, 4),
                            "quarantinedQty": round(quarantined, 4),
                            "overReceivedQty": round(over_recv, 4),
                            "varianceQty": round(over_recv, 4),
                        }
                    )
                elif received >= ordered - 1e-3:
                    fully_received_lines += 1
                else:
                    open_po_lines += 1

                if received > 0 or outstanding > 0:
                    po_line_details.append(
                        {
                            "poId": po["po_id"],
                            "poLineId": pol["po_line_id"],
                            "materialId": pol.get("material_id", ""),
                            "orderedQty": round(ordered, 4),
                            "receivedQty": round(received, 4),
                            "acceptedQty": round(accepted, 4),
                            "rejectedQty": round(rejected, 4),
                            "quarantinedQty": round(quarantined, 4),
                            "outstandingQty": round(outstanding, 4),
                            "overReceivedQty": round(over_recv, 4),
                        }
                    )

        # 4. Outbound Order -> Shipment -> POD
        shipped_by_item: Dict[str, float] = {}
        delivered_by_item: Dict[str, float] = {}
        shipment_count_by_order: Dict[str, int] = {}
        verified_pod_shipment_count_by_order: Dict[str, int] = {}
        cancelled_shipments_count = 0
        rejected_shipments_count = 0
        delivered_without_verified_pod: List[str] = []
        disputed_pods: List[Dict[str, Any]] = []

        for shp in shipment_rows:
            shp_status = str(shp.get("status") or "").lower()
            if shp_status == "cancelled":
                cancelled_shipments_count += 1
                continue
            if shp_status == "rejected":
                rejected_shipments_count += 1
                continue
            if shp_status == "failed_delivery":
                continue

            oid = str(shp.get("order_id") or "")
            if oid:
                shipment_count_by_order[oid] = shipment_count_by_order.get(oid, 0) + 1

            pod = self.store.pod_by_shipment_id.get(shp["shipment_id"])
            has_verified_pod = bool(pod and pod.get("discrepancy_status") == "none")
            if shp_status == "delivered" and not has_verified_pod:
                delivered_without_verified_pod.append(shp["shipment_id"])
            if pod and pod.get("discrepancy_status") != "none":
                disputed_pods.append(
                    {
                        "podId": pod["pod_id"],
                        "shipmentId": shp["shipment_id"],
                        "discrepancyStatus": pod.get("discrepancy_status", ""),
                    }
                )
            if shp_status == "delivered" and has_verified_pod and oid:
                verified_pod_shipment_count_by_order[oid] = verified_pod_shipment_count_by_order.get(oid, 0) + 1

            for pkg in self.store.packages_by_shipment_id.get(shp["shipment_id"], []):
                iid = str(pkg.get("order_item_id") or "")
                qty = _num(pkg.get("quantity"))
                if iid:
                    shipped_by_item[iid] = shipped_by_item.get(iid, 0.0) + qty
                    if shp_status == "delivered" and has_verified_pod:
                        delivered_by_item[iid] = delivered_by_item.get(iid, 0.0) + qty

        over_shipped: List[Dict[str, Any]] = []
        under_shipped: List[Dict[str, Any]] = []
        fully_shipped_items = 0
        partially_shipped_items = 0
        partial_deliveries_count = 0

        for ord_row in order_rows:
            if str(ord_row.get("status") or "").lower() in ("cancelled", "declined"):
                continue
            for it in self.store.order_items_by_order_id.get(ord_row["order_id"], []):
                ordered = _num(it.get("quantity"))
                shipped = shipped_by_item.get(it["item_id"], 0.0)
                delivered = delivered_by_item.get(it["item_id"], 0.0)
                if 1e-3 < delivered < ordered - 1e-3:
                    partial_deliveries_count += 1
                if shipped > ordered + 1e-3:
                    over_shipped.append(
                        {
                            "orderId": ord_row["order_id"],
                            "orderItemId": it["item_id"],
                            "productId": it.get("product_id", ""),
                            "orderedQty": round(ordered, 4),
                            "shippedQty": round(shipped, 4),
                            "deliveredQty": round(delivered, 4),
                            "varianceQty": round(shipped - ordered, 4),
                        }
                    )
                elif shipped < ordered - 1e-3:
                    if shipped > 1e-3:
                        partially_shipped_items += 1
                    under_shipped.append(
                        {
                            "orderId": ord_row["order_id"],
                            "orderItemId": it["item_id"],
                            "productId": it.get("product_id", ""),
                            "orderedQty": round(ordered, 4),
                            "shippedQty": round(shipped, 4),
                            "deliveredQty": round(delivered, 4),
                            "shortQty": round(ordered - shipped, 4),
                        }
                    )
                else:
                    fully_shipped_items += 1

        # 5. Cycle counts & budgets
        unadjusted_cc = [
            {
                "countId": c["count_id"],
                "materialId": c.get("material_id", ""),
                "locationId": c.get("location_id", ""),
                "varianceQty": _num(c.get("variance_qty")),
            }
            for c in cycle_count_rows
            if abs(_num(c.get("variance_qty"))) > 1e-6 and not str(c.get("adjustment_movement_id") or "").strip()
        ]
        budget_mismatches = [
            {
                "budgetId": b["budget_id"],
                "department": b.get("department", ""),
                "amount": _num(b.get("amount")),
                "spent": _num(b.get("spent")),
                "balance": _num(b.get("balance")),
                "expectedBalance": round(_num(b.get("amount")) - _num(b.get("spent")), 2),
            }
            for b in budget_rows
            if abs((_num(b.get("amount")) - _num(b.get("spent"))) - _num(b.get("balance"))) > 0.01
        ]

        healthy = (
            len(inv_variances) == 0
            and len(inv_unverifiable) == 0
            and len(in_transit_variances) == 0
            and len(in_transit_unverifiable) == 0
            and len(res_mismatches) == 0
            and len(over_received) == 0
            and len(over_shipped) == 0
            and len(delivered_without_verified_pod) == 0
            and len(budget_mismatches) == 0
        )

        return {
            "plantId": plant_id or "ALL",
            "generatedAt": self._now_str(),
            "healthy": healthy,
            "summary": {
                "inventoryLedgerReconciled": inv_reconciled,
                "inventoryLedgerVariances": len(inv_variances),
                "inventoryLedgerUnverifiable": len(inv_unverifiable),
                "inTransitReconciled": in_transit_reconciled,
                "inTransitVariances": len(in_transit_variances),
                "inTransitUnverifiable": len(in_transit_unverifiable),
                "reservationMismatches": len(res_mismatches),
                "poOverReceivedLines": len(over_received),
                "orderOverShippedItems": len(over_shipped),
                "orderUnderShippedItems": len(under_shipped),
                "orderFullyShippedItems": fully_shipped_items,
                "orderPartiallyShippedItems": partially_shipped_items,
                "partialDeliveriesCount": partial_deliveries_count,
                "cancelledShipmentsCount": cancelled_shipments_count,
                "rejectedShipmentsCount": rejected_shipments_count,
                "deliveredWithoutVerifiedPod": len(delivered_without_verified_pod),
                "disputedPods": len(disputed_pods),
                "unadjustedCycleCounts": len(unadjusted_cc),
                "budgetBalanceMismatches": len(budget_mismatches),
            },
            "inventoryLedger": {
                "reconciledCount": inv_reconciled,
                "matchedCount": inv_reconciled,
                "varianceCount": len(inv_variances),
                "unverifiableCount": len(inv_unverifiable),
                "variances": inv_variances[:100],
                "unverifiable": inv_unverifiable[:100],
            },
            "inTransit": {
                "reconciledCount": in_transit_reconciled,
                "varianceCount": len(in_transit_variances),
                "unverifiableCount": len(in_transit_unverifiable),
                "totalStockInTransitQty": round(sum(in_transit_stock_by_pm.values()), 4),
                "totalExpectedTransferInTransitQty": round(sum(expected_in_transit_by_pm.values()), 4),
                "variances": in_transit_variances[:100],
                "unverifiable": in_transit_unverifiable[:100],
            },
            "reservations": {
                "matchedCount": res_matched,
                "mismatchCount": len(res_mismatches),
                "totalHardReservedQty": round(total_hard_reserved_qty, 4),
                "totalSoftReservedQty": round(total_soft_reserved_qty, 4),
                "softReservationCount": soft_res_count,
                "mismatches": res_mismatches[:100],
            },
            "inboundPoGrn": {
                "totalPoLines": total_po_lines,
                "fullyReceivedLines": fully_received_lines,
                "fullyAcceptedLines": fully_accepted_lines,
                "openLines": open_po_lines,
                "overReceivedCount": len(over_received),
                "totals": {
                    "orderedQty": round(total_ordered_qty, 4),
                    "receivedQty": round(total_received_qty, 4),
                    "acceptedQty": round(total_accepted_qty, 4),
                    "rejectedQty": round(total_rejected_qty, 4),
                    "quarantinedQty": round(total_quarantined_qty, 4),
                    "outstandingQty": round(total_outstanding_qty, 4),
                    "overReceivedQty": round(total_over_received_qty, 4),
                },
                "overReceived": over_received[:100],
                "lines": po_line_details[:100],
            },
            "outboundOrderShipment": {
                "overShippedCount": len(over_shipped),
                "underShippedCount": len(under_shipped),
                "fullyShippedItemsCount": fully_shipped_items,
                "partiallyShippedItemsCount": partially_shipped_items,
                "partialDeliveriesCount": partial_deliveries_count,
                "cancelledShipmentsCount": cancelled_shipments_count,
                "rejectedShipmentsCount": rejected_shipments_count,
                "overShipped": over_shipped[:100],
                "underShipped": under_shipped[:100],
                "deliveredWithoutVerifiedPod": delivered_without_verified_pod[:100],
                "disputedPodsCount": len(disputed_pods),
                "disputedPods": disputed_pods[:100],
            },
            "cycleCountsAndBudgets": {
                "unadjustedCycleCountCount": len(unadjusted_cc),
                "unadjustedCycleCounts": unadjusted_cc[:100],
                "budgetBalanceMismatchCount": len(budget_mismatches),
                "budgetBalanceMismatches": budget_mismatches[:100],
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
        idempotency_key = payload.get("idempotencyKey")
        lock_key = f"order-create:{ctx.tenant_id}:{ctx.user_id}:{idempotency_key or plant_id}"
        with self._distributed_lock(
            [lock_key],
            refresh_tables=["customer_orders", "customer_order_items", "workflows", "workflow_tasks", "workflow_events"],
        ):
            return self._create_order_locked(payload, ctx)

    def _create_order_locked(self, payload: Dict[str, Any], ctx: RequestContext) -> Dict[str, Any]:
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
        order_type = str(payload.get("orderType") or ("confirmed" if customer_po_no and payload.get("confirmImmediate") else "received")).lower()
        initial_status = (
            order_type
            if order_type in ("enquiry", "quotation_sent", "po_issued", "confirmed", "received")
            else "received"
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
            active_bom = self._resolve_active_bom(product_id, ctx.tenant_id, plant_id, requested_date)
            item_row: CsvRow = {
                "item_id": f"ITM-MAN-{next_num}",
                "order_id": order_id,
                "product_id": product_id,
                "quantity": str(quantity),
                "unit_price": str(unit_price),
                "uom": "PC",
                "line_status": "open",
                "bom_id": active_bom["bom_id"],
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

    def _resolve_active_bom(
        self,
        product_id: str,
        tenant_id: str,
        plant_id: str,
        reference_date: str,
    ) -> CsvRow:
        candidates = [
            b for b in self.store.boms_by_product_id.get(product_id, [])
            if b.get("tenant_id") == tenant_id
            and (not b.get("plant_id") or b.get("plant_id") == plant_id)
            and str(b.get("is_active") or "").strip().lower() == "true"
        ]
        ref_day = (reference_date or self._now_str()[:10])[:10]
        date_valid: List[CsvRow] = []
        for b in candidates:
            v_from = (b.get("valid_from") or "")[:10]
            v_to = (b.get("valid_to") or "")[:10]
            if v_from and ref_day < v_from:
                continue
            if v_to and ref_day > v_to:
                continue
            date_valid.append(b)
        if not date_valid:
            raise HttpError(
                409,
                "NO_ACTIVE_BOM",
                f'No active date-valid BOM found for product "{product_id}" on {ref_day}.',
            )
        return date_valid[-1]

    def _material_availability_with_overlap(
        self,
        tenant_id: str,
        plant_id: str,
        material_id: str,
        exclude_order_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        stock_rows = [
            r for r in self.store.get_table("inventory_stock")
            if r.get("tenant_id") == tenant_id
            and r.get("plant_id") == plant_id
            and r.get("material_id") == material_id
        ]
        stock_ids = {r["stock_id"] for r in stock_rows if r.get("stock_id")}
        on_hand = sum(_num(r.get("on_hand")) for r in stock_rows)
        allocated = sum(_num(r.get("allocated")) for r in stock_rows)
        reserved = sum(_num(r.get("reserved")) for r in stock_rows)
        blocked = sum(_num(r.get("blocked")) for r in stock_rows)
        qc_hold = sum(_num(r.get("qc_hold")) for r in stock_rows)
        damaged = sum(_num(r.get("damaged_rejected")) for r in stock_rows)

        today = self._now_str()[:10]
        own_reserved = 0.0
        other_hard_resv = 0.0
        for rsv in self.store.get_table("stock_reservations"):
            if rsv.get("tenant_id") != tenant_id or rsv.get("stock_id") not in stock_ids:
                continue
            exp = (rsv.get("expires_at") or "")[:10]
            if exp and exp < today:
                continue
            q = _num(rsv.get("quantity"))
            if exclude_order_id and rsv.get("order_id") == exclude_order_id:
                own_reserved += q
            elif (rsv.get("reservation_type") or "").lower() == "hard":
                other_hard_resv += q

        # Prevent double-deduction of overlapping allocated+reserved and this order's existing reservation
        overlap = min(allocated, reserved, other_hard_resv) + min(reserved, own_reserved)
        pol = self.store.get_material_policy(tenant_id, plant_id, material_id)
        safety_stock = _num(pol.get("safety_stock")) if pol else 0.0

        buckets = InventoryBucketsInput(
            gross_physical_on_hand=on_hand,
            allocated=allocated,
            reserved=reserved,
            overlapping_alloc_reserved=overlap,
            blocked=blocked,
            quality_held=qc_hold,
            damaged_or_rejected=damaged,
            safety_stock=safety_stock,
        )
        net_available = calculate_current_net_available(
            buckets,
            AvailabilityPolicyOptions(deduct_safety_stock=True, is_pre_cleaned_source=False),
        )
        return {
            "netAvailable": net_available,
            "freelyAvailable": max(0.0, net_available),
            "stockRows": stock_rows,
        }

    def _eligible_inbound_supply(
        self,
        tenant_id: str,
        plant_id: str,
        material_id: str,
        requested_date: str,
    ) -> Dict[str, Any]:
        req_day = (requested_date or self._now_str()[:10])[:10]
        received_by_po_line: Dict[str, float] = {}
        for gl in self.store.get_table("grn_lines"):
            if gl.get("tenant_id") == tenant_id and gl.get("po_line_id"):
                pid = gl["po_line_id"]
                received_by_po_line[pid] = received_by_po_line.get(pid, 0.0) + _num(gl.get("qty_received"))

        asn_by_po: Dict[str, str] = {}
        for a in self.store.get_table("asns"):
            if a.get("tenant_id") == tenant_id and a.get("po_id") and a.get("eta"):
                po_k = a["po_id"]
                eta = a["eta"][:10]
                if po_k not in asn_by_po or eta < asn_by_po[po_k]:
                    asn_by_po[po_k] = eta

        lots: List[Tuple[str, float, str]] = []
        for pl in self.store.get_table("purchase_order_lines"):
            if pl.get("tenant_id") != tenant_id or pl.get("plant_id") != plant_id:
                continue
            if pl.get("material_id") != material_id:
                continue
            po = self.store.po_by_id.get(pl.get("po_id", ""))
            if not po or po.get("status") not in ("approved", "sent", "partially_received", "open", "confirmed"):
                continue
            open_qty = max(0.0, _num(pl.get("quantity")) - received_by_po_line.get(pl["po_line_id"], 0.0))
            if open_qty <= 0:
                continue
            eta = asn_by_po.get(po["po_id"]) or (pl.get("promised_date") or "")[:10] or req_day
            lots.append((eta, open_qty, po["po_id"]))

        lots.sort(key=lambda x: x[0])
        on_time_qty = sum(q for eta, q, _ in lots if eta <= req_day)
        late_lots = [(eta, q, po_id) for eta, q, po_id in lots if eta > req_day]
        return {
            "onTimeQty": on_time_qty,
            "lateQty": sum(q for _, q, _ in late_lots),
            "lots": lots,
            "lateLots": late_lots,
        }

    def _check_production_capacity(
        self,
        tenant_id: str,
        plant_id: str,
        required_units: float,
        requested_date: str,
        start_date: str,
    ) -> Dict[str, Any]:
        req_day = (requested_date or self._now_str()[:10])[:10]
        start_day = (start_date or self._now_str()[:10])[:10]
        rows = [
            c for c in self.store.get_table("capacity_calendar")
            if c.get("tenant_id") == tenant_id
            and c.get("plant_id") == plant_id
            and start_day <= (c.get("cal_date") or "")[:10] <= req_day
        ]
        if not rows:
            return {"capacityOk": True, "availableCapacityUnits": required_units, "capacityDeficit": 0.0}
        remaining = sum(max(0.0, _num(c.get("available_units")) - _num(c.get("planned_units"))) for c in rows)
        deficit = max(0.0, required_units - remaining)
        return {
            "capacityOk": deficit <= 1e-6,
            "availableCapacityUnits": remaining,
            "capacityDeficit": deficit,
        }

    def evaluate_order_feasibility(self, order_id: str, ctx: RequestContext) -> Dict[str, Any]:
        order = self.store.orders_by_id.get(order_id)
        if not order:
            raise HttpError(404, "ORDER_NOT_FOUND", f"Order {order_id} not found.")
        assert_entity_scope(ctx, order, f"Order {order_id}")

        plant_id = str(order.get("plant_id") or ctx.plant_id or "P01")
        requested_date = (order.get("requested_date") or self._now_str()[:10])[:10]
        raw_items = self.store.order_items_by_order_id.get(order_id, [])
        if not raw_items:
            raise HttpError(400, "ORDER_HAS_NO_ITEMS", f"Order {order_id} has no line items.")

        req_by_material: Dict[str, float] = {}
        bom_refs: List[str] = []
        total_order_units = 0.0

        for it in raw_items:
            qty = _num(it.get("quantity"))
            total_order_units += qty
            product_id = str(it.get("product_id") or "")
            bom_id = str(it.get("bom_id") or "")
            bom = self.store.boms_by_id.get(bom_id) if bom_id else None
            if (
                not bom
                or bom.get("tenant_id") != ctx.tenant_id
                or str(bom.get("is_active") or "").strip().lower() != "true"
            ):
                bom = self._resolve_active_bom(product_id, ctx.tenant_id, plant_id, requested_date)
                bom_id = bom["bom_id"]
            if bom_id not in bom_refs:
                bom_refs.append(bom_id)
            for bi in self.store.bom_items_by_bom_id.get(bom_id, []):
                mat_id = str(bi.get("material_id") or "")
                if not mat_id:
                    continue
                base_qty = _num(bi.get("quantity") or bi.get("quantity_per_unit") or bi.get("qty_per_unit"), 1.0)
                scrap = max(0.0, _num(bi.get("scrap_factor"), 0.0))
                req_by_material[mat_id] = req_by_material.get(mat_id, 0.0) + (qty * base_qty * (1.0 + scrap))

        material_checks: List[Dict[str, Any]] = []
        shortage_items: List[Dict[str, Any]] = []
        reservations_needed: List[Tuple[str, str, float]] = []
        latest_supply_date = requested_date

        for mat_id, req_qty in req_by_material.items():
            avail = self._material_availability_with_overlap(ctx.tenant_id, plant_id, mat_id, exclude_order_id=order_id)
            freely_avail = avail["freelyAvailable"]
            uncovered = max(0.0, req_qty - freely_avail)
            inbound = self._eligible_inbound_supply(ctx.tenant_id, plant_id, mat_id, requested_date) if uncovered > 0 else {
                "onTimeQty": 0.0, "lateQty": 0.0, "lots": [], "lateLots": []
            }
            on_time_cov = min(uncovered, inbound["onTimeQty"])
            shortage_qty = max(0.0, uncovered - on_time_cov)

            earliest_late_date = None
            if shortage_qty > 0 and inbound["lateQty"] >= shortage_qty:
                rem = shortage_qty
                for eta, lq, _ in inbound["lateLots"]:
                    rem -= lq
                    if rem <= 1e-6:
                        earliest_late_date = eta
                        if eta > latest_supply_date:
                            latest_supply_date = eta
                        break

            if freely_avail > 0 and avail["stockRows"]:
                reservations_needed.append((avail["stockRows"][0]["stock_id"], mat_id, min(req_qty, freely_avail)))

            check_entry = {
                "materialId": mat_id,
                "requiredQty": round(req_qty, 4),
                "freelyAvailable": round(freely_avail, 4),
                "netAvailable": round(avail["netAvailable"], 4),
                "inboundOnTimeQty": round(on_time_cov, 4),
                "shortageQty": round(shortage_qty, 4),
                "earliestLateEta": earliest_late_date,
            }
            material_checks.append(check_entry)
            if shortage_qty > 0:
                shortage_items.append(check_entry)

        cap = self._check_production_capacity(
            ctx.tenant_id,
            plant_id,
            total_order_units,
            requested_date,
            (order.get("created_at") or self._now_str())[:10],
        )
        stock_ok = len(shortage_items) == 0
        capacity_ok = cap["capacityOk"]
        if stock_ok and capacity_ok:
            verdict = "feasible"
        elif not stock_ok:
            verdict = "shortage"
        else:
            verdict = "constrained"

        replenishment_options: List[Dict[str, Any]] = []
        for si in shortage_items:
            replenishment_options.append(
                {
                    "action": "CREATE_RFQ",
                    "materialId": si["materialId"],
                    "quantity": round(si["shortageQty"], 4),
                    "plantId": plant_id,
                }
            )
            if si["earliestLateEta"]:
                replenishment_options.append(
                    {
                        "action": "ACCEPT_LATE_PROMISE",
                        "materialId": si["materialId"],
                        "promisedDate": si["earliestLateEta"],
                    }
                )

        return {
            "orderId": order_id,
            "plantId": plant_id,
            "requestedDate": requested_date,
            "promisedDate": requested_date if verdict == "feasible" else latest_supply_date,
            "verdict": verdict,
            "stockOk": stock_ok,
            "capacityOk": capacity_ok,
            "totalOrderUnits": total_order_units,
            "availableCapacityUnits": round(cap["availableCapacityUnits"], 4),
            "capacityDeficit": round(cap["capacityDeficit"], 4),
            "bomRefs": bom_refs,
            "materials": material_checks,
            "shortages": shortage_items,
            "reservationsNeeded": reservations_needed,
            "replenishmentOptions": replenishment_options,
        }

    def validate_order(self, order_id: str, ctx: RequestContext) -> Dict[str, Any]:
        with self._distributed_lock(
            [f"order:{ctx.tenant_id}:{order_id}", f"stock-tenant:{ctx.tenant_id}"],
            refresh_tables=[
                "customer_orders",
                "customer_order_items",
                "finance_checks",
                "inventory_stock",
                "stock_reservations",
                "order_fulfilment_schedules",
                "order_status_history",
                "feasibility_plans",
                "plan_steps",
                "promise_checks",
                "approval_requests",
                "approval_steps",
                "doa_policies",
                "workflows",
                "workflow_tasks",
                "workflow_events",
                "production_work_orders",
            ],
            row_locks=[("customer_orders", order_id)],
        ):
            order = self.store.orders_by_id.get(order_id)
            if not order:
                raise HttpError(404, "ORDER_NOT_FOUND", f"Order {order_id} not found.")
            assert_entity_scope(ctx, order, f"Order {order_id}")

            eval_res = self.evaluate_order_feasibility(order_id, ctx)
            now = self._now_str()
            plant_id = eval_res["plantId"]
            verdict = eval_res["verdict"]
            workflows = self.store.workflows_by_order_id.get(order_id, [])
            wf_id = workflows[0]["workflow_id"] if workflows else f"WF-{order_id}"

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
                        "plant_id": plant_id,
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

                plan_id = f"PLAN-{self._next_seq_number('feasibility_plans', 'plan_id', 'PLAN-'):06d}"
                plan_row: CsvRow = {
                    "plan_id": plan_id,
                    "workflow_id": wf_id,
                    "order_id": order_id,
                    "total_qty": self._fmt_qty(eval_res["totalOrderUnits"]),
                    "verdict": verdict,
                    "delivery_date": eval_res["promisedDate"],
                    "deadline_date": eval_res["requestedDate"],
                    "buffer_days": "0",
                    "biggest_risk": (
                        f"Material shortage ({len(eval_res['shortages'])} components)"
                        if not eval_res["stockOk"]
                        else ("Production capacity deficit" if not eval_res["capacityOk"] else "None")
                    ),
                    "run_id": "ORDER-VALIDATE",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": plant_id,
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("feasibility_plans", plan_row, None)

                check_id = f"PRC-{self._next_seq_number('promise_checks', 'check_id', 'PRC-'):06d}"
                risks_payload = eval_res["replenishmentOptions"]
                if not eval_res["capacityOk"]:
                    risks_payload = risks_payload + [
                        {"action": "CAPACITY_CONSTRAINED", "deficitUnits": eval_res["capacityDeficit"]}
                    ]
                prc_row: CsvRow = {
                    "check_id": check_id,
                    "order_id": order_id,
                    "workflow_id": wf_id,
                    "plan_id": plan_id,
                    "stock_ok": "True" if eval_res["stockOk"] else "False",
                    "capacity_ok": "True" if eval_res["capacityOk"] else "False",
                    "promised_date": eval_res["promisedDate"],
                    "risks": json.dumps(risks_payload),
                    "confidence": "0.95" if verdict == "feasible" else "0.45",
                    "run_id": "ORDER-VALIDATE",
                    "bom_refs": json.dumps(eval_res["bomRefs"]),
                    "tenant_id": ctx.tenant_id,
                    "plant_id": plant_id,
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("promise_checks", prc_row, None)

                new_alerts: List[CsvRow] = []
                new_impacts: List[CsvRow] = []

                if verdict == "feasible":
                    existing_resv_stocks = {
                        r.get("stock_id")
                        for r in self.store.get_table("stock_reservations")
                        if r.get("order_id") == order_id and r.get("tenant_id") == ctx.tenant_id
                    }
                    rsv_seq = self._next_seq_number("stock_reservations", "reservation_id", "RSV-")
                    rsv_idx = 0
                    for stock_id, _mat_id, resv_qty in eval_res["reservationsNeeded"]:
                        if stock_id in existing_resv_stocks or resv_qty <= 0:
                            continue
                        rsv_id = f"RSV-{rsv_seq + rsv_idx:06d}"
                        tx.upsert(
                            "stock_reservations",
                            {
                                "reservation_id": rsv_id,
                                "order_id": order_id,
                                "stock_id": stock_id,
                                "quantity": self._fmt_qty(resv_qty),
                                "expires_at": f"{eval_res['requestedDate']} 23:59:00",
                                "order_item_id": "",
                                "bom_id": eval_res["bomRefs"][0] if eval_res["bomRefs"] else "",
                                "reservation_type": "soft",
                                "tenant_id": ctx.tenant_id,
                                "plant_id": plant_id,
                                "created_at": now,
                                "updated_at": now,
                            },
                            None,
                        )
                        rsv_idx += 1
                    next_status = "confirmed" if order.get("status") in ("received", "draft", "enquiry", "quotation_sent", "po_issued") else order.get("status", "")
                    next_promised = order.get("promised_date") or eval_res["promisedDate"]
                else:
                    alr_seq = self._next_seq_number("shortage_alerts", "alert_id", "ALR-")
                    imp_seq = self._next_seq_number("shortage_impacts", "impact_id", "IMP-")
                    for idx_s, sh in enumerate(eval_res["shortages"]):
                        alr_id = f"ALR-{alr_seq + idx_s:06d}"
                        imp_id = f"IMP-{imp_seq + idx_s:05d}"
                        alr_row: CsvRow = {
                            "alert_id": alr_id,
                            "material_id": sh["materialId"],
                            "order_id": order_id,
                            "shortage_date": eval_res["requestedDate"],
                            "qty_short": self._fmt_qty(sh["shortageQty"]),
                            "alert_type": "shortage",
                            "status": "open",
                            "run_id": "ORDER-VALIDATE",
                            "tenant_id": ctx.tenant_id,
                            "plant_id": plant_id,
                            "created_at": now,
                            "updated_at": now,
                        }
                        imp_row: CsvRow = {
                            "impact_id": imp_id,
                            "alert_id": alr_id,
                            "workflow_id": wf_id,
                            "material_id": sh["materialId"],
                            "qty_short": self._fmt_qty(sh["shortageQty"]),
                            "need_by": eval_res["requestedDate"],
                            "production_order_id": "",
                            "customer_order_id": order_id,
                            "earliest_impact_date": eval_res["requestedDate"],
                            "run_id": "ORDER-VALIDATE",
                            "tenant_id": ctx.tenant_id,
                            "plant_id": plant_id,
                            "created_at": now,
                            "updated_at": now,
                        }
                        tx.upsert("shortage_alerts", alr_row, None)
                        tx.upsert("shortage_impacts", imp_row, None)
                        new_alerts.append(alr_row)
                        new_impacts.append(imp_row)
                    next_status = order.get("status", "received")
                    next_promised = order.get("promised_date") or ""

                next_order: CsvRow = {
                    **order,
                    "feasibility_status": verdict,
                    "promised_date": next_promised,
                    "status": next_status,
                    "updated_at": now,
                }
                tx.upsert("customer_orders", next_order, order)
                tx.bump_version(f"order:{order_id}")

                def _after_feasibility() -> None:
                    live_ord = self.store.get_live_row("customer_orders", order_id) or next_order
                    self.store.orders_by_id[order_id] = live_ord
                    self.store.push_group(
                        self.store.feasibility_plans_by_order_id,
                        order_id,
                        self.store.get_live_row("feasibility_plans", plan_id) or plan_row,
                    )
                    self.store.push_group(
                        self.store.promise_checks_by_order_id,
                        order_id,
                        self.store.get_live_row("promise_checks", check_id) or prc_row,
                    )
                    for ar in new_alerts:
                        self.store.shortages_by_id[ar["alert_id"]] = (
                            self.store.get_live_row("shortage_alerts", ar["alert_id"]) or ar
                        )
                    for ir in new_impacts:
                        live_ir = self.store.get_live_row("shortage_impacts", ir["impact_id"]) or ir
                        self.store.push_group(self.store.shortage_impacts_by_alert_id, ir["alert_id"], live_ir)
                        self.store.push_group(self.store.shortage_impacts_by_order_id, order_id, live_ir)

                tx.on_after_commit(_after_feasibility)

            self.store.run_transaction(self._actor(ctx), "VALIDATE_ORDER", _tx_fn)
            return self.get_order_detail(order_id, None, ctx)

    def _validate_plant_in_tenant(self, tenant_id: str, plant_id: str, label: str) -> None:
        plant = self.store.get_plant(plant_id, tenant_id)
        if not plant:
            raise HttpError(
                400,
                "INVALID_PLANT",
                f'{label} "{plant_id}" does not exist in tenant "{tenant_id}".',
            )

    def _transfer_ledger_summary(self, transfer_id: str, tenant_id: str, to_plant: str) -> Dict[str, float]:
        dispatched = 0.0
        accepted = 0.0
        damaged = 0.0
        cancelled = 0.0
        for m in self.store.get_table("inventory_movements"):
            if m.get("tenant_id") != tenant_id or m.get("reference") != transfer_id:
                continue
            mtype = m.get("movement_type")
            qty = _num(m.get("quantity"))
            if mtype == "transfer_out":
                dispatched += qty
            elif mtype == "transfer_in" and m.get("plant_id") == to_plant:
                accepted += qty
            elif mtype == "transfer_damaged" and m.get("plant_id") == to_plant:
                damaged += qty
            elif mtype == "transfer_cancel_return":
                cancelled += qty
        outstanding = max(0.0, dispatched - accepted - damaged - cancelled)
        return {
            "dispatched": dispatched,
            "accepted": accepted,
            "damaged": damaged,
            "cancelled": cancelled,
            "outstanding": outstanding,
        }

    def create_transfer_proposal(
        self,
        body: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        material_id = body.get("materialId")
        from_plant = body.get("fromPlant")
        to_plant = body.get("toPlant")
        quantity = body.get("quantity")
        if not material_id or not from_plant or not to_plant or quantity is None:
            raise HttpError(
                400,
                "INVALID_TRANSFER",
                "materialId, fromPlant, toPlant and quantity are required.",
            )
        if not isinstance(quantity, (int, float)) or isinstance(quantity, bool) or float(quantity) <= 0:
            raise HttpError(
                400,
                "INVALID_TRANSFER",
                "Transfer quantity must be a positive number.",
            )

        mat_id_str = str(material_id).strip()
        from_plant_str = str(from_plant).strip()
        to_plant_str = str(to_plant).strip()
        if from_plant_str == to_plant_str:
            raise HttpError(
                400,
                "INVALID_TRANSFER",
                "Source plant (fromPlant) and destination plant (toPlant) must be different.",
            )
        if mat_id_str not in self.store.materials_by_id:
            raise HttpError(400, "INVALID_MATERIAL", f'Material "{mat_id_str}" does not exist.')

        self._validate_plant_in_tenant(ctx.tenant_id, from_plant_str, "Source plant")
        self._validate_plant_in_tenant(ctx.tenant_id, to_plant_str, "Destination plant")
        assert_plant_access(ctx, from_plant_str, f"Source plant {from_plant_str}")

        operation = "POST:/inventory/transfers"
        request_hash = json.dumps(
            {
                "materialId": mat_id_str,
                "fromPlant": from_plant_str,
                "toPlant": to_plant_str,
                "quantity": float(quantity),
            },
            sort_keys=True,
        )
        with self._distributed_lock(
            [f"transfer-create:{ctx.tenant_id}:{from_plant_str}:{to_plant_str}:{mat_id_str}"],
            refresh_tables=["transfer_proposals", "inventory_stock", "approval_requests", "approval_steps", "doa_policies"],
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, from_plant_str, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            now = self._now_str()
            mat = self.store.materials_by_id.get(mat_id_str)
            std_cost = _num(mat.get("standard_cost")) if mat else 500.0
            est_amount = round(float(quantity) * std_cost, 2)

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                tr_id = f"TRP-{self._next_seq_number('transfer_proposals', 'transfer_id', 'TRP-'):06d}"
                row: CsvRow = {
                    "transfer_id": tr_id,
                    "material_id": mat_id_str,
                    "from_plant": from_plant_str,
                    "to_plant": to_plant_str,
                    "quantity": self._fmt_qty(float(quantity)),
                    "status": "proposed",
                    "run_id": "UI-PROPOSAL",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": from_plant_str,
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("transfer_proposals", row, None)
                tx.set_version(f"transfer:{tr_id}", 1)

                apr_row, step_rows = self._stage_centralized_approval(
                    tx,
                    subject_type="transfer_proposal",
                    subject_id=tr_id,
                    amount=est_amount,
                    plant_id=from_plant_str,
                    ctx=ctx,
                    task_id="UI-PROPOSAL",
                    now=now,
                )
                apr_id = apr_row["approval_id"]
                self._approval_requesters[apr_id] = ctx.user_id

                def _after() -> None:
                    live_tr = self.store.get_live_row("transfer_proposals", tr_id) or row
                    live_apr = self.store.get_live_row("approval_requests", apr_id) or apr_row
                    live_steps = [
                        self.store.get_live_row("approval_steps", sr["approval_step_id"]) or sr
                        for sr in step_rows
                    ]
                    self.store.transfers_by_id[tr_id] = live_tr
                    self.store.approvals_by_id[apr_id] = live_apr
                    self.store.push_group(self.store.approvals_by_subject_id, tr_id, live_apr)
                    self.store.approval_steps_by_approval_id[apr_id] = live_steps

                tx.on_after_commit(_after)

                result = {
                    **row,
                    "materialName": (mat.get("name") if mat else None) or mat_id_str,
                    "quantity": quantity,
                    "approvalId": apr_id,
                    "version": 1,
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=from_plant_str,
                        request_hash=request_hash,
                        status_code=201,
                        response=result,
                    )
                return result

            return self.store.run_transaction(self._actor(ctx), "CREATE_TRANSFER_PROPOSAL", _tx_fn)

    def request_transfer_execution(
        self,
        transfer_id: str,
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._distributed_lock(
            [f"transfer:{ctx.tenant_id}:{transfer_id}"],
            refresh_tables=["transfer_proposals", "approval_requests", "approval_steps", "doa_policies"],
            row_locks=[("transfer_proposals", transfer_id)],
        ):
            tr = self.store.transfers_by_id.get(transfer_id)
            if not tr:
                raise HttpError(404, "TRANSFER_NOT_FOUND", f"Transfer {transfer_id} not found.")
            assert_entity_scope(
                ctx,
                {"tenant_id": tr.get("tenant_id"), "plant_id": tr.get("from_plant") or tr.get("plant_id")},
                f"Transfer {transfer_id}",
            )
            operation = "POST:/inventory/transfers/request-execution"
            request_hash = json.dumps({"transferId": transfer_id}, sort_keys=True)
            replayed = self._lookup_idempotent_replay(ctx, operation, transfer_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            if tr.get("status") == "execution_requested":
                return {**tr, "version": self.store.get_version(f"transfer:{transfer_id}")}
            if tr.get("status") != "proposed":
                raise HttpError(
                    409,
                    "TRANSFER_INVALID_STATE",
                    f'Cannot request execution for transfer {transfer_id} in status "{tr.get("status")}".',
                )

            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                next_row: CsvRow = {**tr, "status": "execution_requested", "updated_at": now}
                tx.upsert("transfer_proposals", next_row, tr)
                version = tx.bump_version(f"transfer:{transfer_id}")
                tx.on_after_commit(
                    lambda: self.store.transfers_by_id.__setitem__(
                        transfer_id,
                        self.store.get_live_row("transfer_proposals", transfer_id) or next_row,
                    )
                )
                result = {**next_row, "version": version}
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=transfer_id,
                        request_hash=request_hash,
                        status_code=200,
                        response=result,
                    )
                return result

            return self.store.run_transaction(self._actor(ctx), "REQUEST_TRANSFER_EXECUTION", _tx_fn)

    def _decide_transfer_via_approval(
        self,
        transfer_id: str,
        decision: str,
        reason: str,
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._distributed_lock(
            [f"transfer:{ctx.tenant_id}:{transfer_id}"],
            refresh_tables=["transfer_proposals", "approval_requests", "approval_steps", "doa_policies"],
            row_locks=[("transfer_proposals", transfer_id)],
        ):
            tr = self.store.transfers_by_id.get(transfer_id)
            if not tr:
                raise HttpError(404, "TRANSFER_NOT_FOUND", f"Transfer {transfer_id} not found.")
            assert_entity_scope(
                ctx,
                {"tenant_id": tr.get("tenant_id"), "plant_id": tr.get("from_plant") or tr.get("plant_id")},
                f"Transfer {transfer_id}",
            )
            if tr.get("status") in ("in_transit", "partially_received", "executed", "cancelled"):
                raise HttpError(
                    409,
                    "TRANSFER_INVALID_STATE",
                    f'Transfer {transfer_id} cannot be {decision.lower()}d in status "{tr.get("status")}".',
                )

            approvals = [
                a for a in self.store.approvals_by_subject_id.get(transfer_id, [])
                if a.get("tenant_id") == ctx.tenant_id and a.get("subject_type") == "transfer_proposal"
            ]
            if approvals:
                approval = approvals[-1]
            else:
                # Backfill centralized approval record for legacy proposed transfers
                now = self._now_str()
                apr_id = f"APR-{self._next_seq_number('approval_requests', 'approval_id', 'APR-'):06d}"
                approval = {
                    "approval_id": apr_id,
                    "task_id": tr.get("run_id") or "UI-PROPOSAL",
                    "approver_user_id": ctx.user_id,
                    "subject_type": "transfer_proposal",
                    "subject_id": transfer_id,
                    "amount": "0",
                    "approval_level": "L1",
                    "status": "pending",
                    "decision_reason": "",
                    "requested_at": now,
                    "response_at": "",
                    "due_at": now,
                    "escalated_at": "",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": tr.get("from_plant") or tr.get("plant_id") or "",
                    "created_at": now,
                    "updated_at": now,
                }

                def _create_apr(tx: StoreTransaction) -> None:
                    tx.upsert("approval_requests", approval, None)
                    tx.set_version(f"approval:{apr_id}", 1)
                    tx.on_after_commit(
                        lambda: (
                            self.store.approvals_by_id.__setitem__(apr_id, approval),
                            self.store.push_group(self.store.approvals_by_subject_id, transfer_id, approval),
                        )
                    )

                self.store.run_transaction(self._actor(ctx), "CREATE_TRANSFER_APPROVAL", _create_apr)

            apr_id = approval["approval_id"]
            expected_version = self.store.get_version(f"approval:{apr_id}")
            apr_result = self.decide_approval(
                apr_id,
                {
                    "decision": decision,
                    "reason": reason,
                    "expectedVersion": expected_version,
                    "idempotencyKey": idempotency_key,
                },
                ctx,
            )
            updated_tr = self.store.transfers_by_id.get(transfer_id) or tr
            return {
                **updated_tr,
                "approvalId": apr_id,
                "approvalStatus": apr_result["status"],
                "version": self.store.get_version(f"transfer:{transfer_id}"),
            }

    def approve_transfer(
        self,
        transfer_id: str,
        reason: str,
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._decide_transfer_via_approval(
            transfer_id,
            "APPROVE",
            reason or f"Transfer approved by {ctx.role}",
            ctx,
            idempotency_key=idempotency_key,
        )

    def reject_transfer(
        self,
        transfer_id: str,
        reason: str,
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._decide_transfer_via_approval(
            transfer_id,
            "REJECT",
            reason,
            ctx,
            idempotency_key=idempotency_key,
        )

    def dispatch_transfer(
        self,
        transfer_id: str,
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        tr = self.store.transfers_by_id.get(transfer_id)
        if not tr:
            raise HttpError(404, "TRANSFER_NOT_FOUND", f"Transfer {transfer_id} not found.")
        from_plant = str(tr.get("from_plant") or tr.get("plant_id") or "")
        to_plant = str(tr.get("to_plant") or "")
        material_id = str(tr.get("material_id") or "")
        assert_entity_scope(ctx, {"tenant_id": tr.get("tenant_id"), "plant_id": from_plant}, f"Transfer {transfer_id}")

        p_first, p_second = sorted([from_plant, to_plant])
        with self._distributed_lock(
            [
                f"transfer:{ctx.tenant_id}:{transfer_id}",
                f"stock:{ctx.tenant_id}:{p_first}:{material_id}",
                f"stock:{ctx.tenant_id}:{p_second}:{material_id}",
                f"stock-tenant:{ctx.tenant_id}",
            ],
            refresh_tables=["transfer_proposals", "inventory_stock", "inventory_movements"],
            row_locks=[("transfer_proposals", transfer_id)],
        ):
            tr = self.store.transfers_by_id.get(transfer_id) or tr
            operation = "POST:/inventory/transfers/dispatch"
            request_hash = json.dumps({"transferId": transfer_id}, sort_keys=True)
            replayed = self._lookup_idempotent_replay(ctx, operation, transfer_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            status = tr.get("status")
            if status in ("in_transit", "partially_received", "executed"):
                raise HttpError(
                    409,
                    "TRANSFER_ALREADY_DISPATCHED",
                    f'Transfer {transfer_id} has already been dispatched (status "{status}").',
                )
            if status != "approved":
                raise HttpError(
                    409,
                    "TRANSFER_NOT_APPROVED",
                    f'Transfer {transfer_id} must be approved before dispatch (current status "{status}").',
                )

            qty = _num(tr.get("quantity"))
            if qty <= 0:
                raise HttpError(400, "INVALID_TRANSFER", "Transfer quantity must be positive.")

            summary_items = self.get_inventory_summary(from_plant, True, ctx)
            mat_summary = next((i for i in summary_items if i["materialId"] == material_id), None)
            net_available = float(mat_summary["currentNetAvailable"]) if mat_summary else 0.0
            if net_available + 1e-6 < qty:
                raise HttpError(
                    409,
                    "INSUFFICIENT_DONOR_STOCK",
                    f"Donor plant {from_plant} has insufficient net available {material_id} ({self._qty_out(net_available)} < {self._qty_out(qty)}).",
                )

            donor_rows = [
                r for r in self.store.get_table("inventory_stock")
                if r.get("tenant_id") == ctx.tenant_id
                and r.get("plant_id") == from_plant
                and r.get("material_id") == material_id
                and _num(r.get("on_hand")) > 0
            ]
            donor_on_hand_total = sum(_num(r.get("on_hand")) for r in donor_rows)
            if donor_on_hand_total + 1e-6 < qty:
                raise HttpError(
                    409,
                    "INSUFFICIENT_DONOR_STOCK",
                    f"Donor plant {from_plant} physical on_hand ({self._qty_out(donor_on_hand_total)}) is less than {self._qty_out(qty)}.",
                )

            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                remaining = qty
                next_mov_seq = self._next_seq_number("inventory_movements", "movement_id", "MOV-")
                mov_idx = 0
                for d_row in donor_rows:
                    if remaining <= 1e-6:
                        break
                    avail_row = _num(d_row.get("on_hand"))
                    take = min(avail_row, remaining)
                    if take <= 0:
                        continue
                    remaining -= take
                    updated_donor: CsvRow = {
                        **d_row,
                        "on_hand": self._fmt_qty(avail_row - take),
                        "updated_at": now,
                    }
                    tx.upsert("inventory_stock", updated_donor, d_row)
                    tx.upsert(
                        "inventory_movements",
                        {
                            "movement_id": f"MOV-{next_mov_seq + mov_idx:07d}",
                            "material_id": material_id,
                            "location_id": d_row.get("location_id", ""),
                            "lot_id": d_row.get("lot_id", ""),
                            "movement_type": "transfer_out",
                            "quantity": self._fmt_qty(take),
                            "reference": transfer_id,
                            "tenant_id": ctx.tenant_id,
                            "plant_id": from_plant,
                            "created_at": now,
                            "updated_at": now,
                        },
                        None,
                    )
                    mov_idx += 1

                recip_row = self._find_stock_row(ctx.tenant_id, to_plant, material_id)
                if recip_row is None:
                    recip_stock_id = f"STK-{self._next_seq_number('inventory_stock', 'stock_id', 'STK-'):06d}"
                    base_recip: CsvRow = {
                        "stock_id": recip_stock_id,
                        "location_id": f"LOC-{to_plant}-RECV",
                        "material_id": material_id,
                        "lot_id": "",
                        "on_hand": "0",
                        "allocated": "0",
                        "reserved": "0",
                        "damaged_rejected": "0",
                        "blocked": "0",
                        "qc_hold": "0",
                        "in_transit": "0",
                        "tenant_id": ctx.tenant_id,
                        "plant_id": to_plant,
                        "created_at": now,
                        "updated_at": now,
                    }
                    prev_recip = None
                else:
                    base_recip = recip_row
                    prev_recip = recip_row

                updated_recip: CsvRow = {
                    **base_recip,
                    "in_transit": self._fmt_qty(_num(base_recip.get("in_transit")) + qty),
                    "updated_at": now,
                }
                tx.upsert("inventory_stock", updated_recip, prev_recip)

                next_tr: CsvRow = {**tr, "status": "in_transit", "updated_at": now}
                tx.upsert("transfer_proposals", next_tr, tr)
                version = tx.bump_version(f"transfer:{transfer_id}")
                tx.on_after_commit(
                    lambda: self.store.transfers_by_id.__setitem__(
                        transfer_id,
                        self.store.get_live_row("transfer_proposals", transfer_id) or next_tr,
                    )
                )

                result = {
                    **next_tr,
                    "quantity": self._qty_out(qty),
                    "dispatchedQty": self._qty_out(qty),
                    "outstandingQty": self._qty_out(qty),
                    "version": version,
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=transfer_id,
                        request_hash=request_hash,
                        status_code=200,
                        response=result,
                    )
                return result

            return self.store.run_transaction(self._actor(ctx), "DISPATCH_TRANSFER", _tx_fn)

    def receive_transfer(
        self,
        transfer_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        tr = self.store.transfers_by_id.get(transfer_id)
        if not tr:
            raise HttpError(404, "TRANSFER_NOT_FOUND", f"Transfer {transfer_id} not found.")
        to_plant = str(tr.get("to_plant") or "")
        material_id = str(tr.get("material_id") or "")
        assert_entity_scope(ctx, {"tenant_id": tr.get("tenant_id"), "plant_id": to_plant}, f"Transfer {transfer_id}")

        with self._distributed_lock(
            [
                f"transfer:{ctx.tenant_id}:{transfer_id}",
                f"stock:{ctx.tenant_id}:{to_plant}:{material_id}",
                f"stock-tenant:{ctx.tenant_id}",
            ],
            refresh_tables=["transfer_proposals", "inventory_stock", "inventory_movements"],
            row_locks=[("transfer_proposals", transfer_id)],
        ):
            tr = self.store.transfers_by_id.get(transfer_id) or tr
            if tr.get("status") not in ("in_transit", "partially_received"):
                raise HttpError(
                    409,
                    "TRANSFER_NOT_IN_TRANSIT",
                    f'Transfer {transfer_id} is in status "{tr.get("status")}" and cannot be received.',
                )

            ledger = self._transfer_ledger_summary(transfer_id, ctx.tenant_id, to_plant)
            outstanding = ledger["outstanding"]

            has_explicit = any(k in payload for k in ("acceptedQty", "damagedQty", "rejectedQty"))
            if has_explicit:
                accepted_qty = float(payload.get("acceptedQty") or 0)
                damaged_qty = float(payload.get("damagedQty") if "damagedQty" in payload else (payload.get("rejectedQty") or 0))
            else:
                accepted_qty = outstanding
                damaged_qty = 0.0

            if accepted_qty < 0 or damaged_qty < 0 or (accepted_qty + damaged_qty) <= 0:
                raise HttpError(
                    400,
                    "INVALID_TRANSFER_RECEIPT",
                    "acceptedQty + damagedQty must be positive and non-negative.",
                )

            operation = "POST:/inventory/transfers/receive"
            request_hash = json.dumps(
                {"transferId": transfer_id, "acceptedQty": accepted_qty, "damagedQty": damaged_qty},
                sort_keys=True,
            )
            replayed = self._lookup_idempotent_replay(ctx, operation, transfer_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            total_receipt = accepted_qty + damaged_qty
            if total_receipt > outstanding + 1e-6:
                raise HttpError(
                    409,
                    "TRANSFER_OVER_RECEIPT",
                    f"Receipt quantity {self._qty_out(total_receipt)} exceeds outstanding in-transit quantity {self._qty_out(outstanding)}.",
                )

            recip_row = self._find_stock_row(ctx.tenant_id, to_plant, material_id)
            if recip_row is None or _num(recip_row.get("in_transit")) + 1e-6 < total_receipt:
                avail_it = _num(recip_row.get("in_transit")) if recip_row else 0.0
                raise HttpError(
                    409,
                    "STOCK_BUCKET_INSUFFICIENT",
                    f"Recipient plant {to_plant} in_transit ({self._qty_out(avail_it)}) is less than {self._qty_out(total_receipt)}.",
                )

            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                updated_recip: CsvRow = {
                    **recip_row,
                    "in_transit": self._fmt_qty(max(0.0, _num(recip_row.get("in_transit")) - total_receipt)),
                    "on_hand": self._fmt_qty(_num(recip_row.get("on_hand")) + accepted_qty),
                    "damaged_rejected": self._fmt_qty(_num(recip_row.get("damaged_rejected")) + damaged_qty),
                    "updated_at": now,
                }
                tx.upsert("inventory_stock", updated_recip, recip_row)

                next_mov_seq = self._next_seq_number("inventory_movements", "movement_id", "MOV-")
                mov_idx = 0
                for mov_type, mov_qty in (
                    ("transfer_in", accepted_qty),
                    ("transfer_damaged", damaged_qty),
                ):
                    if mov_qty > 0:
                        tx.upsert(
                            "inventory_movements",
                            {
                                "movement_id": f"MOV-{next_mov_seq + mov_idx:07d}",
                                "material_id": material_id,
                                "location_id": recip_row.get("location_id", ""),
                                "lot_id": recip_row.get("lot_id", ""),
                                "movement_type": mov_type,
                                "quantity": self._fmt_qty(mov_qty),
                                "reference": transfer_id,
                                "tenant_id": ctx.tenant_id,
                                "plant_id": to_plant,
                                "created_at": now,
                                "updated_at": now,
                            },
                            None,
                        )
                        mov_idx += 1

                remaining_outstanding = max(0.0, outstanding - total_receipt)
                next_status = "executed" if remaining_outstanding <= 1e-6 else "partially_received"
                next_tr: CsvRow = {**tr, "status": next_status, "updated_at": now}
                tx.upsert("transfer_proposals", next_tr, tr)
                version = tx.bump_version(f"transfer:{transfer_id}")
                tx.on_after_commit(
                    lambda: self.store.transfers_by_id.__setitem__(
                        transfer_id,
                        self.store.get_live_row("transfer_proposals", transfer_id) or next_tr,
                    )
                )

                result = {
                    **next_tr,
                    "quantity": self._qty_out(_num(next_tr.get("quantity"))),
                    "acceptedQty": self._qty_out(accepted_qty),
                    "damagedQty": self._qty_out(damaged_qty),
                    "outstandingQty": self._qty_out(remaining_outstanding),
                    "version": version,
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=transfer_id,
                        request_hash=request_hash,
                        status_code=200,
                        response=result,
                    )
                return result

            return self.store.run_transaction(self._actor(ctx), "RECEIVE_TRANSFER", _tx_fn)

    def cancel_transfer(
        self,
        transfer_id: str,
        reason: str,
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        tr = self.store.transfers_by_id.get(transfer_id)
        if not tr:
            raise HttpError(404, "TRANSFER_NOT_FOUND", f"Transfer {transfer_id} not found.")
        from_plant = str(tr.get("from_plant") or tr.get("plant_id") or "")
        to_plant = str(tr.get("to_plant") or "")
        material_id = str(tr.get("material_id") or "")
        assert_entity_scope(ctx, {"tenant_id": tr.get("tenant_id"), "plant_id": from_plant}, f"Transfer {transfer_id}")

        p_first, p_second = sorted([from_plant, to_plant])
        with self._distributed_lock(
            [
                f"transfer:{ctx.tenant_id}:{transfer_id}",
                f"stock:{ctx.tenant_id}:{p_first}:{material_id}",
                f"stock:{ctx.tenant_id}:{p_second}:{material_id}",
                f"stock-tenant:{ctx.tenant_id}",
            ],
            refresh_tables=["transfer_proposals", "inventory_stock", "inventory_movements"],
            row_locks=[("transfer_proposals", transfer_id)],
        ):
            tr = self.store.transfers_by_id.get(transfer_id) or tr
            operation = "POST:/inventory/transfers/cancel"
            request_hash = json.dumps({"transferId": transfer_id, "reason": reason}, sort_keys=True)
            replayed = self._lookup_idempotent_replay(ctx, operation, transfer_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            status = tr.get("status")
            if status in ("executed", "rejected", "cancelled"):
                raise HttpError(
                    409,
                    "TRANSFER_CANNOT_CANCEL",
                    f'Transfer {transfer_id} in status "{status}" cannot be cancelled.',
                )

            now = self._now_str()
            ledger = self._transfer_ledger_summary(transfer_id, ctx.tenant_id, to_plant)
            outstanding = ledger["outstanding"]

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                restored_qty = 0.0
                if status in ("in_transit", "partially_received"):
                    if outstanding <= 1e-6:
                        raise HttpError(
                            409,
                            "TRANSFER_CANNOT_CANCEL",
                            f"Transfer {transfer_id} has no unreceived in-transit quantity to cancel.",
                        )
                    recip_row = self._find_stock_row(ctx.tenant_id, to_plant, material_id)
                    if recip_row is None or _num(recip_row.get("in_transit")) + 1e-6 < outstanding:
                        raise HttpError(
                            409,
                            "STOCK_BUCKET_INSUFFICIENT",
                            f"Recipient {to_plant} in_transit is insufficient to cancel outstanding {self._qty_out(outstanding)}.",
                        )
                    donor_row = self._find_stock_row(ctx.tenant_id, from_plant, material_id)
                    if donor_row is None:
                        raise HttpError(
                            409,
                            "STOCK_BUCKET_INSUFFICIENT",
                            f"Donor {from_plant} stock record missing for {material_id}.",
                        )

                    tx.upsert(
                        "inventory_stock",
                        {
                            **recip_row,
                            "in_transit": self._fmt_qty(max(0.0, _num(recip_row.get("in_transit")) - outstanding)),
                            "updated_at": now,
                        },
                        recip_row,
                    )
                    tx.upsert(
                        "inventory_stock",
                        {
                            **donor_row,
                            "on_hand": self._fmt_qty(_num(donor_row.get("on_hand")) + outstanding),
                            "updated_at": now,
                        },
                        donor_row,
                    )
                    next_mov_seq = self._next_seq_number("inventory_movements", "movement_id", "MOV-")
                    tx.upsert(
                        "inventory_movements",
                        {
                            "movement_id": f"MOV-{next_mov_seq:07d}",
                            "material_id": material_id,
                            "location_id": recip_row.get("location_id", ""),
                            "lot_id": recip_row.get("lot_id", ""),
                            "movement_type": "transfer_cancel_out",
                            "quantity": self._fmt_qty(outstanding),
                            "reference": transfer_id,
                            "tenant_id": ctx.tenant_id,
                            "plant_id": to_plant,
                            "created_at": now,
                            "updated_at": now,
                        },
                        None,
                    )
                    tx.upsert(
                        "inventory_movements",
                        {
                            "movement_id": f"MOV-{next_mov_seq + 1:07d}",
                            "material_id": material_id,
                            "location_id": donor_row.get("location_id", ""),
                            "lot_id": donor_row.get("lot_id", ""),
                            "movement_type": "transfer_cancel_return",
                            "quantity": self._fmt_qty(outstanding),
                            "reference": transfer_id,
                            "tenant_id": ctx.tenant_id,
                            "plant_id": from_plant,
                            "created_at": now,
                            "updated_at": now,
                        },
                        None,
                    )
                    restored_qty = outstanding

                next_tr: CsvRow = {**tr, "status": "cancelled", "updated_at": now}
                tx.upsert("transfer_proposals", next_tr, tr)
                version = tx.bump_version(f"transfer:{transfer_id}")
                tx.on_after_commit(
                    lambda: self.store.transfers_by_id.__setitem__(
                        transfer_id,
                        self.store.get_live_row("transfer_proposals", transfer_id) or next_tr,
                    )
                )
                result = {
                    **next_tr,
                    "quantity": self._qty_out(_num(next_tr.get("quantity"))),
                    "restoredQty": self._qty_out(restored_qty),
                    "reason": reason,
                    "version": version,
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=transfer_id,
                        request_hash=request_hash,
                        status_code=200,
                        response=result,
                    )
                return result

            return self.store.run_transaction(self._actor(ctx), "CANCEL_TRANSFER", _tx_fn)

    _SUBJECT_TO_POLICY_ACTION: Dict[str, str] = {
        "purchase_order": "po_approval",
        "order_promise": "order_approval",
        "award_decision": "award_approval",
        "credit_hold": "credit_hold",
        "discount_exception": "discount_exception",
        "transfer_proposal": "transfer_approval",
        "shipment_booking": "shipment_booking",
        "debit_note": "debit_note",
    }

    def _find_approver_user_for_role(
        self,
        tenant_id: str,
        plant_id: str,
        approver_role: str,
        exclude_user_id: Optional[str] = None,
    ) -> str:
        role_low = approver_role.strip().lower()
        plant_matches: List[str] = []
        tenant_matches: List[str] = []
        for u in self.store.get_table("users_and_roles"):
            if u.get("tenant_id") != tenant_id:
                continue
            if str(u.get("is_active") or "true").strip().lower() == "false":
                continue
            if (u.get("role") or "").strip().lower() != role_low:
                continue
            uid = str(u.get("user_id") or "")
            if not uid:
                continue
            user_plants = self.store.get_user_plants(uid, tenant_id)
            if plant_id and (u.get("plant_id") == plant_id or plant_id in user_plants):
                plant_matches.append(uid)
            else:
                tenant_matches.append(uid)

        for pool in (plant_matches, tenant_matches):
            non_excluded = [uid for uid in pool if uid != exclude_user_id]
            if non_excluded:
                return non_excluded[0]
            if pool:
                return pool[0]
        return ""

    def resolve_doa_steps(
        self,
        *,
        tenant_id: str,
        plant_id: str,
        subject_type: str,
        amount: float,
        requester_user_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        action = self._SUBJECT_TO_POLICY_ACTION.get(subject_type, subject_type)
        rules = [
            r for r in self.store.get_table("policy_rules")
            if r.get("tenant_id") == tenant_id
            and str(r.get("active") or "true").strip().lower() == "true"
            and (r.get("action") or "").strip().lower() == action.lower()
            and (not r.get("plant_id") or r.get("plant_id") == plant_id)
        ]
        # Prefer plant-specific rules if present, otherwise tenant-wide rules
        plant_rules = [r for r in rules if r.get("plant_id") == plant_id]
        active_rules = plant_rules if plant_rules else rules

        if not active_rules:
            # Explicit policy defaults for subject types without policy_rules rows (transfer_proposal, shipment_booking)
            if subject_type == "transfer_proposal":
                tiers: List[Tuple[str, float]] = [("planner", 20000000.0), ("plant_head", 50000000.0)]
            elif subject_type == "shipment_booking":
                tiers = [("logistics_lead", 0.0)]
            else:
                raise HttpError(
                    409,
                    "DOA_POLICY_NOT_FOUND",
                    f'No active DoA policy rule configured for "{action}" in tenant {tenant_id} / plant {plant_id}.',
                )
        else:
            sorted_rules = sorted(active_rules, key=lambda r: _num(r.get("limit_amount")))
            seen_limits: set[float] = set()
            tiers = []
            for r in sorted_rules:
                lim = _num(r.get("limit_amount"))
                if lim in seen_limits:
                    raise HttpError(
                        409,
                        "AMBIGUOUS_DOA_POLICY",
                        f'Ambiguous duplicate DoA threshold {lim} for "{action}" in plant {plant_id}.',
                    )
                seen_limits.add(lim)
                tiers.append((str(r.get("approver_role") or "").strip(), lim))

        selected_tiers: List[Dict[str, Any]] = []
        for idx, (role_name, _lim) in enumerate(tiers):
            if idx == 0 or amount > tiers[idx - 1][1]:
                assigned_uid = self._find_approver_user_for_role(
                    tenant_id, plant_id, role_name, exclude_user_id=requester_user_id
                )
                selected_tiers.append(
                    {
                        "sequence": idx + 1,
                        "approval_level": f"L{idx + 1}",
                        "approver_role": role_name,
                        "approver_user_id": assigned_uid,
                    }
                )
        return selected_tiers

    def _compute_sla_due_at(self, tenant_id: str, subject_type: str, now_str: str) -> str:
        sla = next(
            (
                s for s in self.store.get_table("sla_policies")
                if s.get("tenant_id") == tenant_id and s.get("task_type") == subject_type
            ),
            None,
        )
        target_hours = _num(sla.get("target_hours"), 24.0) if sla else 24.0
        dt = datetime.now(timezone.utc) + timedelta(hours=target_hours)
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    def _stage_centralized_approval(
        self,
        tx: StoreTransaction,
        *,
        subject_type: str,
        subject_id: str,
        amount: float,
        plant_id: str,
        ctx: RequestContext,
        task_id: str,
        now: str,
        requester_user_id: Optional[str] = None,
    ) -> Tuple[CsvRow, List[CsvRow]]:
        eff_requester = ctx.user_id if requester_user_id is None else requester_user_id
        tiers = self.resolve_doa_steps(
            tenant_id=ctx.tenant_id,
            plant_id=plant_id,
            subject_type=subject_type,
            amount=amount,
            requester_user_id=eff_requester or ctx.user_id,
        )
        apr_id = f"APR-{self._next_seq_number('approval_requests', 'approval_id', 'APR-'):06d}"
        first_tier = tiers[0]
        due_at = self._compute_sla_due_at(ctx.tenant_id, subject_type, now)
        apr_row: CsvRow = {
            "approval_id": apr_id,
            "task_id": task_id,
            "requester_user_id": eff_requester,
            "approver_user_id": first_tier["approver_user_id"] or ctx.user_id,
            "subject_type": subject_type,
            "subject_id": subject_id,
            "amount": self._fmt_qty(amount),
            "approval_level": first_tier["approval_level"],
            "status": "pending",
            "decision_reason": "",
            "requested_at": now,
            "response_at": "",
            "due_at": due_at,
            "escalated_at": "",
            "escalated_level": "",
            "tenant_id": ctx.tenant_id,
            "plant_id": plant_id,
            "created_at": now,
            "updated_at": now,
        }
        tx.upsert("approval_requests", apr_row, None)
        tx.set_version(f"approval:{apr_id}", 1)

        step_seq = self._next_seq_number("approval_steps", "approval_step_id", "APS-")
        step_rows: List[CsvRow] = []
        for idx, tier in enumerate(tiers):
            step_id = f"APS-{step_seq + idx:06d}"
            step_row: CsvRow = {
                "approval_step_id": step_id,
                "approval_id": apr_id,
                "subject_type": subject_type,
                "subject_id": subject_id,
                "sequence": str(tier["sequence"]),
                "approval_level": tier["approval_level"],
                "approver_role": tier["approver_role"],
                "approver_user_id": tier["approver_user_id"],
                "status": "pending",
                "decided_at": "",
                "tenant_id": ctx.tenant_id,
                "plant_id": plant_id,
                "created_at": now,
                "updated_at": now,
            }
            tx.upsert("approval_steps", step_row, None)
            step_rows.append(step_row)

        return apr_row, step_rows

    def _user_matches_required_role(self, ctx: RequestContext, required_role: str) -> bool:
        from app.middleware.context import STORED_ROLE_MAP

        req_low = required_role.strip().lower()
        if not req_low:
            return True
        stored_user = self.store.users_by_id.get(ctx.user_id)
        if stored_user:
            stored_role = (stored_user.get("role") or "").strip().lower()
            if stored_role == req_low:
                return True
            # Prevent lower-tier buyer from matching procurement_manager even though STORED_ROLE_MAP maps both
            if req_low == "procurement_manager" and stored_role == "buyer":
                return False
        canonical_req = STORED_ROLE_MAP.get(req_low, required_role)
        return ctx.role == canonical_req or ctx.role.lower() == req_low

    def _is_valid_delegate(
        self,
        *,
        ctx: RequestContext,
        assigned_user_id: str,
        required_role: str,
        subject_type: str,
        plant_id: str,
        requester_id: Optional[str],
    ) -> bool:
        today = self._now_str()[:10]
        action = self._SUBJECT_TO_POLICY_ACTION.get(subject_type, subject_type)
        for dlg in self.store.get_table("approval_delegations"):
            if dlg.get("tenant_id") != ctx.tenant_id:
                continue
            if dlg.get("status") != "active":
                continue
            if dlg.get("delegate_user_id") != ctx.user_id:
                continue
            dlg_plant = dlg.get("plant_id") or ""
            if dlg_plant and plant_id and dlg_plant != plant_id:
                continue
            v_from = (dlg.get("valid_from") or "")[:10]
            v_to = (dlg.get("valid_to") or "")[:10]
            if (v_from and today < v_from) or (v_to and today > v_to):
                continue
            scope = (dlg.get("scope") or "all_assigned_approvals").strip().lower()
            if scope not in ("all_assigned_approvals", subject_type.lower(), action.lower()):
                continue
            delegator_id = dlg.get("delegator_user_id") or ""
            if requester_id and delegator_id == requester_id:
                continue
            if assigned_user_id and delegator_id == assigned_user_id:
                return True
            if not assigned_user_id and delegator_id:
                delegator_row = self.store.users_by_id.get(delegator_id)
                if delegator_row and (delegator_row.get("role") or "").strip().lower() == required_role.strip().lower():
                    return True
        return False

    def _authorize_approval_actor(
        self,
        approval: CsvRow,
        active_step: Optional[CsvRow],
        ctx: RequestContext,
    ) -> None:
        if ctx.auth_kind == "service_jwt":
            raise HttpError(
                403,
                "SERVICE_APPROVAL_FORBIDDEN",
                "Service accounts are prohibited from making human approval decisions.",
            )

        apr_id = approval["approval_id"]
        requester_id = (
            str(approval.get("requester_user_id") or "").strip()
            or self._approval_requesters.get(apr_id)
        )
        if requester_id and ctx.user_id == requester_id:
            raise HttpError(
                403,
                "SEPARATION_OF_DUTIES_VIOLATION",
                "Separation of duties: request creator cannot approve or reject their own request.",
            )

        if "system.all" in ctx.permissions:
            return

        required_role = (active_step.get("approver_role") if active_step else "") or ""
        assigned_user_id = (
            (active_step.get("approver_user_id") if active_step else None)
            or approval.get("approver_user_id")
            or ""
        )
        if not required_role:
            return

        if self._user_matches_required_role(ctx, required_role):
            return

        if self._is_valid_delegate(
            ctx=ctx,
            assigned_user_id=assigned_user_id,
            required_role=required_role,
            subject_type=approval.get("subject_type", ""),
            plant_id=approval.get("plant_id", ""),
            requester_id=requester_id,
        ):
            return

        raise HttpError(
            403,
            "APPROVAL_AUTHORITY_DENIED",
            f'Role "{ctx.role}" lacks DoA authority "{required_role}" for {approval.get("approval_level", "L1")} approval.',
        )

    def escalate_overdue_approval(self, approval_id: str, ctx: RequestContext) -> Dict[str, Any]:
        with self._distributed_lock(
            [f"approval:{ctx.tenant_id}:{approval_id}"],
            refresh_tables=["approval_requests", "approval_steps", "doa_policies"],
            row_locks=[("approval_requests", approval_id)],
        ):
            approval = (
            self.store.get_tenant_row("approval_requests", approval_id, ctx.tenant_id)
            if ctx and ctx.tenant_id and hasattr(self.store, "get_tenant_row")
            else self.store.approvals_by_id.get(approval_id)
        )
            if not approval:
                raise HttpError(404, "APPROVAL_NOT_FOUND", f"Approval request {approval_id} not found.")
            assert_entity_scope(ctx, approval, f"Approval {approval_id}")
            if approval.get("status") != "pending":
                raise HttpError(409, "APPROVAL_ALREADY_DECIDED", f"Approval {approval_id} is not pending.")

            now = self._now_str()
            due_at = approval.get("due_at") or ""
            if not due_at or due_at >= now:
                raise HttpError(409, "APPROVAL_NOT_OVERDUE", f"Approval {approval_id} is not overdue yet.")

            subj_type = approval.get("subject_type", "")
            sla = next(
                (
                    s for s in self.store.get_table("sla_policies")
                    if s.get("tenant_id") == ctx.tenant_id and s.get("task_type") == subj_type
                ),
                None,
            )
            escalation_role = (sla.get("escalation_role") if sla else None) or "plant_head"
            current_level = str(approval.get("approval_level") or "L1").strip()
            existing_escalated_at = str(approval.get("escalated_at") or "").strip()
            existing_escalated_level = str(approval.get("escalated_level") or "").strip()

            if existing_escalated_at and (not existing_escalated_level or existing_escalated_level == current_level):
                return {
                    "id": approval_id,
                    "status": "ACTIONABLE",
                    "escalatedAt": existing_escalated_at,
                    "escalationRole": escalation_role,
                    "escalationLevel": current_level,
                    "idempotentReplay": True,
                    "version": self.store.get_version(f"approval:{approval_id}"),
                }

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                recorder = getattr(self.store.persistence, "record_approval_escalation", None)
                if recorder is not None and not recorder(approval_id, current_level, ctx.tenant_id, now):
                    return {
                        "id": approval_id,
                        "status": "ACTIONABLE",
                        "escalatedAt": str(approval.get("escalated_at") or now),
                        "escalationRole": escalation_role,
                        "escalationLevel": current_level,
                        "idempotentReplay": True,
                        "version": self.store.get_version(f"approval:{approval_id}"),
                    }
                next_apr: CsvRow = {
                    **approval,
                    "escalated_at": now,
                    "escalated_level": current_level,
                    "updated_at": now,
                }
                tx.upsert("approval_requests", next_apr, approval)
                version = tx.bump_version(f"approval:{approval_id}")
                tx.on_after_commit(
                    lambda: self.store.approvals_by_id.__setitem__(
                        approval_id,
                        self.store.get_live_row("approval_requests", approval_id) or next_apr,
                    )
                )
                return {
                    "id": approval_id,
                    "status": "ACTIONABLE",
                    "escalatedAt": next_apr["escalated_at"],
                    "escalationRole": escalation_role,
                    "escalationLevel": current_level,
                    "idempotentReplay": False,
                    "version": version,
                }

            return self.store.run_transaction(self._actor(ctx), "ESCALATE_APPROVAL", _tx_fn)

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
        with self._distributed_lock(
            [f"approval:{ctx.tenant_id}:{approval_id}"],
            refresh_tables=[
                "approval_requests",
                "approval_steps",
                "doa_policies",
                "customer_orders",
                "customer_order_items",
                "order_status_history",
                "order_changes",
                "order_fulfilment_schedules",
                "shipments",
                "shipment_packages",
                "transfer_proposals",
                "purchase_orders",
                "workflows",
                "workflow_tasks",
                "workflow_events",
            ],
            row_locks=[("approval_requests", approval_id)],
        ):
            return self._decide_approval_locked(approval_id, payload, ctx)

    def _decide_approval_locked(
        self,
        approval_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
    ) -> Dict[str, Any]:
        approval = (
            self.store.get_tenant_row("approval_requests", approval_id, ctx.tenant_id)
            if ctx and ctx.tenant_id and hasattr(self.store, "get_tenant_row")
            else self.store.approvals_by_id.get(approval_id)
        )
        if not approval:
            raise HttpError(404, "APPROVAL_NOT_FOUND", f"Approval request {approval_id} not found.")
        assert_entity_scope(ctx, approval, f"Approval {approval_id}")

        decision = str(payload.get("decision") or "")
        reason = str(payload.get("reason") or "")
        expected_version = payload.get("expectedVersion")
        idempotency_key = payload.get("idempotencyKey")

        if decision not in ("APPROVE", "REJECT", "REQUEST_INFO"):
            raise HttpError(400, "INVALID_DECISION", f'Unsupported approval decision "{decision}".')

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

        steps = sorted(
            self.store.approval_steps_by_approval_id.get(approval_id, []),
            key=lambda s: int(s.get("sequence") or 1),
        )
        pending_steps = [s for s in steps if s.get("status") == "pending"]
        active_step = pending_steps[0] if pending_steps else None

        if decision in ("APPROVE", "REJECT"):
            self._authorize_approval_actor(approval, active_step, ctx)
        elif ctx.auth_kind == "service_jwt":
            raise HttpError(403, "SERVICE_APPROVAL_FORBIDDEN", "Service accounts cannot decide approvals.")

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

            updated_steps_map: Dict[str, CsvRow] = {}
            is_final_approval = False

            if decision == "REQUEST_INFO":
                next_status = "info_requested"
                next_level = approval.get("approval_level", "L1")
                next_approver = approval.get("approver_user_id", "")
                next_response_at = now
            elif decision == "REJECT":
                next_status = "rejected"
                next_level = approval.get("approval_level", "L1")
                next_approver = approval.get("approver_user_id", "")
                next_response_at = now
                if active_step:
                    next_step: CsvRow = {
                        **active_step,
                        "status": "rejected",
                        "approver_user_id": ctx.user_id,
                        "decided_at": now,
                        "updated_at": now,
                    }
                    tx.upsert("approval_steps", next_step, active_step)
                    updated_steps_map[active_step["approval_step_id"]] = next_step
            else:
                # APPROVE
                if active_step:
                    next_step = {
                        **active_step,
                        "status": "approved",
                        "approver_user_id": ctx.user_id,
                        "decided_at": now,
                        "updated_at": now,
                    }
                    tx.upsert("approval_steps", next_step, active_step)
                    updated_steps_map[active_step["approval_step_id"]] = next_step

                remaining_pending = pending_steps[1:] if pending_steps else []
                if remaining_pending:
                    next_step_pending = remaining_pending[0]
                    next_status = "pending"
                    next_level = next_step_pending.get("approval_level", "L2")
                    next_approver = next_step_pending.get("approver_user_id") or approval.get("approver_user_id", "")
                    next_response_at = ""
                else:
                    next_status = "approved"
                    next_level = approval.get("approval_level", "L1")
                    next_approver = approval.get("approver_user_id", "")
                    next_response_at = now
                    is_final_approval = True

            next_approval: CsvRow = {
                **approval,
                "status": next_status,
                "approval_level": next_level,
                "approver_user_id": next_approver,
                "decision_reason": reason or f"Decided by {ctx.role}",
                "response_at": next_response_at,
                "updated_at": now,
            }
            tx.upsert("approval_requests", next_approval, approval)

            subj_type = approval.get("subject_type", "")
            subj_id = approval.get("subject_id", "")

            # Subject state propagation strictly on final approval or rejection
            if is_final_approval:
                if subj_type in ("order_promise", "discount_exception"):
                    ord_row = self.store.orders_by_id.get(subj_id)
                    task_id_str = str(approval.get("task_id") or "")
                    if ord_row and not task_id_str.startswith("FPR-"):
                        next_ord: CsvRow = {
                            **ord_row,
                            "status": "promised",
                            "promised_date": ord_row.get("promised_date") or ord_row.get("requested_date", ""),
                            "updated_at": now,
                        }
                        tx.upsert("customer_orders", next_ord, ord_row)
                        tx.bump_version(f"order:{ord_row['order_id']}")
                        tx.on_after_commit(
                            lambda: self.store.orders_by_id.__setitem__(
                                ord_row["order_id"],
                                self.store.get_live_row("customer_orders", ord_row["order_id"]) or next_ord,
                            )
                        )
                    if task_id_str.startswith("FPR-"):
                        chg_row = next(
                            (
                                c for c in self.store.order_changes_by_order_id.get(subj_id, [])
                                if c.get("change_id") == task_id_str and c.get("tenant_id") == ctx.tenant_id
                            ),
                            None,
                        )
                        if chg_row:
                            prop_data = _safe_json_parse(chg_row.get("new_value"))
                            if isinstance(prop_data, dict) and prop_data.get("status") == "PENDING_APPROVAL":
                                remaining_by_item = self._remaining_eligible_by_order_item(
                                    subj_id, ctx.tenant_id, exclude_proposal_id=task_id_str
                                )
                                proposed_by_item: Dict[str, float] = {}
                                for sp in prop_data.get("splits", []):
                                    iid = str(sp.get("orderItemId") or "")
                                    proposed_by_item[iid] = proposed_by_item.get(iid, 0.0) + _num(sp.get("quantity"))
                                for iid, prop_qty in proposed_by_item.items():
                                    rem_qty = remaining_by_item.get(iid, 0.0)
                                    if prop_qty > rem_qty + 1e-6:
                                        raise HttpError(
                                            409,
                                            "FULFILMENT_QUANTITY_EXCEEDED",
                                            f"Proposal {task_id_str} quantity {self._qty_out(prop_qty)} for item {iid} exceeds remaining eligible quantity {self._qty_out(rem_qty)}.",
                                        )
                                next_prop = {
                                    **prop_data,
                                    "status": "APPROVED",
                                    "approvedBy": ctx.user_id,
                                    "approvedAt": now,
                                }
                                next_chg = {**chg_row, "new_value": json.dumps(next_prop), "updated_at": now}
                                tx.upsert("order_changes", next_chg, chg_row)
                                sched_seq = self._next_seq_number("order_fulfilment_schedules", "schedule_id", "SCH-")
                                created_scheds: List[CsvRow] = []
                                for idx, sp in enumerate(prop_data.get("splits", [])):
                                    sid = f"SCH-{sched_seq + idx:06d}"
                                    sc_row: CsvRow = {
                                        "schedule_id": sid,
                                        "order_item_id": str(sp.get("orderItemId") or ""),
                                        "order_id": subj_id,
                                        "shipment_id": "",
                                        "planned_quantity": self._fmt_qty(_num(sp.get("quantity"))),
                                        "requested_date": str(sp.get("requestedDate") or ""),
                                        "approved_date": now[:10],
                                        "status": "planned",
                                        "tenant_id": ctx.tenant_id,
                                        "plant_id": approval.get("plant_id", ""),
                                        "created_at": now,
                                        "updated_at": now,
                                    }
                                    tx.upsert("order_fulfilment_schedules", sc_row, None)
                                    created_scheds.append(sc_row)

                                def _after_prop() -> None:
                                    live_c = self.store.get_live_row("order_changes", task_id_str) or next_chg
                                    chg_list = self.store.order_changes_by_order_id.get(subj_id, [])
                                    for i, ec in enumerate(chg_list):
                                        if ec.get("change_id") == task_id_str:
                                            chg_list[i] = live_c
                                    for sc in created_scheds:
                                        self.store.push_group(
                                            self.store.fulfilment_schedules_by_order_id,
                                            subj_id,
                                            self.store.get_live_row("order_fulfilment_schedules", sc["schedule_id"]) or sc,
                                        )

                                tx.on_after_commit(_after_prop)
                elif subj_type == "credit_hold":
                    ord_row = self.store.orders_by_id.get(subj_id)
                    if ord_row:
                        next_ord = {
                            **ord_row,
                            "status": "confirmed" if ord_row.get("status") in ("on_hold", "received") else ord_row.get("status", ""),
                            "updated_at": now,
                        }
                        tx.upsert("customer_orders", next_ord, ord_row)
                        tx.bump_version(f"order:{ord_row['order_id']}")
                        tx.on_after_commit(
                            lambda: self.store.orders_by_id.__setitem__(
                                ord_row["order_id"],
                                self.store.get_live_row("customer_orders", ord_row["order_id"]) or next_ord,
                            )
                        )
                elif subj_type == "transfer_proposal":
                    tr_row = self.store.transfers_by_id.get(subj_id)
                    if tr_row:
                        next_tr: CsvRow = {**tr_row, "status": "approved", "updated_at": now}
                        tx.upsert("transfer_proposals", next_tr, tr_row)
                        tx.bump_version(f"transfer:{subj_id}")
                        tx.on_after_commit(
                            lambda: self.store.transfers_by_id.__setitem__(
                                subj_id,
                                self.store.get_live_row("transfer_proposals", subj_id) or next_tr,
                            )
                        )
                elif subj_type == "purchase_order":
                    po_row = self.store.po_by_id.get(subj_id)
                    if po_row:
                        next_po: CsvRow = {**po_row, "status": "approved", "updated_at": now}
                        tx.upsert("purchase_orders", next_po, po_row)
                        tx.on_after_commit(
                            lambda: self.store.po_by_id.__setitem__(
                                subj_id,
                                self.store.get_live_row("purchase_orders", subj_id) or next_po,
                            )
                        )
                elif subj_type == "shipment_booking":
                    shp_row = self.store.shipments_by_id.get(subj_id)
                    if shp_row:
                        next_shp: CsvRow = {**shp_row, "status": "booked", "updated_at": now}
                        tx.upsert("shipments", next_shp, shp_row)
                        tx.on_after_commit(
                            lambda: self.store.shipments_by_id.__setitem__(
                                subj_id,
                                self.store.get_live_row("shipments", subj_id) or next_shp,
                            )
                        )
                elif subj_type == "debit_note":
                    dn_row = (
                        self.store.get_tenant_row("debit_notes", subj_id, ctx.tenant_id)
                        if hasattr(self.store, "get_tenant_row")
                        else self.store.debit_notes_by_id.get(subj_id)
                    )
                    if dn_row:
                        next_dn: CsvRow = {
                            **dn_row,
                            "status": "approved",
                            "issued_at": dn_row.get("issued_at") or now,
                            "updated_at": now,
                        }
                        tx.upsert("debit_notes", next_dn, dn_row)
                        tx.bump_version(f"debit_note:{subj_id}")
                        tx.on_after_commit(
                            lambda: self.store.debit_notes_by_id.__setitem__(
                                subj_id,
                                self.store.get_live_row("debit_notes", subj_id) or next_dn,
                            )
                        )
            elif decision == "REJECT":
                if subj_type == "order_promise":
                    task_id_str = str(approval.get("task_id") or "")
                    if task_id_str.startswith("FPR-"):
                        chg_row = next(
                            (
                                c for c in self.store.order_changes_by_order_id.get(subj_id, [])
                                if c.get("change_id") == task_id_str and c.get("tenant_id") == ctx.tenant_id
                            ),
                            None,
                        )
                        if chg_row:
                            prop_data = _safe_json_parse(chg_row.get("new_value"))
                            if isinstance(prop_data, dict) and prop_data.get("status") == "PENDING_APPROVAL":
                                next_prop = {
                                    **prop_data,
                                    "status": "REJECTED",
                                    "rejectedBy": ctx.user_id,
                                    "rejectedAt": now,
                                    "rejectionReason": reason,
                                }
                                next_chg = {**chg_row, "new_value": json.dumps(next_prop), "updated_at": now}
                                tx.upsert("order_changes", next_chg, chg_row)

                                def _after_rej_prop() -> None:
                                    live_c = self.store.get_live_row("order_changes", task_id_str) or next_chg
                                    chg_list = self.store.order_changes_by_order_id.get(subj_id, [])
                                    for i, ec in enumerate(chg_list):
                                        if ec.get("change_id") == task_id_str:
                                            chg_list[i] = live_c

                                tx.on_after_commit(_after_rej_prop)
                elif subj_type == "transfer_proposal":
                    tr_row = self.store.transfers_by_id.get(subj_id)
                    if tr_row:
                        next_tr = {**tr_row, "status": "rejected", "updated_at": now}
                        tx.upsert("transfer_proposals", next_tr, tr_row)
                        tx.bump_version(f"transfer:{subj_id}")
                        tx.on_after_commit(
                            lambda: self.store.transfers_by_id.__setitem__(
                                subj_id,
                                self.store.get_live_row("transfer_proposals", subj_id) or next_tr,
                            )
                        )
                elif subj_type == "purchase_order":
                    po_row = self.store.po_by_id.get(subj_id)
                    if po_row:
                        next_po = {**po_row, "status": "rejected", "updated_at": now}
                        tx.upsert("purchase_orders", next_po, po_row)
                        tx.on_after_commit(
                            lambda: self.store.po_by_id.__setitem__(
                                subj_id,
                                self.store.get_live_row("purchase_orders", subj_id) or next_po,
                            )
                        )
                elif subj_type == "shipment_booking":
                    shp_row = self.store.shipments_by_id.get(subj_id)
                    if shp_row:
                        next_shp = {**shp_row, "status": "rejected", "updated_at": now}
                        tx.upsert("shipments", next_shp, shp_row)
                        tx.on_after_commit(
                            lambda: self.store.shipments_by_id.__setitem__(
                                subj_id,
                                self.store.get_live_row("shipments", subj_id) or next_shp,
                            )
                        )
                elif subj_type == "debit_note":
                    dn_row = (
                        self.store.get_tenant_row("debit_notes", subj_id, ctx.tenant_id)
                        if hasattr(self.store, "get_tenant_row")
                        else self.store.debit_notes_by_id.get(subj_id)
                    )
                    if dn_row:
                        next_dn = {**dn_row, "status": "rejected", "updated_at": now}
                        tx.upsert("debit_notes", next_dn, dn_row)
                        tx.bump_version(f"debit_note:{subj_id}")
                        tx.on_after_commit(
                            lambda: self.store.debit_notes_by_id.__setitem__(
                                subj_id,
                                self.store.get_live_row("debit_notes", subj_id) or next_dn,
                            )
                        )

            def _after_apr() -> None:
                self.store.approvals_by_id[approval_id] = (
                    self.store.get_live_row("approval_requests", approval_id) or next_approval
                )
                if updated_steps_map:
                    new_steps: List[CsvRow] = []
                    for orig_st in steps:
                        sid = orig_st["approval_step_id"]
                        if sid in updated_steps_map:
                            new_steps.append(
                                self.store.get_live_row("approval_steps", sid) or updated_steps_map[sid]
                            )
                        else:
                            new_steps.append(orig_st)
                    self.store.approval_steps_by_approval_id[approval_id] = new_steps

            tx.on_after_commit(_after_apr)

            next_version = tx.bump_version(f"approval:{approval_id}")
            result = {
                "id": approval["approval_id"],
                "status": next_status.upper(),
                "approvalLevel": next_level,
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

    @staticmethod
    def _fmt_qty(value: float) -> str:
        rounded = round(float(value), 4)
        return str(int(rounded)) if rounded.is_integer() else str(rounded)

    @staticmethod
    def _qty_out(value: float) -> int | float:
        rounded = round(float(value), 4)
        return int(rounded) if rounded.is_integer() else rounded

    def _find_stock_row(
        self,
        tenant_id: str,
        plant_id: str,
        material_id: str,
        lot_id: str = "",
    ) -> Optional[CsvRow]:
        candidates = [
            r for r in self.store.get_table("inventory_stock")
            if r.get("tenant_id") == tenant_id
            and r.get("plant_id") == plant_id
            and r.get("material_id") == material_id
        ]
        if not candidates:
            return None
        if lot_id:
            for c in candidates:
                if (c.get("lot_id") or "") == lot_id:
                    return c
        return candidates[0]

    def _resolve_grn_line_material(self, line: CsvRow, grn: CsvRow) -> str:
        po_id = grn.get("po_id", "")
        po_line_id = line.get("po_line_id", "")
        po_lines = self.store.po_lines_by_po_id.get(po_id, [])
        for pl in po_lines:
            if pl.get("po_line_id") == po_line_id and pl.get("material_id"):
                return str(pl["material_id"])
        if po_lines and po_lines[0].get("material_id"):
            return str(po_lines[0]["material_id"])
        raise HttpError(
            400,
            "GRN_MATERIAL_UNRESOLVED",
            f"Unable to resolve material for GRN {grn.get('grn_id')} / PO {po_id}.",
        )

    def release_quarantine(
        self,
        grn_id: str,
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
        released_qty: Optional[float] = None,
    ) -> Dict[str, Any]:
        with self._distributed_lock(
            [f"qms:{ctx.tenant_id}:{grn_id}", f"stock-tenant:{ctx.tenant_id}"],
            refresh_tables=["goods_receipts", "grn_lines", "qc_inspections", "inventory_stock", "inventory_movements"],
            row_locks=[("goods_receipts", grn_id)],
        ):
            grn = self.store.grns_by_id.get(grn_id)
            if not grn:
                raise HttpError(404, "GRN_NOT_FOUND", f"Receipt {grn_id} not found.")
            assert_entity_scope(ctx, grn, f"GRN {grn_id}")

            if released_qty is not None and (not isinstance(released_qty, (int, float)) or released_qty <= 0):
                raise HttpError(400, "INVALID_RELEASE_QTY", "releasedQty must be a positive number.")

            operation = "POST:/inbound/receipts/qms-release"
            request_hash = json.dumps({"grnId": grn_id, "releasedQty": released_qty}, sort_keys=True)
            replayed = self._lookup_idempotent_replay(ctx, operation, grn_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            lines = self.store.grn_lines_by_grn_id.get(grn_id, [])
            eligible_lines: List[Tuple[CsvRow, CsvRow, float, str]] = []
            has_fail_only = False
            for line in lines:
                qc = self.store.qc_by_grn_line_id.get(line["grn_line_id"])
                if not qc:
                    continue
                if qc.get("result") == "fail":
                    has_fail_only = True
                if qc.get("result") == "conditional":
                    held = max(
                        0.0,
                        _num(line.get("qty_received"))
                        - _num(line.get("qty_accepted"))
                        - _num(line.get("qty_rejected")),
                    )
                    if held > 0:
                        mat_id = self._resolve_grn_line_material(line, grn)
                        eligible_lines.append((line, qc, held, mat_id))

            total_held = sum(item[2] for item in eligible_lines)
            if total_held <= 0:
                if grn.get("status") == "accepted" and released_qty is None:
                    return {
                        "id": grn["grn_id"],
                        "qmsDisposition": "PASS",
                        "quarantineReleased": True,
                        "releasedQty": 0,
                        "remainingHeldQty": 0,
                        "alreadyReleased": True,
                    }
                if released_qty is not None:
                    raise HttpError(
                        409,
                        "RELEASE_EXCEEDS_HELD_QTY",
                        f"Requested release {released_qty} exceeds remaining held quantity 0 for {grn_id}.",
                    )
                if has_fail_only or grn.get("status") == "quarantined":
                    raise HttpError(
                        409,
                        "QC_NOT_ELIGIBLE_FOR_RELEASE",
                        f"Receipt {grn_id} has no conditional held quantity eligible for quality release.",
                    )
                return {
                    "id": grn["grn_id"],
                    "qmsDisposition": "PASS",
                    "quarantineReleased": True,
                    "releasedQty": 0,
                    "remainingHeldQty": 0,
                    "alreadyReleased": True,
                }

            target_release = float(released_qty) if released_qty is not None else total_held
            if target_release > total_held + 1e-6:
                raise HttpError(
                    409,
                    "RELEASE_EXCEEDS_HELD_QTY",
                    f"Requested release {self._qty_out(target_release)} exceeds remaining held quantity {self._qty_out(total_held)}.",
                )

            now = self._now_str()
            plant_id = grn.get("plant_id", "")

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                remaining_to_release = target_release
                actual_released = 0.0
                next_lines_map: Dict[str, CsvRow] = {}
                next_qc_map: Dict[str, CsvRow] = {}
                next_mov_seq = self._next_seq_number("inventory_movements", "movement_id", "MOV-")
                mov_idx = 0

                # Track pending stock mutations per stock_id in case multiple lines share a stock row
                pending_stock: Dict[str, CsvRow] = {}
                next_stk_seq = self._next_seq_number("inventory_stock", "stock_id", "STK-")

                for line, qc, line_held, mat_id in eligible_lines:
                    if remaining_to_release <= 1e-6:
                        break
                    line_release = min(line_held, remaining_to_release)
                    remaining_to_release -= line_release
                    actual_released += line_release

                    stock_row = self._find_stock_row(ctx.tenant_id, plant_id, mat_id, line.get("lot_id") or "")
                    if stock_row is None:
                        raise HttpError(
                            409,
                            "STOCK_BUCKET_INSUFFICIENT",
                            f"No inventory_stock record found for {mat_id} at plant {plant_id}.",
                        )
                    stock_key = stock_row["stock_id"]
                    base_stock = pending_stock.get(stock_key, stock_row)
                    current_qc_hold = _num(base_stock.get("qc_hold"))
                    if current_qc_hold + 1e-6 < line_release:
                        raise HttpError(
                            409,
                            "STOCK_BUCKET_INSUFFICIENT",
                            f"Inventory qc_hold ({self._qty_out(current_qc_hold)}) is less than release qty ({self._qty_out(line_release)}).",
                        )

                    new_qc_hold = max(0.0, current_qc_hold - line_release)
                    new_on_hand = _num(base_stock.get("on_hand")) + line_release
                    updated_stock: CsvRow = {
                        **base_stock,
                        "qc_hold": self._fmt_qty(new_qc_hold),
                        "on_hand": self._fmt_qty(new_on_hand),
                        "updated_at": now,
                    }
                    pending_stock[stock_key] = updated_stock
                    tx.upsert("inventory_stock", updated_stock, stock_row)

                    new_qty_accepted = _num(line.get("qty_accepted")) + line_release
                    next_line: CsvRow = {
                        **line,
                        "qty_accepted": self._fmt_qty(new_qty_accepted),
                        "updated_at": now,
                    }
                    tx.upsert("grn_lines", next_line, line)
                    next_lines_map[line["grn_line_id"]] = next_line

                    line_remaining_held = max(0.0, line_held - line_release)
                    if line_remaining_held <= 1e-6:
                        next_qc: CsvRow = {**qc, "result": "pass", "updated_at": now}
                        tx.upsert("qc_inspections", next_qc, qc)
                        next_qc_map[line["grn_line_id"]] = next_qc

                    mov: CsvRow = {
                        "movement_id": f"MOV-{next_mov_seq + mov_idx:07d}",
                        "material_id": mat_id,
                        "location_id": updated_stock.get("location_id", ""),
                        "lot_id": line.get("lot_id") or "",
                        "movement_type": "QMS_RELEASE_TO_USABLE",
                        "quantity": self._fmt_qty(line_release),
                        "reference": grn_id,
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": now,
                        "updated_at": now,
                    }
                    tx.upsert("inventory_movements", mov, None)
                    mov_idx += 1

                remaining_total_held = max(0.0, total_held - actual_released)
                next_grn_status = "accepted" if remaining_total_held <= 1e-6 else "partially_accepted"
                next_grn: CsvRow = {**grn, "status": next_grn_status, "updated_at": now}
                tx.upsert("goods_receipt_notes", next_grn, grn)

                def _after() -> None:
                    self.store.grns_by_id[grn_id] = self.store.get_live_row("goods_receipt_notes", grn_id) or next_grn
                    updated_lines: List[CsvRow] = []
                    for orig_line in lines:
                        lid = orig_line["grn_line_id"]
                        if lid in next_lines_map:
                            updated_lines.append(self.store.get_live_row("grn_lines", lid) or next_lines_map[lid])
                        else:
                            updated_lines.append(orig_line)
                    self.store.grn_lines_by_grn_id[grn_id] = updated_lines
                    for lid, nqc in next_qc_map.items():
                        self.store.qc_by_grn_line_id[lid] = self.store.get_live_row("qc_inspections", nqc["inspection_id"]) or nqc

                tx.on_after_commit(_after)

                result = {
                    "id": grn["grn_id"],
                    "qmsDisposition": "PASS" if remaining_total_held <= 1e-6 else "QUARANTINE",
                    "quarantineReleased": True,
                    "releasedQty": self._qty_out(actual_released),
                    "remainingHeldQty": self._qty_out(remaining_total_held),
                    "status": next_grn_status,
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
        with self._distributed_lock(
            [f"exception:{ctx.tenant_id}:{exception_id}"],
            refresh_tables=["workflow_exceptions"],
            row_locks=[("workflow_exceptions", exception_id)],
        ):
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
                tx.on_after_commit(
                    lambda: self.store.workflow_exceptions_by_id.__setitem__(
                        exception_id,
                        self.store.get_live_row("workflow_exceptions", exception_id) or next_row,
                    )
                )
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
            (
                t
                for t in tasks
                if (t.get("task_id") == task_id or t.get("workflow_id") == task_id)
                and (not t.get("tenant_id") or t.get("tenant_id") == ctx.tenant_id)
            ),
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
            (
                d
                for d in self.store.get_table("approval_delegations")
                if d.get("delegation_id") == delegation_id
                and (not d.get("tenant_id") or d.get("tenant_id") == ctx.tenant_id)
            ),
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
        with self._distributed_lock(
            [f"rfq-create:{ctx.tenant_id}:{plant_id}:{material_id}"],
            refresh_tables=["rfqs", "rfq_suppliers", "supplier_quotes", "suppliers"],
        ):
            return self._create_rfq_locked(payload, plant_id, ctx)

    def _create_rfq_locked(self, payload: Dict[str, Any], plant_id: str, ctx: RequestContext) -> Dict[str, Any]:
        material_id = payload.get("materialId")
        quantity = payload.get("quantity")
        deadline = payload.get("deadline")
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
            self._rfq_material_hints[rfq_id] = (str(material_id), float(quantity))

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
        with self._distributed_lock(
            [f"award:{ctx.tenant_id}:{rfq_id}"],
            refresh_tables=[
                "rfqs",
                "rfq_suppliers",
                "supplier_quotes",
                "award_decisions",
                "purchase_orders",
                "po_lines",
                "approval_requests",
                "approval_steps",
                "doa_policies",
            ],
            row_locks=[("rfqs", rfq_id)] if rfq_id else (),
        ):
            return self._create_award_decision_locked(payload, ctx)

    def _create_award_decision_locked(self, payload: Dict[str, Any], ctx: RequestContext) -> Dict[str, Any]:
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

            hint = self._rfq_material_hints.get(rfq_id)
            po_material_id = hint[0] if hint else "MAT-0001"
            po_line_qty = hint[1] if hint else _num(award_row.get("awarded_quantity"), 1000.0)
            po_total_cost = _num(quote.get("landed_cost")) * 1000.0
            po_id = f"PO-{self._next_seq_number('purchase_orders', 'po_id', 'PO-'):06d}"

            po_apr_row, po_step_rows = self._stage_centralized_approval(
                tx,
                subject_type="purchase_order",
                subject_id=po_id,
                amount=po_total_cost,
                plant_id=rfq.get("plant_id", ""),
                ctx=ctx,
                task_id=award_id,
                now=now,
            )
            po_apr_id = po_apr_row["approval_id"]
            self._approval_requesters[po_apr_id] = ctx.user_id

            po_row: CsvRow = {
                "po_id": po_id,
                "rfq_id": rfq_id,
                "supplier_id": quote.get("supplier_id", ""),
                "budget_id": "BUD-0001",
                "approval_id": po_apr_id,
                "total_cost": str(po_total_cost),
                "currency_code": quote.get("currency_code") or "INR",
                "status": "pending_approval",
                "tenant_id": ctx.tenant_id,
                "plant_id": rfq.get("plant_id", ""),
                "created_at": now,
                "updated_at": now,
            }
            tx.upsert("purchase_orders", po_row, None)

            po_line_id = f"POL-{self._next_seq_number('purchase_order_lines', 'po_line_id', 'POL-'):06d}"
            po_line_row: CsvRow = {
                "po_line_id": po_line_id,
                "po_id": po_id,
                "material_id": po_material_id,
                "quantity": self._fmt_qty(po_line_qty),
                "unit_price": str(_num(quote.get("landed_cost"))),
                "promised_date": str(quote.get("valid_until") or now[:10]),
                "tenant_id": ctx.tenant_id,
                "plant_id": rfq.get("plant_id", ""),
                "created_at": now,
                "updated_at": now,
            }
            tx.upsert("purchase_order_lines", po_line_row, None)

            def _after() -> None:
                live_award = self.store.get_live_row("award_decisions", award_id) or award_row
                live_po = self.store.get_live_row("purchase_orders", po_id) or po_row
                live_po_line = self.store.get_live_row("purchase_order_lines", po_line_id) or po_line_row
                live_apr = self.store.get_live_row("approval_requests", po_apr_id) or po_apr_row
                live_steps = [
                    self.store.get_live_row("approval_steps", sr["approval_step_id"]) or sr
                    for sr in po_step_rows
                ]
                self.store.push_group(self.store.awards_by_rfq_id, rfq_id, live_award)
                self.store.po_by_id[po_id] = live_po
                self.store.push_group(self.store.po_lines_by_po_id, po_id, live_po_line)
                self.store.approvals_by_id[po_apr_id] = live_apr
                self.store.push_group(self.store.approvals_by_subject_id, po_id, live_apr)
                self.store.approval_steps_by_approval_id[po_apr_id] = live_steps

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
        with self._distributed_lock(
            [f"po:{ctx.tenant_id}:{po_id}"],
            refresh_tables=["purchase_orders", "approval_requests", "approval_steps", "doa_policies"],
            row_locks=[("purchase_orders", po_id)],
        ):
            return self._approve_purchase_order_locked(po_id, ctx)

    def _approve_purchase_order_locked(self, po_id: str, ctx: RequestContext) -> Dict[str, Any]:
        po = (
            self.store.get_tenant_row("purchase_orders", po_id, ctx.tenant_id)
            if ctx and ctx.tenant_id and hasattr(self.store, "get_tenant_row")
            else self.store.po_by_id.get(po_id)
        )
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

        apr = (
            self.store.get_tenant_row("approval_requests", po.get("approval_id", ""), ctx.tenant_id)
            if ctx and ctx.tenant_id and hasattr(self.store, "get_tenant_row")
            else self._in_tenant(self.store.approvals_by_id.get(po.get("approval_id", "")), ctx)
        )
        if not apr:
            candidates = [
                a for a in self.store.approvals_by_subject_id.get(po_id, [])
                if a.get("tenant_id") == ctx.tenant_id and a.get("subject_type") == "purchase_order"
            ]
            apr = candidates[-1] if candidates else None

        if not apr:
            now = self._now_str()

            def _create_po_apr(tx: StoreTransaction) -> str:
                apr_row, step_rows = self._stage_centralized_approval(
                    tx,
                    subject_type="purchase_order",
                    subject_id=po_id,
                    amount=_num(po.get("total_cost")),
                    plant_id=po.get("plant_id", ""),
                    ctx=ctx,
                    task_id=po.get("rfq_id") or po_id,
                    now=now,
                    requester_user_id="",
                )
                aid = apr_row["approval_id"]
                tx.upsert("purchase_orders", {**po, "approval_id": aid, "updated_at": now}, po)

                def _after_c() -> None:
                    self.store.approvals_by_id[aid] = apr_row
                    self.store.push_group(self.store.approvals_by_subject_id, po_id, apr_row)
                    self.store.approval_steps_by_approval_id[aid] = step_rows
                    self.store.po_by_id[po_id] = {**po, "approval_id": aid, "updated_at": now}

                tx.on_after_commit(_after_c)
                return aid

            apr_id = self.store.run_transaction(self._actor(ctx), "CREATE_PO_APPROVAL", _create_po_apr)
        else:
            apr_id = apr["approval_id"]

        apr_res = self.decide_approval(
            apr_id,
            {
                "decision": "APPROVE",
                "reason": f"PO approved by {ctx.role}",
                "expectedVersion": self.store.get_version(f"approval:{apr_id}"),
            },
            ctx,
        )
        updated_po = self.store.po_by_id.get(po_id) or po
        return {
            "poId": po_id,
            "status": updated_po.get("status", "pending_approval"),
            "approvalId": apr_id,
            "approvalStatus": apr_res["status"],
            "approvalLevel": apr_res.get("approvalLevel", "L1"),
            "approvedBy": ctx.user_id,
            "approvedAt": apr_res.get("responseAt") or self._now_str(),
        }

    def record_receipt(
        self,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        po_id = payload.get("poId")
        received_qty = payload.get("receivedQty")
        if not po_id or not (isinstance(received_qty, (int, float)) and received_qty > 0):
            raise HttpError(400, "INVALID_GRN", "poId and positive receivedQty are required.")

        po_id_str = str(po_id).strip()
        with self._distributed_lock(
            [f"grn-po:{ctx.tenant_id}:{po_id_str}", f"stock-tenant:{ctx.tenant_id}"],
            refresh_tables=[
                "purchase_orders",
                "po_lines",
                "goods_receipts",
                "grn_lines",
                "qc_inspections",
                "inventory_stock",
                "inventory_movements",
            ],
            row_locks=[("purchase_orders", po_id_str)],
        ):
            operation = "POST:/inbound/receipts"
            request_hash = json.dumps(
                {
                    "poId": po_id_str,
                    "poLineId": payload.get("poLineId"),
                    "materialId": payload.get("materialId"),
                    "receivedQty": received_qty,
                    "rejectedQty": payload.get("rejectedQty"),
                    "qcResult": payload.get("qcResult"),
                    "passedQty": payload.get("passedQty"),
                    "conditionalQty": payload.get("conditionalQty"),
                    "failedQty": payload.get("failedQty"),
                    "plantId": payload.get("plantId"),
                },
                sort_keys=True,
            )
            replayed = self._lookup_idempotent_replay(ctx, operation, po_id_str, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            existing_po = (
                (
                    self.store.get_tenant_row("purchase_orders", po_id_str, ctx.tenant_id)
                    or self.store.po_by_id.get(po_id_str)
                )
                if ctx and ctx.tenant_id and hasattr(self.store, "get_tenant_row")
                else self.store.po_by_id.get(po_id_str)
            )
            if not existing_po:
                raise HttpError(404, "PO_NOT_FOUND", f"Purchase Order {po_id_str} not found.")
            assert_entity_scope(ctx, existing_po, f"Purchase Order {po_id_str}")

            plant_id = str(
                payload.get("plantId")
                or existing_po.get("plant_id")
                or ctx.plant_id
                or (ctx.allowed_plants[0] if ctx.allowed_plants else "P01")
            )
            assert_plant_access(ctx, plant_id, f"Plant {plant_id}")
            if existing_po.get("plant_id") and existing_po.get("plant_id") != plant_id:
                raise HttpError(
                    403,
                    "PLANT_SCOPE_MISMATCH",
                    f"Purchase Order {po_id_str} belongs to plant {existing_po.get('plant_id')}, not {plant_id}.",
                )

            po_lines = [
                pl
                for pl in self.store.po_lines_by_po_id.get(po_id_str, [])
                if not pl.get("tenant_id") or pl.get("tenant_id") == ctx.tenant_id
            ]
            if not po_lines:
                raise HttpError(400, "PO_LINE_NOT_FOUND", f"Purchase Order {po_id_str} has no PO lines.")

            requested_po_line_id = payload.get("poLineId")
            requested_material_id = payload.get("materialId")
            po_line: Optional[CsvRow] = None
            if requested_po_line_id:
                po_line = next((l for l in po_lines if l.get("po_line_id") == str(requested_po_line_id)), None)
                if not po_line:
                    raise HttpError(
                        404,
                        "PO_LINE_NOT_FOUND",
                        f"PO line {requested_po_line_id} not found on Purchase Order {po_id_str}.",
                    )
            elif requested_material_id:
                po_line = next((l for l in po_lines if l.get("material_id") == str(requested_material_id)), None)
                if not po_line:
                    raise HttpError(
                        400,
                        "INVALID_GRN_MATERIAL",
                        f"Material {requested_material_id} is not on Purchase Order {po_id_str}.",
                    )
            else:
                po_line = po_lines[0]

            po_line_id = str(po_line["po_line_id"])
            material_id = str(po_line.get("material_id") or "")
            mat_row = (
                self.store.get_tenant_row("materials", material_id, ctx.tenant_id, include_global=True)
                if material_id and hasattr(self.store, "get_tenant_row")
                else self.store.materials_by_id.get(material_id)
            )
            if not material_id or not mat_row:
                raise HttpError(400, "INVALID_MATERIAL", f"Material {material_id or 'UNKNOWN'} does not exist.")

            ordered_qty = _num(po_line.get("quantity"))
            already_received = sum(
                _num(gl.get("qty_received"))
                for gl in self.store.get_table("grn_lines")
                if gl.get("po_line_id") == po_line_id and gl.get("tenant_id") == ctx.tenant_id
            )
            if ordered_qty > 0 and already_received + float(received_qty) > ordered_qty + 1e-6:
                raise HttpError(
                    409,
                    "PO_LINE_OVER_RECEIPT",
                    f"Receipt qty {received_qty} exceeds remaining open PO line quantity ({self._qty_out(max(0.0, ordered_qty - already_received))}).",
                )

            has_explicit_split = any(k in payload for k in ("passedQty", "conditionalQty", "failedQty"))
            if has_explicit_split:
                passed_qty = float(payload.get("passedQty") or 0)
                conditional_qty = float(payload.get("conditionalQty") or 0)
                failed_qty = float(payload.get("failedQty") or 0)
                if passed_qty < 0 or conditional_qty < 0 or failed_qty < 0:
                    raise HttpError(400, "INVALID_QC_QUANTITIES", "QC quantities cannot be negative.")
                if abs((passed_qty + conditional_qty + failed_qty) - float(received_qty)) > 1e-6:
                    raise HttpError(
                        400,
                        "INVALID_QC_QUANTITIES",
                        "passedQty + conditionalQty + failedQty must equal receivedQty.",
                    )
                if conditional_qty > 0:
                    qc_result = "conditional"
                elif failed_qty > 0 and passed_qty == 0:
                    qc_result = "fail"
                else:
                    qc_result = "pass"
            else:
                qc_result = str(payload.get("qcResult") or "pass").strip().lower()
                if qc_result not in ("pass", "conditional", "fail"):
                    raise HttpError(400, "INVALID_QC_RESULT", "qcResult must be pass, conditional, or fail.")
                raw_rejected = float(payload.get("rejectedQty") or 0)
                if raw_rejected < 0 or raw_rejected > float(received_qty) + 1e-6:
                    raise HttpError(400, "INVALID_GRN", "rejectedQty must be between 0 and receivedQty.")
                if qc_result == "pass":
                    passed_qty = float(received_qty) - raw_rejected
                    conditional_qty = 0.0
                    failed_qty = raw_rejected
                elif qc_result == "conditional":
                    passed_qty = 0.0
                    conditional_qty = float(received_qty) - raw_rejected
                    failed_qty = raw_rejected
                else:
                    passed_qty = 0.0
                    conditional_qty = 0.0
                    failed_qty = float(received_qty)

            if conditional_qty > 0 and passed_qty > 0:
                grn_status = "partially_accepted"
            elif conditional_qty > 0 or (failed_qty > 0 and passed_qty == 0):
                grn_status = "quarantined"
            elif failed_qty > 0 and passed_qty > 0:
                grn_status = "partially_accepted"
            else:
                grn_status = "accepted"

            lot_id = str(payload.get("lotId") or "")
            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                grn_id = f"GRN-{self._next_seq_number('goods_receipt_notes', 'grn_id', 'GRN-'):06d}"
                grn_row: CsvRow = {
                    "grn_id": grn_id,
                    "po_id": po_id_str,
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
                    "po_line_id": po_line_id,
                    "lot_id": lot_id,
                    "qty_received": self._fmt_qty(float(received_qty)),
                    "qty_accepted": self._fmt_qty(passed_qty),
                    "qty_rejected": self._fmt_qty(failed_qty),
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
                    "result": qc_result,
                    "defects": str(payload.get("notes") or "Recorded via Inbound Dock Workbench"),
                    "tenant_id": ctx.tenant_id,
                    "plant_id": plant_id,
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("qc_inspections", qc_row, None)

                existing_stock = self._find_stock_row(ctx.tenant_id, plant_id, material_id, lot_id)
                if existing_stock is None:
                    stock_id = f"STK-{self._next_seq_number('inventory_stock', 'stock_id', 'STK-'):06d}"
                    location_id = str(payload.get("locationId") or f"LOC-{plant_id}-RECV")
                    base_stock: CsvRow = {
                        "stock_id": stock_id,
                        "location_id": location_id,
                        "material_id": material_id,
                        "lot_id": lot_id,
                        "on_hand": "0",
                        "allocated": "0",
                        "reserved": "0",
                        "damaged_rejected": "0",
                        "blocked": "0",
                        "qc_hold": "0",
                        "in_transit": "0",
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": now,
                        "updated_at": now,
                    }
                    prev_stock = None
                else:
                    base_stock = existing_stock
                    prev_stock = existing_stock
                    location_id = base_stock.get("location_id", "")

                updated_stock: CsvRow = {
                    **base_stock,
                    "on_hand": self._fmt_qty(_num(base_stock.get("on_hand")) + passed_qty),
                    "qc_hold": self._fmt_qty(_num(base_stock.get("qc_hold")) + conditional_qty),
                    "damaged_rejected": self._fmt_qty(_num(base_stock.get("damaged_rejected")) + failed_qty),
                    "updated_at": now,
                }
                tx.upsert("inventory_stock", updated_stock, prev_stock)

                next_mov_seq = self._next_seq_number("inventory_movements", "movement_id", "MOV-")
                mov_idx = 0
                for mov_type, mov_qty in (
                    ("GRN_RECEIPT_USABLE", passed_qty),
                    ("GRN_RECEIPT_QUARANTINE", conditional_qty),
                    ("GRN_RECEIPT_REJECTED", failed_qty),
                ):
                    if mov_qty > 0:
                        tx.upsert(
                            "inventory_movements",
                            {
                                "movement_id": f"MOV-{next_mov_seq + mov_idx:07d}",
                                "material_id": material_id,
                                "location_id": location_id,
                                "lot_id": lot_id,
                                "movement_type": mov_type,
                                "quantity": self._fmt_qty(mov_qty),
                                "reference": grn_id,
                                "tenant_id": ctx.tenant_id,
                                "plant_id": plant_id,
                                "created_at": now,
                                "updated_at": now,
                            },
                            None,
                        )
                        mov_idx += 1

                def _after() -> None:
                    self.store.grns_by_id[grn_id] = self.store.get_live_row("goods_receipt_notes", grn_id) or grn_row
                    self.store.grn_lines_by_grn_id[grn_id] = [
                        self.store.get_live_row("grn_lines", line_id) or line_row
                    ]
                    self.store.qc_by_grn_line_id[line_id] = (
                        self.store.get_live_row("qc_inspections", insp_id) or qc_row
                    )

                tx.on_after_commit(_after)

                result = {
                    "id": grn_id,
                    "grnNumber": grn_id,
                    "poNumber": grn_row["po_id"],
                    "poLineId": po_line_id,
                    "materialId": material_id,
                    "status": grn_status,
                    "qmsDisposition": (
                        "PASS" if qc_result == "pass" else ("QUARANTINE" if qc_result == "conditional" else "FAIL")
                    ),
                    "receivedQty": received_qty,
                    "passedQty": self._qty_out(passed_qty),
                    "conditionalQty": self._qty_out(conditional_qty),
                    "failedQty": self._qty_out(failed_qty),
                    "discrepancyQty": self._qty_out(failed_qty),
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=po_id_str,
                        request_hash=request_hash,
                        status_code=201,
                        response=result,
                    )
                return result

            return self.store.run_transaction(self._actor(ctx), "RECORD_RECEIPT", _tx_fn)

    @staticmethod
    def _parse_positive_num(raw_val: Any, label: str = "value") -> float:
        if raw_val is None or isinstance(raw_val, bool):
            raise HttpError(400, "INVALID_NUMBER", f"{label} must be a positive number.")
        try:
            num = float(raw_val)
        except (TypeError, ValueError) as exc:
            raise HttpError(400, "INVALID_NUMBER", f"{label} must be a positive number.") from exc
        if num != num or abs(num) == float("inf") or num <= 0:
            raise HttpError(400, "INVALID_NUMBER", f"{label} must be a positive number.")
        return num

    def _is_shipment_booking_approved(self, shp: CsvRow) -> bool:
        status = str(shp.get("status") or "").strip().lower()
        if status in {"booked", "in_transit", "delivered", "failed_delivery", "pod_disputed"}:
            return True
        if status in {"cancelled", "rejected"}:
            return False
        approvals = self.store.approvals_by_subject_id.get(shp.get("shipment_id", ""), [])
        return any(
            a.get("tenant_id") == shp.get("tenant_id")
            and a.get("subject_type") == "shipment_booking"
            and a.get("status") == "approved"
            for a in approvals
        )

    def create_shipment(
        self,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        order_id = str(payload.get("orderId") or "").strip()
        carrier_id = str(payload.get("carrierId") or "").strip()
        packages_raw = payload.get("packages")
        if not order_id or not carrier_id:
            raise HttpError(400, "INVALID_SHIPMENT", "orderId and carrierId are required.")
        if not isinstance(packages_raw, list) or not packages_raw:
            raise HttpError(400, "INVALID_PACKAGES", "packages must be a non-empty list.")

        eta = str(payload.get("eta") or "").strip()
        vehicle_no = str(payload.get("vehicleNo") or "").strip()
        lr_number = str(payload.get("lrNumber") or "").strip()
        tracking_number = str(payload.get("trackingNumber") or "").strip()
        eway_bill_raw = payload.get("ewayBill")

        request_hash = json.dumps(
            {
                "orderId": order_id,
                "carrierId": carrier_id,
                "packages": packages_raw,
                "eta": eta,
                "vehicleNo": vehicle_no,
                "lrNumber": lr_number,
                "trackingNumber": tracking_number,
                "ewayBill": eway_bill_raw,
            },
            sort_keys=True,
        )
        operation = "CREATE_SHIPMENT"
        replayed = self._lookup_idempotent_replay(ctx, operation, order_id, idempotency_key, request_hash)
        if replayed is not None:
            return replayed

        order_row = self.store.orders_by_id.get(order_id)
        if not order_row:
            raise HttpError(404, "ORDER_NOT_FOUND", f"Order {order_id} not found.")
        assert_entity_scope(ctx, order_row, f"Order {order_id}")
        plant_id = str(order_row.get("plant_id") or ctx.plant_id or "")

        order_status = str(order_row.get("status") or "").strip().lower()
        if order_status not in {"confirmed", "in_production", "promised", "partially_shipped", "partially_delivered"}:
            raise HttpError(
                409,
                "ORDER_NOT_READY_FOR_SHIPMENT",
                f"Order {order_id} has status '{order_status}' and is not ready for shipment.",
            )
        feasibility_status = str(order_row.get("feasibility_status") or "").strip().lower()
        if feasibility_status in {"infeasible", "blocked", "credit_hold"}:
            raise HttpError(
                409,
                "ORDER_NOT_READY_FOR_SHIPMENT",
                f"Order {order_id} feasibility status '{feasibility_status}' blocks shipment creation.",
            )

        carrier = self.store.carriers_by_id.get(carrier_id)
        if not carrier:
            raise HttpError(404, "CARRIER_NOT_FOUND", f"Carrier {carrier_id} not found.")
        assert_tenant_access(ctx, carrier.get("tenant_id"), f"Carrier {carrier_id}")
        carrier_plant = str(carrier.get("plant_id") or "").strip()
        if carrier_plant and carrier_plant != plant_id:
            raise HttpError(
                403,
                "PLANT_SCOPE_FORBIDDEN",
                f"Carrier {carrier_id} belongs to plant {carrier_plant}, not {plant_id}.",
            )

        order_items = {
            it["item_id"]: it
            for it in self.store.order_items_by_order_id.get(order_id, [])
            if it.get("tenant_id") == ctx.tenant_id
        }
        order_schedules = {
            sc["schedule_id"]: sc
            for sc in self.store.fulfilment_schedules_by_order_id.get(order_id, [])
            if sc.get("tenant_id") == ctx.tenant_id
        }

        parsed_packages: List[Dict[str, Any]] = []
        requested_by_item: Dict[str, float] = {}
        for pkg in packages_raw:
            if not isinstance(pkg, dict):
                raise HttpError(400, "INVALID_PACKAGES", "Each package entry must be an object.")
            item_id = str(pkg.get("orderItemId") or "").strip()
            item_row = order_items.get(item_id)
            if not item_row:
                raise HttpError(
                    400,
                    "INVALID_PACKAGE_ITEM",
                    f"Order item '{item_id}' does not belong to order {order_id}.",
                )
            qty = self._parse_positive_num(pkg.get("quantity"), "package quantity")
            product_id = str(pkg.get("productId") or item_row.get("product_id") or "").strip()
            if product_id != str(item_row.get("product_id") or "").strip():
                raise HttpError(
                    400,
                    "INVALID_PACKAGE_PRODUCT",
                    f"Package product '{product_id}' does not match order item {item_id} product '{item_row.get('product_id')}'.",
                )
            schedule_id = str(pkg.get("scheduleId") or "").strip()
            if schedule_id:
                sched_row = order_schedules.get(schedule_id)
                if not sched_row or sched_row.get("order_item_id") != item_id:
                    raise HttpError(
                        400,
                        "INVALID_PACKAGE_SCHEDULE",
                        f"Schedule '{schedule_id}' does not match order item {item_id}.",
                    )
            raw_weight = pkg.get("weight")
            weight_val = 0.0
            if raw_weight is not None and str(raw_weight).strip() != "":
                try:
                    weight_val = float(raw_weight)
                except (TypeError, ValueError) as exc:
                    raise HttpError(400, "INVALID_PACKAGE_WEIGHT", "package weight must be a non-negative number.") from exc
                if weight_val < 0 or weight_val != weight_val or abs(weight_val) == float("inf"):
                    raise HttpError(400, "INVALID_PACKAGE_WEIGHT", "package weight must be a non-negative number.")

            requested_by_item[item_id] = requested_by_item.get(item_id, 0.0) + qty
            parsed_packages.append(
                {
                    "order_item_id": item_id,
                    "product_id": product_id,
                    "quantity": qty,
                    "weight": weight_val,
                    "schedule_id": schedule_id,
                }
            )

        ewb_no = ""
        ewb_irn = ""
        ewb_valid_until = ""
        if eway_bill_raw is not None:
            if not isinstance(eway_bill_raw, dict) or not str(eway_bill_raw.get("ewbNo") or "").strip():
                raise HttpError(400, "INVALID_EWAY_BILL", "ewayBill.ewbNo is required when ewayBill is provided.")
            ewb_no = str(eway_bill_raw.get("ewbNo") or "").strip()
            ewb_irn = str(eway_bill_raw.get("irn") or "").strip()
            ewb_valid_until = str(eway_bill_raw.get("validUntil") or "").strip()

        with self._distributed_lock(
            [f"order_ship:{ctx.tenant_id}:{order_id}"],
            refresh_tables=["customer_orders", "customer_order_items", "shipments", "shipment_packages", "order_status_history"],
            row_locks=[("customer_orders", order_id)],
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, order_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            already_shipped_by_item: Dict[str, float] = {}
            for existing_shp in self.store.shipments_by_order_id.get(order_id, []):
                if existing_shp.get("tenant_id") != ctx.tenant_id:
                    continue
                if str(existing_shp.get("status") or "").strip().lower() in {"cancelled", "rejected", "failed_delivery"}:
                    continue
                for existing_pkg in self.store.packages_by_shipment_id.get(existing_shp["shipment_id"], []):
                    iid = str(existing_pkg.get("order_item_id") or "")
                    already_shipped_by_item[iid] = already_shipped_by_item.get(iid, 0.0) + _num(existing_pkg.get("quantity"))

            for item_id, req_qty in requested_by_item.items():
                ordered_qty = _num(order_items[item_id].get("quantity"))
                already_qty = already_shipped_by_item.get(item_id, 0.0)
                if already_qty + req_qty > ordered_qty + 1e-6:
                    raise HttpError(
                        409,
                        "PACKAGE_QUANTITY_EXCEEDED",
                        f"Order item {item_id} only has {self._qty_out(max(0.0, ordered_qty - already_qty))} units remaining to ship.",
                    )

            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                shp_id = f"SHP-{self._next_seq_number('shipments', 'shipment_id', 'SHP-'):06d}"
                shp_row: CsvRow = {
                    "shipment_id": shp_id,
                    "order_id": order_id,
                    "carrier_id": carrier_id,
                    "tracking_number": tracking_number,
                    "dispatch_date": "",
                    "eta": eta,
                    "lr_number": lr_number,
                    "vehicle_no": vehicle_no,
                    "status": "pending_booking",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": plant_id,
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("shipments", shp_row, None)
                tx.set_version(f"shipment:{shp_id}", 1)

                pkg_seq = self._next_seq_number("shipment_packages", "package_id", "PKG-")
                pkg_rows: List[CsvRow] = []
                for idx, pkg in enumerate(parsed_packages):
                    pkg_row: CsvRow = {
                        "package_id": f"PKG-{pkg_seq + idx:06d}",
                        "shipment_id": shp_id,
                        "product_id": pkg["product_id"],
                        "quantity": self._fmt_qty(pkg["quantity"]),
                        "weight": str(pkg["weight"]),
                        "order_item_id": pkg["order_item_id"],
                        "schedule_id": pkg["schedule_id"],
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": now,
                        "updated_at": now,
                    }
                    tx.upsert("shipment_packages", pkg_row, None)
                    pkg_rows.append(pkg_row)

                ewb_row: Optional[CsvRow] = None
                if ewb_no:
                    ewb_id = f"EWB-{self._next_seq_number('eway_bills', 'ewb_id', 'EWB-'):06d}"
                    ewb_row = {
                        "ewb_id": ewb_id,
                        "shipment_id": shp_id,
                        "ewb_no": ewb_no,
                        "irn": ewb_irn,
                        "valid_until": ewb_valid_until,
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": now,
                        "updated_at": now,
                    }
                    tx.upsert("eway_bills", ewb_row, None)

                apr_row, step_rows = self._stage_centralized_approval(
                    tx,
                    subject_type="shipment_booking",
                    subject_id=shp_id,
                    amount=0.0,
                    plant_id=plant_id,
                    ctx=ctx,
                    task_id=order_id,
                    now=now,
                )
                aid = apr_row["approval_id"]

                def _after() -> None:
                    live_shp = self.store.get_live_row("shipments", shp_id) or shp_row
                    self.store.shipments_by_id[shp_id] = live_shp
                    self.store.push_group(self.store.shipments_by_order_id, order_id, live_shp)
                    self.store.packages_by_shipment_id[shp_id] = [
                        self.store.get_live_row("shipment_packages", p["package_id"]) or p
                        for p in pkg_rows
                    ]
                    if ewb_row is not None:
                        self.store.eway_by_shipment_id[shp_id] = (
                            self.store.get_live_row("eway_bills", ewb_row["ewb_id"]) or ewb_row
                        )
                    self.store.approvals_by_id[aid] = self.store.get_live_row("approval_requests", aid) or apr_row
                    self.store.push_group(self.store.approvals_by_subject_id, shp_id, self.store.approvals_by_id[aid])
                    self.store.approval_steps_by_approval_id[aid] = step_rows

                tx.on_after_commit(_after)

                result = {
                    "id": shp_id,
                    "shipmentId": shp_id,
                    "orderId": order_id,
                    "carrierId": carrier_id,
                    "carrierName": carrier.get("name") or carrier_id,
                    "plantId": plant_id,
                    "status": "pending_booking",
                    "truckBookingApproved": False,
                    "approvalId": aid,
                    "packagesCount": len(pkg_rows),
                    "eWayBillNumber": ewb_no or "Pending",
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=order_id,
                        request_hash=request_hash,
                        status_code=201,
                        response=result,
                    )
                return result

            return self.store.run_transaction(self._actor(ctx), operation, _tx_fn)

    def approve_shipment_booking(self, shipment_id: str, ctx: RequestContext) -> Dict[str, Any]:
        shp = self.store.shipments_by_id.get(shipment_id)
        if not shp:
            raise HttpError(404, "SHIPMENT_NOT_FOUND", f"Shipment {shipment_id} not found.")
        assert_entity_scope(ctx, shp, f"Shipment {shipment_id}")
        status = str(shp.get("status") or "").strip().lower()
        if status in ("cancelled", "rejected"):
            raise HttpError(
                409,
                "INVALID_SHIPMENT_STATE",
                f"Shipment {shipment_id} in status '{status}' cannot be approved for booking.",
            )
        if status not in ("planned", "pending_booking"):
            return {
                "shipmentId": shp["shipment_id"],
                "status": shp.get("status", ""),
                "truckBookingApproved": True,
                "approvedBy": ctx.user_id,
                "approvedAt": shp.get("updated_at", ""),
            }

        candidates = [
            a for a in self.store.approvals_by_subject_id.get(shipment_id, [])
            if a.get("tenant_id") == ctx.tenant_id and a.get("subject_type") == "shipment_booking"
        ]
        apr = candidates[-1] if candidates else None
        if not apr:
            now = self._now_str()

            def _create_shp_apr(tx: StoreTransaction) -> str:
                apr_row, step_rows = self._stage_centralized_approval(
                    tx,
                    subject_type="shipment_booking",
                    subject_id=shipment_id,
                    amount=0.0,
                    plant_id=shp.get("plant_id", ""),
                    ctx=ctx,
                    task_id=shp.get("order_id") or shipment_id,
                    now=now,
                    requester_user_id="",
                )
                aid = apr_row["approval_id"]
                tx.on_after_commit(
                    lambda: (
                        self.store.approvals_by_id.__setitem__(aid, apr_row),
                        self.store.push_group(self.store.approvals_by_subject_id, shipment_id, apr_row),
                        self.store.approval_steps_by_approval_id.__setitem__(aid, step_rows),
                    )
                )
                return aid

            apr_id = self.store.run_transaction(self._actor(ctx), "CREATE_SHIPMENT_APPROVAL", _create_shp_apr)
        else:
            apr_id = apr["approval_id"]

        apr_res = self.decide_approval(
            apr_id,
            {
                "decision": "APPROVE",
                "reason": f"Shipment booking approved by {ctx.role}",
                "expectedVersion": self.store.get_version(f"approval:{apr_id}"),
            },
            ctx,
        )
        updated_shp = self.store.shipments_by_id.get(shipment_id) or shp
        return {
            "shipmentId": shipment_id,
            "status": updated_shp.get("status", ""),
            "approvalId": apr_id,
            "truckBookingApproved": apr_res["status"] == "APPROVED",
            "approvedBy": ctx.user_id,
            "approvedAt": apr_res.get("responseAt") or self._now_str(),
        }

    def dispatch_shipment(
        self,
        shipment_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        shp = self.store.shipments_by_id.get(shipment_id)
        if not shp:
            raise HttpError(404, "SHIPMENT_NOT_FOUND", f"Shipment {shipment_id} not found.")
        assert_entity_scope(ctx, shp, f"Shipment {shipment_id}")

        dispatch_date = str(payload.get("dispatchDate") or "").strip() or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        try:
            datetime.strptime(dispatch_date, "%Y-%m-%d")
        except ValueError as exc:
            raise HttpError(400, "INVALID_DISPATCH_DATE", "dispatchDate must be in YYYY-MM-DD format.") from exc

        vehicle_no = str(payload.get("vehicleNo") or shp.get("vehicle_no") or "").strip()
        if not vehicle_no:
            raise HttpError(400, "INVALID_DISPATCH_DETAILS", "vehicleNo is required to dispatch shipment.")
        lr_number = str(payload.get("lrNumber") or shp.get("lr_number") or "").strip()
        eta = str(payload.get("eta") or shp.get("eta") or "").strip()
        location = str(payload.get("location") or f"Plant {shp.get('plant_id') or ''} dock").strip()

        request_hash = json.dumps(
            {
                "shipmentId": shipment_id,
                "dispatchDate": dispatch_date,
                "vehicleNo": vehicle_no,
                "lrNumber": lr_number,
                "eta": eta,
                "location": location,
            },
            sort_keys=True,
        )
        operation = "DISPATCH_SHIPMENT"
        replayed = self._lookup_idempotent_replay(ctx, operation, shipment_id, idempotency_key, request_hash)
        if replayed is not None:
            return replayed

        with self._distributed_lock(
            [f"shipment:{ctx.tenant_id}:{shipment_id}"],
            refresh_tables=["shipments", "tracking_events", "proof_of_delivery", "customer_orders", "order_status_history"],
            row_locks=[("shipments", shipment_id)],
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, shipment_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            live_shp = self.store.shipments_by_id.get(shipment_id) or shp
            status = str(live_shp.get("status") or "").strip().lower()
            if status in ("planned", "pending_booking"):
                raise HttpError(
                    409,
                    "SHIPMENT_NOT_BOOKED",
                    f"Shipment {shipment_id} cannot be dispatched before booking approval (status '{status}').",
                )
            if status != "booked":
                raise HttpError(
                    409,
                    "INVALID_SHIPMENT_STATE",
                    f"Shipment {shipment_id} in status '{status}' cannot be dispatched.",
                )

            approvals = [
                a for a in self.store.approvals_by_subject_id.get(shipment_id, [])
                if a.get("tenant_id") == ctx.tenant_id and a.get("subject_type") == "shipment_booking"
            ]
            if approvals and approvals[-1].get("status") != "approved":
                raise HttpError(
                    409,
                    "SHIPMENT_NOT_BOOKED",
                    f"Shipment {shipment_id} booking approval {approvals[-1].get('approval_id')} is not approved.",
                )

            carrier = self.store.carriers_by_id.get(live_shp.get("carrier_id", ""))
            provider_name = (carrier.get("name") if carrier else None) or live_shp.get("carrier_id", "")
            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                next_shp: CsvRow = {
                    **live_shp,
                    "status": "in_transit",
                    "dispatch_date": dispatch_date,
                    "vehicle_no": vehicle_no,
                    "lr_number": lr_number,
                    "eta": eta,
                    "updated_at": now,
                }
                tx.upsert("shipments", next_shp, live_shp)
                tx.bump_version(f"shipment:{shipment_id}")

                evt_id = f"TRK-{self._next_seq_number('tracking_events', 'event_id', 'TRK-'):07d}"
                evt_row: CsvRow = {
                    "event_id": evt_id,
                    "shipment_id": shipment_id,
                    "location": location,
                    "status": "picked_up",
                    "event_time": now,
                    "source": "dispatch",
                    "provider": provider_name,
                    "received_at": now,
                    "dedupe_key": f"dispatch:{shipment_id}",
                    "eta_type": "predicted",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": live_shp.get("plant_id", ""),
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("tracking_events", evt_row, None)

                def _after() -> None:
                    self.store.shipments_by_id[shipment_id] = (
                        self.store.get_live_row("shipments", shipment_id) or next_shp
                    )
                    self.store.push_group(
                        self.store.tracking_by_shipment_id,
                        shipment_id,
                        self.store.get_live_row("tracking_events", evt_id) or evt_row,
                    )

                tx.on_after_commit(_after)

                result = {
                    "shipmentId": shipment_id,
                    "status": "in_transit",
                    "dispatchDate": dispatch_date,
                    "vehicleNo": vehicle_no,
                    "lrNumber": lr_number,
                    "eta": eta,
                    "initialTrackingEvent": {
                        "eventId": evt_id,
                        "status": "picked_up",
                        "location": location,
                        "eventTime": now,
                        "dedupeKey": evt_row["dedupe_key"],
                    },
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=shipment_id,
                        request_hash=request_hash,
                        status_code=200,
                        response=result,
                    )
                return result

            return self.store.run_transaction(self._actor(ctx), operation, _tx_fn)

    def record_tracking_event(
        self,
        shipment_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        shp = self.store.shipments_by_id.get(shipment_id)
        if not shp:
            raise HttpError(404, "SHIPMENT_NOT_FOUND", f"Shipment {shipment_id} not found.")
        assert_entity_scope(ctx, shp, f"Shipment {shipment_id}")

        location = str(payload.get("location") or "").strip()
        evt_status = str(payload.get("status") or "").strip().lower()
        source = str(payload.get("source") or "").strip()
        provider = str(payload.get("provider") or "").strip()
        event_time = str(payload.get("eventTime") or "").strip()
        received_at = str(payload.get("receivedAt") or "").strip() or self._now_str()
        eta_type = str(payload.get("etaType") or "predicted").strip()

        allowed_evt_statuses = {
            "picked_up",
            "in_transit",
            "out_for_delivery",
            "arrived",
            "delayed",
            "exception",
        }
        if not location or not source or not provider or not event_time:
            raise HttpError(
                400,
                "INVALID_TRACKING_EVENT",
                "location, source, provider, and eventTime are required.",
            )
        if evt_status not in allowed_evt_statuses:
            raise HttpError(
                400,
                "INVALID_TRACKING_STATUS",
                f"Tracking event status '{evt_status}' is not allowed.",
            )

        raw_dedupe = str(payload.get("dedupeKey") or "").strip()
        dedupe_key = raw_dedupe or hashlib.sha256(
            f"{shipment_id}|{evt_status}|{location}|{event_time}|{source}|{provider}".encode("utf-8")
        ).hexdigest()[:16]

        request_hash = json.dumps(
            {
                "shipmentId": shipment_id,
                "location": location,
                "status": evt_status,
                "source": source,
                "provider": provider,
                "eventTime": event_time,
                "dedupeKey": dedupe_key,
            },
            sort_keys=True,
        )
        operation = "RECORD_TRACKING_EVENT"
        replayed = self._lookup_idempotent_replay(ctx, operation, shipment_id, idempotency_key, request_hash)
        if replayed is not None:
            return replayed

        with self._distributed_lock(
            [f"shipment:{ctx.tenant_id}:{shipment_id}"],
            refresh_tables=["shipments", "tracking_events", "proof_of_delivery", "customer_orders", "order_status_history"],
            row_locks=[("shipments", shipment_id)],
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, shipment_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            live_shp = self.store.shipments_by_id.get(shipment_id) or shp
            shp_status = str(live_shp.get("status") or "").strip().lower()
            if shp_status not in {"in_transit", "failed_delivery"}:
                raise HttpError(
                    409,
                    "INVALID_SHIPMENT_STATE",
                    f"Cannot record tracking event for shipment {shipment_id} in status '{shp_status}'.",
                )

            existing_evt = next(
                (
                    e for e in self.store.tracking_by_shipment_id.get(shipment_id, [])
                    if e.get("tenant_id") == ctx.tenant_id and e.get("dedupe_key") == dedupe_key
                ),
                None,
            )
            if existing_evt:
                return {
                    "eventId": existing_evt["event_id"],
                    "shipmentId": shipment_id,
                    "status": existing_evt.get("status", ""),
                    "location": existing_evt.get("location", ""),
                    "eventTime": existing_evt.get("event_time", ""),
                    "receivedAt": existing_evt.get("received_at", ""),
                    "dedupeKey": dedupe_key,
                    "deduplicated": True,
                    "shipmentStatus": live_shp.get("status", ""),
                    "podCreated": False,
                }

            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                evt_id = f"TRK-{self._next_seq_number('tracking_events', 'event_id', 'TRK-'):07d}"
                evt_row: CsvRow = {
                    "event_id": evt_id,
                    "shipment_id": shipment_id,
                    "location": location,
                    "status": evt_status,
                    "event_time": event_time,
                    "source": source,
                    "provider": provider,
                    "received_at": received_at,
                    "dedupe_key": dedupe_key,
                    "eta_type": eta_type,
                    "tenant_id": ctx.tenant_id,
                    "plant_id": live_shp.get("plant_id", ""),
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("tracking_events", evt_row, None)

                tx.on_after_commit(
                    lambda: self.store.push_group(
                        self.store.tracking_by_shipment_id,
                        shipment_id,
                        self.store.get_live_row("tracking_events", evt_id) or evt_row,
                    )
                )

                # GPS / carrier arrival updates tracking history only; never creates POD or marks delivered.
                result = {
                    "eventId": evt_id,
                    "shipmentId": shipment_id,
                    "status": evt_status,
                    "location": location,
                    "eventTime": event_time,
                    "receivedAt": received_at,
                    "dedupeKey": dedupe_key,
                    "deduplicated": False,
                    "shipmentStatus": live_shp.get("status", ""),
                    "podCreated": False,
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=shipment_id,
                        request_hash=request_hash,
                        status_code=201,
                        response=result,
                    )
                return result

            return self.store.run_transaction(self._actor(ctx), operation, _tx_fn)

    def _recompute_order_fulfilment_summary(
        self,
        order_id: str,
        tenant_id: str,
        *,
        override_shipment: Optional[CsvRow] = None,
    ) -> Dict[str, Any]:
        ordered_qty = sum(
            _num(it.get("quantity"))
            for it in self.store.order_items_by_order_id.get(order_id, [])
            if it.get("tenant_id") == tenant_id
        )
        delivered_qty = 0.0
        active_non_delivered_qty = 0.0
        for shp in self.store.shipments_by_order_id.get(order_id, []):
            if shp.get("tenant_id") != tenant_id:
                continue
            eff_shp = override_shipment if (override_shipment and override_shipment.get("shipment_id") == shp.get("shipment_id")) else shp
            st = str(eff_shp.get("status") or "").strip().lower()
            if st in {"cancelled", "rejected", "failed_delivery"}:
                continue
            pkg_qty = sum(
                _num(p.get("quantity"))
                for p in self.store.packages_by_shipment_id.get(eff_shp["shipment_id"], [])
            )
            if st == "delivered":
                delivered_qty += pkg_qty
            else:
                active_non_delivered_qty += pkg_qty

        allocated_shippable_qty = delivered_qty + active_non_delivered_qty
        remaining_unfulfilled_qty = max(0.0, ordered_qty - delivered_qty)
        remaining_to_ship_qty = max(0.0, ordered_qty - allocated_shippable_qty)
        return {
            "orderId": order_id,
            "orderedQty": round(ordered_qty, 4),
            "shippedQty": round(allocated_shippable_qty, 4),
            "deliveredQty": round(delivered_qty, 4),
            "remainingUnfulfilledQty": round(remaining_unfulfilled_qty, 4),
            "remainingToShipQty": round(remaining_to_ship_qty, 4),
        }

    def _remaining_eligible_by_order_item(
        self,
        order_id: str,
        tenant_id: str,
        *,
        exclude_proposal_id: Optional[str] = None,
    ) -> Dict[str, float]:
        already_by_item: Dict[str, float] = {}
        for shp in self.store.shipments_by_order_id.get(order_id, []):
            if shp.get("tenant_id") != tenant_id:
                continue
            if str(shp.get("status") or "").strip().lower() in {"cancelled", "rejected", "failed_delivery"}:
                continue
            for pkg in self.store.packages_by_shipment_id.get(shp["shipment_id"], []):
                iid = str(pkg.get("order_item_id") or "")
                if iid:
                    already_by_item[iid] = already_by_item.get(iid, 0.0) + _num(pkg.get("quantity"))

        pending_prop_by_item: Dict[str, float] = {}
        for chg in self.store.order_changes_by_order_id.get(order_id, []):
            if chg.get("tenant_id") != tenant_id or chg.get("change_type") != "partial_fulfilment_proposal":
                continue
            if exclude_proposal_id and chg.get("change_id") == exclude_proposal_id:
                continue
            p_obj = _safe_json_parse(chg.get("new_value"))
            if not isinstance(p_obj, dict):
                continue
            if str(p_obj.get("status") or "") in {"PENDING_CUSTOMER_ACCEPTANCE", "PENDING_APPROVAL"}:
                for sp in p_obj.get("splits", []):
                    iid = str(sp.get("orderItemId") or "")
                    if iid:
                        pending_prop_by_item[iid] = pending_prop_by_item.get(iid, 0.0) + _num(sp.get("quantity"))

        remaining: Dict[str, float] = {}
        for it in self.store.order_items_by_order_id.get(order_id, []):
            if it.get("tenant_id") != tenant_id:
                continue
            iid = it["item_id"]
            remaining[iid] = max(
                0.0,
                _num(it.get("quantity")) - already_by_item.get(iid, 0.0) - pending_prop_by_item.get(iid, 0.0),
            )
        return remaining

    def create_fulfilment_proposal(
        self,
        order_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        splits_raw = payload.get("splits") if payload.get("splits") is not None else payload.get("lines")
        if not isinstance(splits_raw, list) or not splits_raw:
            raise HttpError(400, "INVALID_FULFILMENT_PROPOSAL", "splits (or lines) must be a non-empty list.")
        rationale = str(payload.get("rationale") or payload.get("reason") or "").strip()

        request_hash = json.dumps(
            {"orderId": order_id, "splits": splits_raw, "rationale": rationale},
            sort_keys=True,
        )
        operation = "POST:/orders/fulfilment-proposals"
        replayed = self._lookup_idempotent_replay(ctx, operation, order_id, idempotency_key, request_hash)
        if replayed is not None:
            return replayed

        with self._distributed_lock(
            [f"order:{ctx.tenant_id}:{order_id}"],
            refresh_tables=[
                "customer_orders",
                "customer_order_items",
                "shipments",
                "shipment_packages",
                "order_fulfilment_schedules",
                "order_changes",
                "workflows",
            ],
            row_locks=[("customer_orders", order_id)],
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, order_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            order_row = self.store.orders_by_id.get(order_id)
            if not order_row:
                raise HttpError(404, "ORDER_NOT_FOUND", f"Order {order_id} not found.")
            assert_entity_scope(ctx, order_row, f"Order {order_id}")

            order_status = str(order_row.get("status") or "").strip().lower()
            if order_status in {"cancelled", "declined", "delivered"}:
                raise HttpError(
                    409,
                    "ORDER_NOT_ELIGIBLE_FOR_PROPOSAL",
                    f"Order {order_id} in status '{order_status}' cannot accept fulfilment proposals.",
                )

            order_items = {
                it["item_id"]: it
                for it in self.store.order_items_by_order_id.get(order_id, [])
                if it.get("tenant_id") == ctx.tenant_id
            }
            remaining_by_item = self._remaining_eligible_by_order_item(order_id, ctx.tenant_id)

            parsed_splits: List[Dict[str, Any]] = []
            proposed_by_item: Dict[str, float] = {}
            for sp in splits_raw:
                if not isinstance(sp, dict):
                    raise HttpError(400, "INVALID_FULFILMENT_PROPOSAL", "Each split entry must be an object.")
                item_id = str(sp.get("orderItemId") or "").strip()
                item_row = order_items.get(item_id)
                if not item_row:
                    raise HttpError(
                        400,
                        "INVALID_ORDER_ITEM",
                        f"Order item '{item_id}' does not belong to order {order_id}.",
                    )
                qty = self._parse_positive_num(sp.get("quantity"), "split quantity")
                req_date = str(sp.get("requestedDate") or item_row.get("requested_date") or order_row.get("requested_date") or "").strip()
                proposed_by_item[item_id] = proposed_by_item.get(item_id, 0.0) + qty
                parsed_splits.append(
                    {
                        "orderItemId": item_id,
                        "productId": item_row.get("product_id", ""),
                        "quantity": qty,
                        "requestedDate": req_date,
                        "notes": str(sp.get("notes") or "").strip(),
                    }
                )

            for item_id, prop_qty in proposed_by_item.items():
                rem_qty = remaining_by_item.get(item_id, 0.0)
                if prop_qty > rem_qty + 1e-6:
                    raise HttpError(
                        409,
                        "FULFILMENT_QUANTITY_EXCEEDED",
                        f"Proposed quantity {self._qty_out(prop_qty)} for item {item_id} exceeds remaining eligible quantity {self._qty_out(rem_qty)}.",
                    )

            now = self._now_str()
            workflows = self.store.workflows_by_order_id.get(order_id, [])
            wf_id = workflows[0]["workflow_id"] if workflows else ""
            summary = self._recompute_order_fulfilment_summary(order_id, ctx.tenant_id)

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                proposal_id = f"FPR-{self._next_seq_number('order_changes', 'change_id', 'FPR-'):06d}"
                proposal_obj: Dict[str, Any] = {
                    "proposalId": proposal_id,
                    "orderId": order_id,
                    "status": "PENDING_CUSTOMER_ACCEPTANCE",
                    "splits": parsed_splits,
                    "totalProposedQty": round(sum(proposed_by_item.values()), 4),
                    "rationale": rationale,
                    "createdBy": ctx.user_id,
                    "createdAt": now,
                    "acceptance": None,
                    "approvalId": None,
                }
                chg_row: CsvRow = {
                    "change_id": proposal_id,
                    "order_id": order_id,
                    "workflow_id": wf_id,
                    "change_type": "partial_fulfilment_proposal",
                    "old_value": json.dumps(summary),
                    "new_value": json.dumps(proposal_obj),
                    "requested_by": ctx.user_id,
                    "changed_at": now,
                    "triggers_rerun": "False",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": order_row.get("plant_id", ""),
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("order_changes", chg_row, None)
                tx.on_after_commit(
                    lambda: self.store.push_group(
                        self.store.order_changes_by_order_id,
                        order_id,
                        self.store.get_live_row("order_changes", proposal_id) or chg_row,
                    )
                )
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=order_id,
                        request_hash=request_hash,
                        status_code=201,
                        response=proposal_obj,
                    )
                return proposal_obj

            return self.store.run_transaction(self._actor(ctx), "CREATE_FULFILMENT_PROPOSAL", _tx_fn)

    def record_fulfilment_customer_acceptance(
        self,
        order_id: str,
        proposal_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        accepted_by = str(payload.get("acceptedBy") or "").strip()
        if not accepted_by:
            raise HttpError(400, "MISSING_ACCEPTANCE_ACTOR", "acceptedBy is required to record customer acceptance.")
        decision = str(payload.get("decision") or "ACCEPTED").strip().upper()
        if decision not in {"ACCEPTED", "REJECTED"}:
            raise HttpError(400, "INVALID_ACCEPTANCE_DECISION", "decision must be ACCEPTED or REJECTED.")
        accepted_at = str(payload.get("acceptedAt") or "").strip() or self._now_str()
        evidence_refs = payload.get("evidenceRefs") if isinstance(payload.get("evidenceRefs"), list) else []
        notes = str(payload.get("notes") or "").strip()

        request_hash = json.dumps(
            {
                "orderId": order_id,
                "proposalId": proposal_id,
                "acceptedBy": accepted_by,
                "decision": decision,
                "evidenceRefs": evidence_refs,
                "notes": notes,
            },
            sort_keys=True,
        )
        operation = "POST:/orders/fulfilment-proposals/customer-acceptance"
        replayed = self._lookup_idempotent_replay(ctx, operation, f"{order_id}:{proposal_id}", idempotency_key, request_hash)
        if replayed is not None:
            return replayed

        with self._distributed_lock(
            [f"order:{ctx.tenant_id}:{order_id}"],
            refresh_tables=[
                "customer_orders",
                "customer_order_items",
                "shipments",
                "shipment_packages",
                "order_fulfilment_schedules",
                "order_changes",
                "approval_requests",
                "approval_steps",
                "doa_policies",
            ],
            row_locks=[("customer_orders", order_id)],
        ):
            replayed = self._lookup_idempotent_replay(
                ctx, operation, f"{order_id}:{proposal_id}", idempotency_key, request_hash
            )
            if replayed is not None:
                return replayed

            order_row = self.store.orders_by_id.get(order_id)
            if not order_row:
                raise HttpError(404, "ORDER_NOT_FOUND", f"Order {order_id} not found.")
            assert_entity_scope(ctx, order_row, f"Order {order_id}")

            chg_row = next(
                (
                    c for c in self.store.order_changes_by_order_id.get(order_id, [])
                    if c.get("change_id") == proposal_id
                    and c.get("tenant_id") == ctx.tenant_id
                    and c.get("change_type") == "partial_fulfilment_proposal"
                ),
                None,
            )
            if not chg_row:
                raise HttpError(404, "PROPOSAL_NOT_FOUND", f"Fulfilment proposal {proposal_id} not found for order {order_id}.")

            prop_obj = _safe_json_parse(chg_row.get("new_value"))
            if not isinstance(prop_obj, dict):
                raise HttpError(500, "INVALID_PROPOSAL_RECORD", "Stored proposal record is malformed.")

            cur_status = str(prop_obj.get("status") or "")
            if cur_status != "PENDING_CUSTOMER_ACCEPTANCE":
                raise HttpError(
                    409,
                    "PROPOSAL_ALREADY_DECIDED",
                    f"Fulfilment proposal {proposal_id} is already in status '{cur_status}'.",
                )

            if decision == "ACCEPTED":
                remaining_by_item = self._remaining_eligible_by_order_item(
                    order_id, ctx.tenant_id, exclude_proposal_id=proposal_id
                )
                proposed_by_item: Dict[str, float] = {}
                for sp in prop_obj.get("splits", []):
                    iid = str(sp.get("orderItemId") or "")
                    proposed_by_item[iid] = proposed_by_item.get(iid, 0.0) + _num(sp.get("quantity"))
                for iid, prop_qty in proposed_by_item.items():
                    rem_qty = remaining_by_item.get(iid, 0.0)
                    if prop_qty > rem_qty + 1e-6:
                        raise HttpError(
                            409,
                            "FULFILMENT_QUANTITY_EXCEEDED",
                            f"Accepted quantity {self._qty_out(prop_qty)} for item {iid} exceeds remaining eligible quantity {self._qty_out(rem_qty)}.",
                        )

            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                approval_id: Optional[str] = None
                next_status = "CUSTOMER_REJECTED"
                apr_row: Optional[CsvRow] = None
                step_rows: List[CsvRow] = []

                if decision == "ACCEPTED":
                    next_status = "PENDING_APPROVAL"
                    apr_row, step_rows = self._stage_centralized_approval(
                        tx,
                        subject_type="order_promise",
                        subject_id=order_id,
                        amount=_num(order_row.get("total_amount")),
                        plant_id=order_row.get("plant_id", ""),
                        ctx=ctx,
                        task_id=proposal_id,
                        now=now,
                    )
                    approval_id = apr_row["approval_id"]

                acceptance_record = {
                    "acceptedBy": accepted_by,
                    "acceptedAt": accepted_at,
                    "decision": decision,
                    "evidenceRefs": evidence_refs,
                    "notes": notes,
                    "recordedBy": ctx.user_id,
                    "recordedAt": now,
                }
                next_prop = {
                    **prop_obj,
                    "status": next_status,
                    "acceptance": acceptance_record,
                    "approvalId": approval_id,
                }
                next_chg: CsvRow = {
                    **chg_row,
                    "new_value": json.dumps(next_prop),
                    "updated_at": now,
                }
                tx.upsert("order_changes", next_chg, chg_row)

                def _after() -> None:
                    live_chg = self.store.get_live_row("order_changes", proposal_id) or next_chg
                    chg_list = self.store.order_changes_by_order_id.get(order_id, [])
                    for idx, ec in enumerate(chg_list):
                        if ec.get("change_id") == proposal_id:
                            chg_list[idx] = live_chg
                    if apr_row is not None:
                        aid = apr_row["approval_id"]
                        live_apr = self.store.get_live_row("approval_requests", aid) or apr_row
                        self.store.approvals_by_id[aid] = live_apr
                        self.store.push_group(self.store.approvals_by_subject_id, order_id, live_apr)
                        self.store.approval_steps_by_approval_id[aid] = step_rows

                tx.on_after_commit(_after)

                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=f"{order_id}:{proposal_id}",
                        request_hash=request_hash,
                        status_code=200,
                        response=next_prop,
                    )
                return next_prop

            return self.store.run_transaction(self._actor(ctx), "RECORD_FULFILMENT_ACCEPTANCE", _tx_fn)

    def mark_delivery_failed(
        self,
        shipment_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        shp = self.store.shipments_by_id.get(shipment_id)
        if not shp:
            raise HttpError(404, "SHIPMENT_NOT_FOUND", f"Shipment {shipment_id} not found.")
        assert_entity_scope(ctx, shp, f"Shipment {shipment_id}")

        reason = str(payload.get("reason") or "").strip()
        if not reason:
            raise HttpError(400, "INVALID_FAILURE_REASON", "reason is required to mark delivery failed.")
        location = str(payload.get("location") or "Destination").strip()
        event_time = str(payload.get("eventTime") or "").strip() or self._now_str()

        request_hash = json.dumps(
            {"shipmentId": shipment_id, "reason": reason, "location": location, "eventTime": event_time},
            sort_keys=True,
        )
        operation = "FAIL_DELIVERY"
        replayed = self._lookup_idempotent_replay(ctx, operation, shipment_id, idempotency_key, request_hash)
        if replayed is not None:
            return replayed

        order_id = str(shp.get("order_id") or "")
        lock_keys = [f"shipment:{ctx.tenant_id}:{shipment_id}"]
        if order_id:
            lock_keys.append(f"order:{ctx.tenant_id}:{order_id}")
        with self._distributed_lock(
            lock_keys,
            refresh_tables=[
                "shipments",
                "shipment_packages",
                "tracking_events",
                "proof_of_delivery",
                "customer_orders",
                "customer_order_items",
                "order_fulfilment_schedules",
                "order_status_history",
            ],
            row_locks=[("shipments", shipment_id)],
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, shipment_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            live_shp = self.store.shipments_by_id.get(shipment_id) or shp
            status = str(live_shp.get("status") or "").strip().lower()
            if status != "in_transit":
                raise HttpError(
                    409,
                    "INVALID_SHIPMENT_STATE",
                    f"Cannot mark delivery failed for shipment {shipment_id} in status '{status}'.",
                )

            carrier = self.store.carriers_by_id.get(live_shp.get("carrier_id", ""))
            provider_name = (carrier.get("name") if carrier else None) or live_shp.get("carrier_id", "")
            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                next_shp: CsvRow = {**live_shp, "status": "failed_delivery", "updated_at": now}
                tx.upsert("shipments", next_shp, live_shp)
                tx.bump_version(f"shipment:{shipment_id}")

                evt_id = f"TRK-{self._next_seq_number('tracking_events', 'event_id', 'TRK-'):07d}"
                dedupe_key = f"fail:{shipment_id}:{hashlib.sha256(f'{reason}|{event_time}'.encode('utf-8')).hexdigest()[:10]}"
                evt_row: CsvRow = {
                    "event_id": evt_id,
                    "shipment_id": shipment_id,
                    "location": location,
                    "status": "delivery_failed",
                    "event_time": event_time,
                    "source": "delivery_attempt",
                    "provider": provider_name,
                    "received_at": now,
                    "dedupe_key": dedupe_key,
                    "eta_type": "actual",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": live_shp.get("plant_id", ""),
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("tracking_events", evt_row, None)

                order_id_live = str(live_shp.get("order_id") or "")
                fulfilment_summary: Optional[Dict[str, Any]] = None
                updated_schedules: List[CsvRow] = []
                updated_order: Optional[CsvRow] = None
                new_hist_row: Optional[CsvRow] = None
                if order_id_live:
                    fulfilment_summary = {
                        **self._recompute_order_fulfilment_summary(
                            order_id_live, ctx.tenant_id, override_shipment=next_shp
                        ),
                    }
                    fulfilment_summary["retryEligible"] = fulfilment_summary["remainingToShipQty"] > 1e-6

                    pkg_sched_ids = {
                        str(p.get("schedule_id") or "").strip()
                        for p in self.store.packages_by_shipment_id.get(shipment_id, [])
                        if str(p.get("schedule_id") or "").strip()
                    }
                    for sc in self.store.fulfilment_schedules_by_order_id.get(order_id_live, []):
                        if sc.get("schedule_id") in pkg_sched_ids and str(sc.get("status") or "").lower() not in ("delivered", "fulfilled"):
                            next_sc: CsvRow = {**sc, "status": "pending", "updated_at": now}
                            tx.upsert("order_fulfilment_schedules", next_sc, sc)
                            updated_schedules.append(next_sc)

                    ord_row = self.store.orders_by_id.get(order_id_live)
                    if ord_row:
                        cur_ord_st = str(ord_row.get("status") or "").strip().lower()
                        next_ord_st = cur_ord_st
                        if fulfilment_summary["deliveredQty"] > 1e-6 and fulfilment_summary["remainingUnfulfilledQty"] > 1e-6:
                            next_ord_st = "partially_delivered"
                        elif cur_ord_st in ("dispatched", "in_transit"):
                            next_ord_st = "confirmed"
                        if next_ord_st != cur_ord_st:
                            updated_order = {**ord_row, "status": next_ord_st, "updated_at": now}
                            tx.upsert("customer_orders", updated_order, ord_row)
                            tx.bump_version(f"order:{order_id_live}")
                        hist_id = f"OSH-{self._next_seq_number('order_status_history', 'history_id', 'OSH-'):06d}"
                        new_hist_row = {
                            "history_id": hist_id,
                            "order_id": order_id_live,
                            "status": next_ord_st,
                            "changed_at": now,
                            "changed_by": ctx.user_id,
                            "reason": f"Shipment {shipment_id} delivery failed: {reason}",
                            "tenant_id": ctx.tenant_id,
                            "plant_id": ord_row.get("plant_id", ""),
                            "created_at": now,
                            "updated_at": now,
                        }
                        tx.upsert("order_status_history", new_hist_row, None)

                def _after() -> None:
                    self.store.shipments_by_id[shipment_id] = (
                        self.store.get_live_row("shipments", shipment_id) or next_shp
                    )
                    self.store.push_group(
                        self.store.tracking_by_shipment_id,
                        shipment_id,
                        self.store.get_live_row("tracking_events", evt_id) or evt_row,
                    )
                    if updated_order is not None:
                        self.store.orders_by_id[order_id_live] = (
                            self.store.get_live_row("customer_orders", order_id_live) or updated_order
                        )
                    if new_hist_row is not None:
                        self.store.push_group(
                            self.store.order_status_history_by_order_id,
                            order_id_live,
                            self.store.get_live_row("order_status_history", new_hist_row["history_id"]) or new_hist_row,
                        )
                    if updated_schedules:
                        sched_list = self.store.fulfilment_schedules_by_order_id.get(order_id_live, [])
                        by_sid = {s["schedule_id"]: s for s in updated_schedules}
                        for idx, existing_sc in enumerate(sched_list):
                            sid = existing_sc.get("schedule_id", "")
                            if sid in by_sid:
                                sched_list[idx] = self.store.get_live_row("order_fulfilment_schedules", sid) or by_sid[sid]

                tx.on_after_commit(_after)

                result: Dict[str, Any] = {
                    "shipmentId": shipment_id,
                    "status": "failed_delivery",
                    "reason": reason,
                    "eventId": evt_id,
                    "recordedAt": now,
                }
                if fulfilment_summary is not None:
                    result["orderFulfilment"] = fulfilment_summary
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=shipment_id,
                        request_hash=request_hash,
                        status_code=200,
                        response=result,
                    )
                return result

            return self.store.run_transaction(self._actor(ctx), operation, _tx_fn)

    def cancel_shipment(
        self,
        shipment_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        shp = self.store.shipments_by_id.get(shipment_id)
        if not shp:
            raise HttpError(404, "SHIPMENT_NOT_FOUND", f"Shipment {shipment_id} not found.")
        assert_entity_scope(ctx, shp, f"Shipment {shipment_id}")

        reason = str(payload.get("reason") or "").strip()
        if not reason:
            raise HttpError(400, "INVALID_CANCELLATION_REASON", "reason is required to cancel shipment.")

        release_reservations = bool(payload.get("releaseReservations", False))
        request_hash = json.dumps(
            {"shipmentId": shipment_id, "reason": reason, "releaseReservations": release_reservations},
            sort_keys=True,
        )
        operation = "CANCEL_SHIPMENT"
        replayed = self._lookup_idempotent_replay(ctx, operation, shipment_id, idempotency_key, request_hash)
        if replayed is not None:
            return replayed

        order_id = str(shp.get("order_id") or "")
        lock_keys = [f"shipment:{ctx.tenant_id}:{shipment_id}"]
        if order_id:
            lock_keys.append(f"order:{ctx.tenant_id}:{order_id}")
        if release_reservations:
            lock_keys.append(f"stock-tenant:{ctx.tenant_id}")

        with self._distributed_lock(
            lock_keys,
            refresh_tables=[
                "shipments",
                "shipment_packages",
                "tracking_events",
                "proof_of_delivery",
                "customer_orders",
                "customer_order_items",
                "order_fulfilment_schedules",
                "order_status_history",
                "stock_reservations",
                "inventory_stock",
                "approval_requests",
            ],
            row_locks=[("shipments", shipment_id)],
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, shipment_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            live_shp = self.store.shipments_by_id.get(shipment_id) or shp
            status = str(live_shp.get("status") or "").strip().lower()
            if status not in {"planned", "pending_booking", "booked"}:
                raise HttpError(
                    409,
                    "INVALID_SHIPMENT_STATE",
                    f"Shipment {shipment_id} in status '{status}' cannot be cancelled.",
                )

            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                next_shp: CsvRow = {**live_shp, "status": "cancelled", "updated_at": now}
                tx.upsert("shipments", next_shp, live_shp)
                tx.bump_version(f"shipment:{shipment_id}")

                updated_approvals: List[Tuple[str, CsvRow]] = []
                for apr in self.store.approvals_by_subject_id.get(shipment_id, []):
                    if (
                        apr.get("tenant_id") == ctx.tenant_id
                        and apr.get("subject_type") == "shipment_booking"
                        and apr.get("status") == "pending"
                    ):
                        next_apr: CsvRow = {
                            **apr,
                            "status": "cancelled",
                            "decision_reason": reason,
                            "response_at": now,
                            "updated_at": now,
                        }
                        tx.upsert("approval_requests", next_apr, apr)
                        updated_approvals.append((apr["approval_id"], next_apr))

                order_id_live = str(live_shp.get("order_id") or "")
                fulfilment_summary: Optional[Dict[str, Any]] = None
                updated_schedules: List[CsvRow] = []
                updated_order: Optional[CsvRow] = None
                new_hist_row: Optional[CsvRow] = None
                released_reservations_count = 0
                released_hard_qty = 0.0

                if order_id_live:
                    fulfilment_summary = self._recompute_order_fulfilment_summary(
                        order_id_live, ctx.tenant_id, override_shipment=next_shp
                    )

                    pkg_sched_ids = {
                        str(p.get("schedule_id") or "").strip()
                        for p in self.store.packages_by_shipment_id.get(shipment_id, [])
                        if str(p.get("schedule_id") or "").strip()
                    }
                    for sc in self.store.fulfilment_schedules_by_order_id.get(order_id_live, []):
                        if sc.get("schedule_id") in pkg_sched_ids and str(sc.get("status") or "").lower() not in ("delivered", "fulfilled"):
                            next_sc: CsvRow = {**sc, "status": "pending", "updated_at": now}
                            tx.upsert("order_fulfilment_schedules", next_sc, sc)
                            updated_schedules.append(next_sc)

                    ord_row = self.store.orders_by_id.get(order_id_live)
                    if ord_row:
                        cur_ord_st = str(ord_row.get("status") or "").strip().lower()
                        next_ord_st = cur_ord_st
                        if fulfilment_summary["deliveredQty"] > 1e-6 and fulfilment_summary["remainingUnfulfilledQty"] > 1e-6:
                            next_ord_st = "partially_delivered"
                        elif fulfilment_summary["shippedQty"] <= 1e-6 and cur_ord_st in ("dispatched", "in_transit"):
                            next_ord_st = "confirmed"
                        if next_ord_st != cur_ord_st:
                            updated_order = {**ord_row, "status": next_ord_st, "updated_at": now}
                            tx.upsert("customer_orders", updated_order, ord_row)
                            tx.bump_version(f"order:{order_id_live}")

                        hist_id = f"OSH-{self._next_seq_number('order_status_history', 'history_id', 'OSH-'):06d}"
                        new_hist_row = {
                            "history_id": hist_id,
                            "order_id": order_id_live,
                            "status": next_ord_st,
                            "changed_at": now,
                            "changed_by": ctx.user_id,
                            "reason": f"Shipment {shipment_id} cancelled: {reason}",
                            "tenant_id": ctx.tenant_id,
                            "plant_id": ord_row.get("plant_id", ""),
                            "created_at": now,
                            "updated_at": now,
                        }
                        tx.upsert("order_status_history", new_hist_row, None)

                    if (
                        release_reservations
                        and fulfilment_summary["deliveredQty"] <= 1e-6
                        and fulfilment_summary["shippedQty"] <= 1e-6
                    ):
                        stock_by_id = {
                            s["stock_id"]: s
                            for s in self.store.get_table("inventory_stock")
                            if s.get("tenant_id") == ctx.tenant_id
                        }
                        for rsv in self.store.get_table("stock_reservations"):
                            if rsv.get("order_id") != order_id_live or rsv.get("tenant_id") != ctx.tenant_id:
                                continue
                            rtype = str(rsv.get("reservation_type") or "").strip().lower()
                            if rtype in ("released", "cancelled"):
                                continue
                            rqty = _num(rsv.get("quantity"))
                            if rtype == "hard" and rqty > 0:
                                st_row = stock_by_id.get(rsv.get("stock_id", ""))
                                if st_row:
                                    cur_resv = _num(st_row.get("reserved"))
                                    dec_qty = min(cur_resv, rqty)
                                    next_st = {
                                        **st_row,
                                        "reserved": self._fmt_qty(max(0.0, cur_resv - dec_qty)),
                                        "updated_at": now,
                                    }
                                    tx.upsert("inventory_stock", next_st, st_row)
                                    stock_by_id[st_row["stock_id"]] = next_st
                                    released_hard_qty += dec_qty
                            next_rsv = {**rsv, "reservation_type": "released", "updated_at": now}
                            tx.upsert("stock_reservations", next_rsv, rsv)
                            released_reservations_count += 1

                    fulfilment_summary["releasedReservationsCount"] = released_reservations_count
                    fulfilment_summary["releasedHardQty"] = round(released_hard_qty, 4)

                def _after() -> None:
                    self.store.shipments_by_id[shipment_id] = (
                        self.store.get_live_row("shipments", shipment_id) or next_shp
                    )
                    for aid, next_apr in updated_approvals:
                        live_apr = self.store.get_live_row("approval_requests", aid) or next_apr
                        self.store.approvals_by_id[aid] = live_apr
                        subj_list = self.store.approvals_by_subject_id.get(shipment_id, [])
                        for idx, existing_a in enumerate(subj_list):
                            if existing_a.get("approval_id") == aid:
                                subj_list[idx] = live_apr
                    if updated_order is not None:
                        self.store.orders_by_id[order_id_live] = (
                            self.store.get_live_row("customer_orders", order_id_live) or updated_order
                        )
                    if new_hist_row is not None:
                        self.store.push_group(
                            self.store.order_status_history_by_order_id,
                            order_id_live,
                            self.store.get_live_row("order_status_history", new_hist_row["history_id"]) or new_hist_row,
                        )
                    if updated_schedules:
                        sched_list = self.store.fulfilment_schedules_by_order_id.get(order_id_live, [])
                        by_sid = {s["schedule_id"]: s for s in updated_schedules}
                        for idx, existing_sc in enumerate(sched_list):
                            sid = existing_sc.get("schedule_id", "")
                            if sid in by_sid:
                                sched_list[idx] = self.store.get_live_row("order_fulfilment_schedules", sid) or by_sid[sid]

                tx.on_after_commit(_after)

                result: Dict[str, Any] = {
                    "shipmentId": shipment_id,
                    "status": "cancelled",
                    "reason": reason,
                    "cancelledAt": now,
                }
                if fulfilment_summary is not None:
                    result["orderFulfilment"] = fulfilment_summary
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=shipment_id,
                        request_hash=request_hash,
                        status_code=200,
                        response=result,
                    )
                return result

            return self.store.run_transaction(self._actor(ctx), operation, _tx_fn)

    def submit_pod(
        self,
        shipment_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        shp = self.store.shipments_by_id.get(shipment_id)
        if not shp:
            raise HttpError(404, "SHIPMENT_NOT_FOUND", f"Shipment {shipment_id} not found.")
        assert_entity_scope(ctx, shp, f"Shipment {shipment_id}")

        document_id = str(payload.get("documentId") or "").strip()
        signed_by = str(payload.get("signedBy") or "").strip()
        receiver_designation = str(payload.get("receiverDesignation") or "").strip()
        receiver_organisation = str(payload.get("receiverOrganisation") or "").strip()
        delivered_at = str(payload.get("deliveredAt") or "").strip()
        discrepancy_status = str(payload.get("discrepancyStatus") or "none").strip().lower()

        if not document_id:
            raise HttpError(400, "MISSING_POD_EVIDENCE", "documentId is required for Proof of Delivery.")
        if not signed_by or not receiver_designation or not receiver_organisation or not delivered_at:
            raise HttpError(
                400,
                "MISSING_POD_METADATA",
                "signedBy, receiverDesignation, receiverOrganisation, and deliveredAt are required.",
            )
        allowed_discrepancies = {"none", "damaged", "shortage", "wrong_item", "refused", "disputed"}
        if discrepancy_status not in allowed_discrepancies:
            raise HttpError(
                400,
                "INVALID_DISCREPANCY_STATUS",
                f"discrepancyStatus '{discrepancy_status}' is invalid.",
            )

        request_hash = json.dumps(
            {
                "shipmentId": shipment_id,
                "documentId": document_id,
                "signedBy": signed_by,
                "receiverDesignation": receiver_designation,
                "receiverOrganisation": receiver_organisation,
                "deliveredAt": delivered_at,
                "discrepancyStatus": discrepancy_status,
            },
            sort_keys=True,
        )
        operation = "SUBMIT_POD"
        replayed = self._lookup_idempotent_replay(ctx, operation, shipment_id, idempotency_key, request_hash)
        if replayed is not None:
            return replayed

        doc = next(
            (
                d
                for d in self.store.get_table("trade_documents")
                if d.get("document_id") == document_id
                and (not d.get("tenant_id") or d.get("tenant_id") == ctx.tenant_id)
            ),
            None,
        )
        if not doc:
            raise HttpError(404, "DOCUMENT_NOT_FOUND", f"Evidence document {document_id} not found.")
        assert_entity_scope(ctx, doc, f"Document {document_id}")
        if str(doc.get("doc_type") or "").strip().lower() != "pod":
            raise HttpError(
                400,
                "INVALID_POD_DOCUMENT",
                f"Document {document_id} has doc_type '{doc.get('doc_type')}', expected 'pod'.",
            )

        with self._distributed_lock(
            [f"shipment:{ctx.tenant_id}:{shipment_id}"],
            refresh_tables=["shipments", "tracking_events", "proof_of_delivery", "customer_orders", "order_status_history"],
            row_locks=[("shipments", shipment_id)],
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, shipment_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            live_shp = self.store.shipments_by_id.get(shipment_id) or shp
            status = str(live_shp.get("status") or "").strip().lower()
            if status not in {"in_transit", "failed_delivery"}:
                raise HttpError(
                    409,
                    "INVALID_SHIPMENT_STATE",
                    f"Cannot submit POD for shipment {shipment_id} in status '{status}'.",
                )
            if self.store.pod_by_shipment_id.get(shipment_id):
                raise HttpError(
                    409,
                    "POD_ALREADY_EXISTS",
                    f"Proof of Delivery already exists for shipment {shipment_id}.",
                )

            now = self._now_str()
            next_shp_status = "delivered" if discrepancy_status == "none" else "pod_disputed"

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                pod_id = f"POD-{self._next_seq_number('proof_of_delivery', 'pod_id', 'POD-'):06d}"
                pod_row: CsvRow = {
                    "pod_id": pod_id,
                    "shipment_id": shipment_id,
                    "document_id": document_id,
                    "delivered_at": delivered_at,
                    "signed_by": signed_by,
                    "receiver_designation": receiver_designation,
                    "receiver_organisation": receiver_organisation,
                    "discrepancy_status": discrepancy_status,
                    "tenant_id": ctx.tenant_id,
                    "plant_id": live_shp.get("plant_id", ""),
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("proof_of_delivery", pod_row, None)

                next_shp: CsvRow = {**live_shp, "status": next_shp_status, "updated_at": now}
                tx.upsert("shipments", next_shp, live_shp)
                tx.bump_version(f"shipment:{shipment_id}")

                def _after() -> None:
                    live_pod = self.store.get_live_row("proof_of_delivery", pod_id) or pod_row
                    self.store.pod_by_id[pod_id] = live_pod
                    self.store.pod_by_shipment_id[shipment_id] = live_pod
                    self.store.shipments_by_id[shipment_id] = (
                        self.store.get_live_row("shipments", shipment_id) or next_shp
                    )

                tx.on_after_commit(_after)

                result = {
                    "podId": pod_id,
                    "shipmentId": shipment_id,
                    "documentId": document_id,
                    "deliveredAt": delivered_at,
                    "signedBy": signed_by,
                    "receiverDesignation": receiver_designation,
                    "receiverOrganisation": receiver_organisation,
                    "discrepancyStatus": discrepancy_status,
                    "podStatus": "VERIFIED" if discrepancy_status == "none" else "DISPUTED",
                    "shipmentStatus": next_shp_status,
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=shipment_id,
                        request_hash=request_hash,
                        status_code=201,
                        response=result,
                    )
                return result

            return self.store.run_transaction(self._actor(ctx), operation, _tx_fn)

    def resolve_pod_dispute(
        self,
        pod_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        if ctx.auth_kind == "service_jwt":
            raise HttpError(
                403,
                "SERVICE_POD_RESOLUTION_FORBIDDEN",
                "Service accounts cannot resolve POD disputes.",
            )
        if ctx.role == "Auditor" or (
            "pod.review" not in ctx.permissions and "exception.resolve" not in ctx.permissions
        ):
            raise HttpError(
                403,
                "PERMISSION_DENIED",
                "Human pod.review or exception.resolve permission is required to resolve POD disputes.",
            )

        pod = self.store.pod_by_id.get(pod_id)
        if not pod:
            raise HttpError(404, "POD_NOT_FOUND", f"Proof of Delivery {pod_id} not found.")
        assert_entity_scope(ctx, pod, f"POD {pod_id}")

        outcome = str(payload.get("outcome") or "").strip().upper()
        reason = str(payload.get("reason") or "").strip()
        if outcome not in {"CLEARED", "CONFIRMED_DISCREPANCY", "REJECTED"}:
            raise HttpError(
                400,
                "INVALID_RESOLUTION_OUTCOME",
                "outcome must be one of CLEARED, CONFIRMED_DISCREPANCY, REJECTED.",
            )
        if not reason:
            raise HttpError(400, "INVALID_RESOLUTION_REASON", "reason is required to resolve POD dispute.")

        request_hash = json.dumps(
            {"podId": pod_id, "outcome": outcome, "reason": reason},
            sort_keys=True,
        )
        operation = "RESOLVE_POD_DISPUTE"
        replayed = self._lookup_idempotent_replay(ctx, operation, pod_id, idempotency_key, request_hash)
        if replayed is not None:
            return replayed

        shipment_id = str(pod.get("shipment_id") or "")
        with self._distributed_lock(
            [f"shipment:{ctx.tenant_id}:{shipment_id}"],
            refresh_tables=["shipments", "proof_of_delivery", "customer_orders", "order_status_history"],
            row_locks=[("shipments", shipment_id)],
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, pod_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            live_pod = self.store.pod_by_id.get(pod_id) or pod
            current_discrepancy = str(live_pod.get("discrepancy_status") or "").strip().lower()
            if current_discrepancy == "none":
                raise HttpError(
                    409,
                    "POD_NOT_DISPUTED",
                    f"Proof of Delivery {pod_id} does not have an active dispute.",
                )

            live_shp = self.store.shipments_by_id.get(shipment_id)
            if not live_shp:
                raise HttpError(404, "SHIPMENT_NOT_FOUND", f"Shipment {shipment_id} not found.")

            now = self._now_str()
            next_discrepancy = "none" if outcome == "CLEARED" else current_discrepancy
            next_shp_status = "delivered" if outcome == "CLEARED" else "failed_delivery"

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                # Preserve original evidence (document_id, signed_by, receiver_designation, receiver_organisation, delivered_at)
                next_pod: CsvRow = {
                    **live_pod,
                    "discrepancy_status": next_discrepancy,
                    "updated_at": now,
                }
                tx.upsert("proof_of_delivery", next_pod, live_pod)

                next_shp: CsvRow = {**live_shp, "status": next_shp_status, "updated_at": now}
                tx.upsert("shipments", next_shp, live_shp)
                tx.bump_version(f"shipment:{shipment_id}")

                def _after() -> None:
                    updated_pod = self.store.get_live_row("proof_of_delivery", pod_id) or next_pod
                    self.store.pod_by_id[pod_id] = updated_pod
                    self.store.pod_by_shipment_id[shipment_id] = updated_pod
                    self.store.shipments_by_id[shipment_id] = (
                        self.store.get_live_row("shipments", shipment_id) or next_shp
                    )

                tx.on_after_commit(_after)

                result = {
                    "podId": pod_id,
                    "shipmentId": shipment_id,
                    "outcome": outcome,
                    "reason": reason,
                    "resolvedBy": ctx.user_id,
                    "resolvedAt": now,
                    "discrepancyStatus": next_discrepancy,
                    "shipmentStatus": next_shp_status,
                    "documentId": live_pod.get("document_id", ""),
                    "signedBy": live_pod.get("signed_by", ""),
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=pod_id,
                        request_hash=request_hash,
                        status_code=200,
                        response=result,
                    )
                return result

            return self.store.run_transaction(self._actor(ctx), operation, _tx_fn)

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
        with self._distributed_lock(
            [f"admin-user-create:{ctx.tenant_id}"],
            refresh_tables=["users_and_roles", "user_plants"],
        ):
            return self._invite_user_locked(payload, plant_id, ctx)

    def _invite_user_locked(self, payload: Dict[str, Any], plant_id: str, ctx: RequestContext) -> CsvRow:
        name = payload.get("name")
        email = payload.get("email")
        role = payload.get("role")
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
        with self._distributed_lock(
            [f"admin-user:{ctx.tenant_id}:{user_id}"],
            refresh_tables=["users_and_roles", "user_plants"],
            row_locks=[("users_and_roles", user_id)],
        ):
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
                tx.on_after_commit(
                    lambda: self.store.users_by_id.__setitem__(
                        user_id,
                        self.store.get_live_row("users_and_roles", user_id) or next_user,
                    )
                )
                return next_user

            return self.store.run_transaction(self._actor(ctx), "ASSIGN_USER_ROLE", _tx_fn)

    def update_policy_rule(
        self,
        rule_id: str,
        patch: Dict[str, Any],
        ctx: RequestContext,
    ) -> CsvRow:
        with self._distributed_lock(
            [f"admin-policy:{ctx.tenant_id}:{rule_id}"],
            refresh_tables=["policy_rules"],
            row_locks=[("policy_rules", rule_id)],
        ):
            rule = next(
                (
                    r
                    for r in self.store.get_table("policy_rules")
                    if r.get("rule_id") == rule_id
                    and (not r.get("tenant_id") or r.get("tenant_id") == ctx.tenant_id)
                ),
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

    # ------------------------------------------------------------------
    # Phase 3A: Returns / RMA Foundation
    # ------------------------------------------------------------------
    def _format_return_item(self, item: CsvRow) -> Dict[str, Any]:
        return {
            "returnItemId": item.get("return_item_id", ""),
            "rmaId": item.get("rma_id", ""),
            "orderItemId": item.get("order_item_id") or None,
            "poLineId": item.get("po_line_id") or None,
            "grnLineId": item.get("grn_line_id") or None,
            "productId": item.get("product_id") or None,
            "materialId": item.get("material_id") or None,
            "lotId": item.get("lot_id") or None,
            "requestedQty": _num_out(item.get("requested_qty")),
            "receivedQty": _num_out(item.get("received_qty")),
            "unitPrice": _num_out(item.get("unit_price")),
            "currencyCode": item.get("currency_code", "INR"),
            "disposition": item.get("disposition") or None,
            "qcInspectionId": item.get("qc_inspection_id") or None,
            "dispatchRef": item.get("dispatch_ref") or None,
            "dispatchedAt": item.get("dispatched_at") or None,
        }

    def _format_return_summary(self, rma: CsvRow, ctx: Optional[RequestContext] = None) -> Dict[str, Any]:
        items = [
            it
            for it in self.store.return_items_by_rma_id.get(rma["rma_id"], [])
            if self._in_tenant(it, ctx) is not None
        ]
        total_req = sum(_num(it.get("requested_qty")) for it in items)
        return {
            "id": rma["rma_id"],
            "rmaId": rma["rma_id"],
            "returnType": rma.get("return_type", ""),
            "orderId": rma.get("order_id") or None,
            "shipmentId": rma.get("shipment_id") or None,
            "poId": rma.get("po_id") or None,
            "grnId": rma.get("grn_id") or None,
            "customerId": rma.get("customer_id") or None,
            "supplierId": rma.get("supplier_id") or None,
            "reasonCode": rma.get("reason_code", ""),
            "reasonNotes": rma.get("reason_notes") or None,
            "status": rma.get("status", "requested"),
            "requestedBy": rma.get("requested_by", ""),
            "authorizedBy": rma.get("authorized_by") or None,
            "plantId": rma.get("plant_id", ""),
            "itemCount": len(items),
            "totalRequestedQty": int(total_req) if float(total_req).is_integer() else total_req,
            "version": self.store.get_version(f"rma:{rma['rma_id']}"),
            "createdAt": rma.get("created_at", ""),
            "updatedAt": rma.get("updated_at", ""),
        }

    def list_returns(
        self,
        *,
        plant_id: Optional[str],
        return_type: Optional[str] = None,
        status: Optional[str] = None,
        page: int = 1,
        limit: int = 25,
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        rows = self._filter_scope(self.store.get_table("return_authorizations"), plant_id, ctx)
        if return_type and return_type != "ALL":
            rt_low = return_type.strip().lower()
            rows = [r for r in rows if (r.get("return_type") or "").lower() == rt_low]
        if status and status != "ALL":
            st_low = status.strip().lower()
            rows = [r for r in rows if (r.get("status") or "").lower() == st_low]
        sorted_rows = sorted(rows, key=lambda r: r.get("created_at", ""), reverse=True)
        total = len(sorted_rows)
        offset = (page - 1) * limit
        items = [self._format_return_summary(r, ctx) for r in sorted_rows[offset : offset + limit]]
        return {
            "items": items,
            "pagination": {
                "total": total,
                "page": page,
                "limit": limit,
                "totalPages": max(1, math.ceil(total / limit)),
            },
        }

    def get_return_detail(
        self,
        rma_id: str,
        plant_id: Optional[str],
        ctx: RequestContext,
    ) -> Dict[str, Any]:
        rma = (
            self.store.get_tenant_row("return_authorizations", rma_id, ctx.tenant_id)
            if hasattr(self.store, "get_tenant_row")
            else self.store.rmas_by_id.get(rma_id)
        )
        if not rma:
            raise HttpError(404, "RMA_NOT_FOUND", f"Return authorization {rma_id} not found.")
        assert_entity_scope(ctx, rma, f"RMA {rma_id}", plant_id)
        items = [
            self._format_return_item(it)
            for it in self.store.return_items_by_rma_id.get(rma_id, [])
            if self._in_tenant(it, ctx) is not None
        ]
        return {
            **self._format_return_summary(rma, ctx),
            "items": items,
        }

    def create_return(
        self,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        return_type = str(payload.get("returnType") or "").strip().lower()
        if return_type not in ("customer_return", "supplier_return"):
            raise HttpError(
                400,
                "INVALID_RETURN_TYPE",
                'returnType must be "customer_return" or "supplier_return".',
            )
        reason_code = str(payload.get("reasonCode") or "").strip()
        if not reason_code:
            raise HttpError(400, "MISSING_REASON_CODE", "reasonCode is required.")
        raw_items = payload.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            raise HttpError(400, "INVALID_RETURN_ITEMS", "items must be a non-empty list.")

        order_id = str(payload.get("orderId") or "").strip()
        shipment_id = str(payload.get("shipmentId") or "").strip()
        po_id = str(payload.get("poId") or "").strip()
        grn_id = str(payload.get("grnId") or "").strip()

        if return_type == "customer_return":
            if not order_id:
                raise HttpError(400, "MISSING_ORDER_ID", "orderId is required for customer_return.")
            source_lock_id = order_id
            refresh_tbls = [
                "return_authorizations",
                "return_items",
                "customer_orders",
                "order_items",
                "customer_order_items",
                "shipments",
                "shipment_packages",
            ]
            row_lock_pairs = [("customer_orders", order_id)]
        else:
            if not grn_id:
                raise HttpError(400, "MISSING_GRN_ID", "grnId is required for supplier_return.")
            source_lock_id = grn_id
            refresh_tbls = [
                "return_authorizations",
                "return_items",
                "goods_receipt_notes",
                "grn_lines",
                "purchase_orders",
                "purchase_order_lines",
            ]
            row_lock_pairs = [("goods_receipt_notes", grn_id)]

        operation = "POST:/returns"
        request_hash = json.dumps(
            {
                "returnType": return_type,
                "orderId": order_id,
                "shipmentId": shipment_id,
                "poId": po_id,
                "grnId": grn_id,
                "reasonCode": reason_code,
                "items": raw_items,
            },
            sort_keys=True,
        )

        with self._distributed_lock(
            [f"rma-source:{ctx.tenant_id}:{source_lock_id}"],
            refresh_tables=refresh_tbls,
            row_locks=row_lock_pairs,
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, source_lock_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            active_rmas = {
                r["rma_id"]: r
                for r in self.store.get_tenant_table("return_authorizations", ctx.tenant_id)
                if (r.get("status") or "").lower() != "cancelled" and r.get("rma_id")
            }
            existing_items = [
                it
                for it in self.store.get_tenant_table("return_items", ctx.tenant_id)
                if it.get("rma_id") in active_rmas
            ]

            prepared_items: List[Dict[str, Any]] = []
            plant_id = ""
            customer_id = ""
            supplier_id = ""
            currency_code = "INR"

            if return_type == "customer_return":
                ord_row = (
                    self.store.get_tenant_row("customer_orders", order_id, ctx.tenant_id)
                    if hasattr(self.store, "get_tenant_row")
                    else self.store.orders_by_id.get(order_id)
                )
                if not ord_row:
                    raise HttpError(404, "ORDER_NOT_FOUND", f"Customer order {order_id} not found.")
                assert_entity_scope(ctx, ord_row, f"Order {order_id}")
                plant_id = str(payload.get("plantId") or ord_row.get("plant_id") or ctx.plant_id or "P01")
                assert_plant_access(ctx, plant_id, f"Plant {plant_id}")
                if ord_row.get("plant_id") and ord_row.get("plant_id") != plant_id:
                    raise HttpError(403, "PLANT_SCOPE_MISMATCH", f"Order {order_id} belongs to plant {ord_row.get('plant_id')}.")

                customer_id = str(ord_row.get("customer_id") or "")
                currency_code = str(ord_row.get("currency_code") or ord_row.get("currency") or "INR")

                if shipment_id:
                    shp_row = (
                        self.store.get_tenant_row("shipments", shipment_id, ctx.tenant_id)
                        if hasattr(self.store, "get_tenant_row")
                        else self.store.shipments_by_id.get(shipment_id)
                    )
                    if not shp_row or shp_row.get("tenant_id") != ctx.tenant_id or shp_row.get("order_id") != order_id:
                        raise HttpError(400, "INVALID_RETURN_SOURCE", f"Shipment {shipment_id} does not belong to order {order_id}.")

                order_items_list = [
                    it
                    for it in (
                        self.store.get_tenant_table("customer_order_items", ctx.tenant_id)
                        + self.store.get_tenant_table("order_items", ctx.tenant_id)
                    )
                    if it.get("order_id") == order_id
                ]
                order_items_by_id = {it["item_id"]: it for it in order_items_list if it.get("item_id")}

                # Cumulative existing returned qty by order_item_id
                returned_by_item: Dict[str, float] = {}
                for ex in existing_items:
                    oid_item = ex.get("order_item_id") or ""
                    if oid_item:
                        returned_by_item[oid_item] = returned_by_item.get(oid_item, 0.0) + _num(ex.get("requested_qty"))

                order_shipments = [
                    s["shipment_id"]
                    for s in self.store.get_tenant_table("shipments", ctx.tenant_id)
                    if s.get("order_id") == order_id and (not shipment_id or s.get("shipment_id") == shipment_id)
                ]
                packages = [
                    pk
                    for pk in self.store.get_tenant_table("shipment_packages", ctx.tenant_id)
                    if pk.get("shipment_id") in order_shipments
                ]

                req_by_item: Dict[str, float] = {}
                for raw_it in raw_items:
                    if not isinstance(raw_it, dict):
                        raise HttpError(400, "INVALID_RETURN_ITEMS", "Each item must be an object.")
                    item_id = str(raw_it.get("orderItemId") or "").strip()
                    qty = _num(raw_it.get("requestedQty"), -1.0)
                    if not item_id or item_id not in order_items_by_id:
                        raise HttpError(400, "INVALID_ORDER_ITEM", f"Order item {item_id or 'UNKNOWN'} not found on order {order_id}.")
                    if qty <= 0:
                        raise HttpError(400, "INVALID_RETURN_QTY", "requestedQty must be greater than 0.")
                    req_by_item[item_id] = req_by_item.get(item_id, 0.0) + qty

                    src_item = order_items_by_id[item_id]
                    if packages:
                        pkg_qty = sum(_num(pk.get("quantity")) for pk in packages if pk.get("order_item_id") == item_id)
                        eligible_qty = pkg_qty if pkg_qty > 0 else _num(src_item.get("quantity"))
                    else:
                        eligible_qty = _num(src_item.get("quantity"))

                    already = returned_by_item.get(item_id, 0.0)
                    if already + req_by_item[item_id] > eligible_qty + 1e-6:
                        raise HttpError(
                            409,
                            "RETURN_QUANTITY_EXCEEDED",
                            f"Cumulative return quantity {already + req_by_item[item_id]} exceeds eligible shipped/ordered quantity {eligible_qty} for item {item_id}.",
                        )

                    prepared_items.append(
                        {
                            "order_item_id": item_id,
                            "po_line_id": "",
                            "grn_line_id": "",
                            "product_id": str(src_item.get("product_id") or ""),
                            "material_id": str(raw_it.get("materialId") or ""),
                            "lot_id": str(raw_it.get("lotId") or ""),
                            "requested_qty": qty,
                            "unit_price": _num(src_item.get("unit_price")),
                            "currency_code": currency_code,
                        }
                    )
            else:
                grn_row = (
                    self.store.get_tenant_row("goods_receipt_notes", grn_id, ctx.tenant_id)
                    if hasattr(self.store, "get_tenant_row")
                    else self.store.grns_by_id.get(grn_id)
                )
                if not grn_row:
                    raise HttpError(404, "GRN_NOT_FOUND", f"GRN {grn_id} not found.")
                assert_entity_scope(ctx, grn_row, f"GRN {grn_id}")
                plant_id = str(payload.get("plantId") or grn_row.get("plant_id") or ctx.plant_id or "P01")
                assert_plant_access(ctx, plant_id, f"Plant {plant_id}")
                if grn_row.get("plant_id") and grn_row.get("plant_id") != plant_id:
                    raise HttpError(403, "PLANT_SCOPE_MISMATCH", f"GRN {grn_id} belongs to plant {grn_row.get('plant_id')}.")

                resolved_po_id = str(grn_row.get("po_id") or "")
                if po_id and po_id != resolved_po_id:
                    raise HttpError(400, "INVALID_RETURN_SOURCE", f"GRN {grn_id} belongs to PO {resolved_po_id}, not {po_id}.")
                po_id = resolved_po_id

                po_row = (
                    self.store.get_tenant_row("purchase_orders", po_id, ctx.tenant_id)
                    if po_id and hasattr(self.store, "get_tenant_row")
                    else (self.store.po_by_id.get(po_id) if po_id else None)
                )
                if po_row:
                    assert_entity_scope(ctx, po_row, f"PO {po_id}")
                    supplier_id = str(po_row.get("supplier_id") or "")
                    currency_code = str(po_row.get("currency_code") or "INR")

                grn_lines = [
                    gl
                    for gl in self.store.get_tenant_table("grn_lines", ctx.tenant_id)
                    if gl.get("grn_id") == grn_id
                ]
                grn_lines_by_id = {gl["grn_line_id"]: gl for gl in grn_lines if gl.get("grn_line_id")}
                po_lines_by_id = {
                    pl["po_line_id"]: pl
                    for pl in self.store.get_tenant_table("purchase_order_lines", ctx.tenant_id)
                    if pl.get("po_id") == po_id and pl.get("po_line_id")
                }

                returned_by_grn_line: Dict[str, float] = {}
                for ex in existing_items:
                    gl_id = ex.get("grn_line_id") or ""
                    if gl_id:
                        returned_by_grn_line[gl_id] = returned_by_grn_line.get(gl_id, 0.0) + _num(ex.get("requested_qty"))

                req_by_grn_line: Dict[str, float] = {}
                for raw_it in raw_items:
                    if not isinstance(raw_it, dict):
                        raise HttpError(400, "INVALID_RETURN_ITEMS", "Each item must be an object.")
                    gl_id = str(raw_it.get("grnLineId") or "").strip()
                    qty = _num(raw_it.get("requestedQty"), -1.0)
                    if not gl_id or gl_id not in grn_lines_by_id:
                        raise HttpError(400, "INVALID_GRN_LINE", f"GRN line {gl_id or 'UNKNOWN'} not found on GRN {grn_id}.")
                    if qty <= 0:
                        raise HttpError(400, "INVALID_RETURN_QTY", "requestedQty must be greater than 0.")
                    req_by_grn_line[gl_id] = req_by_grn_line.get(gl_id, 0.0) + qty

                    gl_row = grn_lines_by_id[gl_id]
                    eligible_qty = _num(gl_row.get("qty_received"))
                    already = returned_by_grn_line.get(gl_id, 0.0)
                    if already + req_by_grn_line[gl_id] > eligible_qty + 1e-6:
                        raise HttpError(
                            409,
                            "RETURN_QUANTITY_EXCEEDED",
                            f"Cumulative return quantity {already + req_by_grn_line[gl_id]} exceeds received quantity {eligible_qty} for GRN line {gl_id}.",
                        )

                    pl_id = str(gl_row.get("po_line_id") or "")
                    pl_row = po_lines_by_id.get(pl_id)
                    prepared_items.append(
                        {
                            "order_item_id": "",
                            "po_line_id": pl_id,
                            "grn_line_id": gl_id,
                            "product_id": "",
                            "material_id": str((pl_row.get("material_id") if pl_row else "") or raw_it.get("materialId") or ""),
                            "lot_id": str(gl_row.get("lot_id") or raw_it.get("lotId") or ""),
                            "requested_qty": qty,
                            "unit_price": _num(pl_row.get("unit_price")) if pl_row else 0.0,
                            "currency_code": currency_code,
                        }
                    )

            now = self._now_str()
            reason_notes = str(payload.get("reasonNotes") or "").strip()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                rma_id = f"RMA-{self._next_seq_number('return_authorizations', 'rma_id', 'RMA-'):06d}"
                rma_row: CsvRow = {
                    "rma_id": rma_id,
                    "return_type": return_type,
                    "order_id": order_id,
                    "shipment_id": shipment_id,
                    "po_id": po_id,
                    "grn_id": grn_id,
                    "customer_id": customer_id,
                    "supplier_id": supplier_id,
                    "reason_code": reason_code,
                    "reason_notes": reason_notes,
                    "status": "requested",
                    "requested_by": ctx.user_id,
                    "authorized_by": "",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": plant_id,
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("return_authorizations", rma_row, None)
                tx.set_version(f"rma:{rma_id}", 1)

                item_seq = self._next_seq_number("return_items", "return_item_id", "RMAI-")
                created_items: List[CsvRow] = []
                for idx, pit in enumerate(prepared_items):
                    ri_id = f"RMAI-{item_seq + idx:06d}"
                    ri_row: CsvRow = {
                        "return_item_id": ri_id,
                        "rma_id": rma_id,
                        "order_item_id": pit["order_item_id"],
                        "po_line_id": pit["po_line_id"],
                        "grn_line_id": pit["grn_line_id"],
                        "product_id": pit["product_id"],
                        "material_id": pit["material_id"],
                        "lot_id": pit["lot_id"],
                        "requested_qty": self._fmt_qty(pit["requested_qty"]),
                        "received_qty": "0",
                        "unit_price": self._fmt_qty(pit["unit_price"]),
                        "currency_code": pit["currency_code"],
                        "disposition": "",
                        "qc_inspection_id": "",
                        "dispatch_ref": "",
                        "dispatched_at": "",
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": now,
                        "updated_at": now,
                    }
                    tx.upsert("return_items", ri_row, None)
                    created_items.append(ri_row)

                response_payload = {
                    "id": rma_id,
                    "rmaId": rma_id,
                    "returnType": return_type,
                    "orderId": order_id or None,
                    "shipmentId": shipment_id or None,
                    "poId": po_id or None,
                    "grnId": grn_id or None,
                    "customerId": customer_id or None,
                    "supplierId": supplier_id or None,
                    "reasonCode": reason_code,
                    "reasonNotes": reason_notes or None,
                    "status": "requested",
                    "requestedBy": ctx.user_id,
                    "authorizedBy": None,
                    "plantId": plant_id,
                    "itemCount": len(created_items),
                    "totalRequestedQty": sum(pit["requested_qty"] for pit in prepared_items),
                    "version": 1,
                    "createdAt": now,
                    "updatedAt": now,
                    "items": [self._format_return_item(ri) for ri in created_items],
                }

                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=source_lock_id,
                        request_hash=request_hash,
                        status_code=201,
                        response=response_payload,
                    )

                def _after() -> None:
                    live_rma = self.store.get_live_row("return_authorizations", rma_id) or rma_row
                    self.store.rmas_by_id[rma_id] = live_rma
                    for ri in created_items:
                        live_ri = self.store.get_live_row("return_items", ri["return_item_id"]) or ri
                        self.store.push_group(self.store.return_items_by_rma_id, rma_id, live_ri)

                tx.on_after_commit(_after)
                return response_payload

            return self.store.run_transaction(self._actor(ctx), "CREATE_RMA", _tx_fn)

    def authorize_return(
        self,
        rma_id: str,
        ctx: RequestContext,
        *,
        expected_version: Optional[int] = None,
    ) -> Dict[str, Any]:
        with self._distributed_lock(
            [f"rma:{ctx.tenant_id}:{rma_id}"],
            refresh_tables=["return_authorizations", "return_items"],
            row_locks=[("return_authorizations", rma_id)],
        ):
            rma = (
                self.store.get_tenant_row("return_authorizations", rma_id, ctx.tenant_id)
                if hasattr(self.store, "get_tenant_row")
                else self.store.rmas_by_id.get(rma_id)
            )
            if not rma:
                raise HttpError(404, "RMA_NOT_FOUND", f"Return authorization {rma_id} not found.")
            assert_entity_scope(ctx, rma, f"RMA {rma_id}")
            current_version = self.store.get_version(f"rma:{rma_id}")
            if expected_version is not None and current_version != expected_version:
                raise HttpError(
                    409,
                    "VERSION_CONFLICT",
                    f"Expected version v{expected_version}, but active version is v{current_version}.",
                )
            if rma.get("status") != "requested":
                raise HttpError(409, "INVALID_RMA_STATE", f"RMA {rma_id} is in status '{rma.get('status')}', expected 'requested'.")

            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                next_rma: CsvRow = {
                    **rma,
                    "status": "authorized",
                    "authorized_by": ctx.user_id,
                    "updated_at": now,
                }
                tx.upsert("return_authorizations", next_rma, rma)
                nxt_ver = tx.bump_version(f"rma:{rma_id}")

                def _after() -> None:
                    self.store.rmas_by_id[rma_id] = self.store.get_live_row("return_authorizations", rma_id) or next_rma

                tx.on_after_commit(_after)
                return {**self._format_return_summary(next_rma, ctx), "version": nxt_ver}

            return self.store.run_transaction(self._actor(ctx), "AUTHORIZE_RMA", _tx_fn)

    def _resolve_return_item_material(self, item: CsvRow, tenant_id: str, override_material: str = "") -> str:
        if override_material:
            return override_material
        if item.get("material_id"):
            return str(item["material_id"])
        prod_id = str(item.get("product_id") or "")
        if prod_id:
            boms = [
                b for b in self.store.boms_by_product_id.get(prod_id, [])
                if not b.get("tenant_id") or b.get("tenant_id") == tenant_id
            ]
            for b in boms:
                bis = [
                    bi for bi in self.store.bom_items_by_bom_id.get(b["bom_id"], [])
                    if not bi.get("tenant_id") or bi.get("tenant_id") == tenant_id
                ]
                if bis and bis[0].get("material_id"):
                    return str(bis[0]["material_id"])
            return prod_id
        raise HttpError(400, "RETURN_MATERIAL_UNRESOLVED", f"Unable to resolve material for return item {item.get('return_item_id')}.")

    def receive_customer_return(
        self,
        rma_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        raw_items = payload.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            raise HttpError(400, "INVALID_RECEIVE_ITEMS", "items must be a non-empty list.")
        expected_version = payload.get("expectedVersion")
        notes = str(payload.get("notes") or "").strip()

        operation = "POST:/returns/receive"
        request_hash = json.dumps(
            {"rmaId": rma_id, "items": raw_items, "notes": notes, "expectedVersion": expected_version},
            sort_keys=True,
        )

        with self._distributed_lock(
            [f"rma:{ctx.tenant_id}:{rma_id}", f"stock-tenant:{ctx.tenant_id}"],
            refresh_tables=[
                "return_authorizations",
                "return_items",
                "qc_inspections",
                "inventory_stock",
                "inventory_movements",
                "boms",
                "bom_items",
            ],
            row_locks=[("return_authorizations", rma_id)],
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, rma_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            rma = (
                self.store.get_tenant_row("return_authorizations", rma_id, ctx.tenant_id)
                if hasattr(self.store, "get_tenant_row")
                else self.store.rmas_by_id.get(rma_id)
            )
            if not rma:
                raise HttpError(404, "RMA_NOT_FOUND", f"Return authorization {rma_id} not found.")
            assert_entity_scope(ctx, rma, f"RMA {rma_id}")
            plant_id = str(rma.get("plant_id") or ctx.plant_id or "P01")
            assert_plant_access(ctx, plant_id, f"Plant {plant_id}")

            if rma.get("return_type") != "customer_return":
                raise HttpError(
                    409,
                    "INVALID_RETURN_TYPE_FOR_RECEIPT",
                    f"RMA {rma_id} has return_type '{rma.get('return_type')}'; customer return receipt requires 'customer_return'.",
                )
            if rma.get("status") not in ("authorized", "partially_received"):
                raise HttpError(
                    409,
                    "INVALID_RMA_STATE",
                    f"RMA {rma_id} is in status '{rma.get('status')}', expected 'authorized' or 'partially_received'.",
                )

            current_version = self.store.get_version(f"rma:{rma_id}")
            if expected_version is not None and current_version != expected_version:
                raise HttpError(
                    409,
                    "VERSION_CONFLICT",
                    f"Expected version v{expected_version}, but active version is v{current_version}.",
                )

            rma_items = [
                it for it in self.store.return_items_by_rma_id.get(rma_id, [])
                if self._in_tenant(it, ctx) is not None
            ]
            items_by_id = {it["return_item_id"]: it for it in rma_items if it.get("return_item_id")}

            disp_to_qc = {"restock": "pass", "quarantine": "conditional", "scrap": "fail"}
            disp_to_mov = {
                "restock": "RMA_CUSTOMER_RESTOCK",
                "quarantine": "RMA_CUSTOMER_QUARANTINE",
                "scrap": "RMA_CUSTOMER_SCRAP",
            }
            disp_to_bucket = {
                "restock": "on_hand",
                "quarantine": "qc_hold",
                "scrap": "damaged_rejected",
            }

            pending_qty_by_item: Dict[str, float] = {}
            validated_lines: List[Dict[str, Any]] = []
            for raw_it in raw_items:
                if not isinstance(raw_it, dict):
                    raise HttpError(400, "INVALID_RECEIVE_ITEMS", "Each receive item must be an object.")
                ri_id = str(raw_it.get("returnItemId") or "").strip()
                if not ri_id or ri_id not in items_by_id:
                    raise HttpError(404, "RETURN_ITEM_NOT_FOUND", f"Return item {ri_id or 'UNKNOWN'} not found on RMA {rma_id}.")

                qty = _num(raw_it.get("receivedQty"), -1.0)
                if qty <= 0:
                    raise HttpError(400, "INVALID_RECEIVE_QTY", "receivedQty must be greater than 0.")

                disp = str(raw_it.get("disposition") or "").strip().lower()
                if disp not in disp_to_qc:
                    raise HttpError(
                        400,
                        "INVALID_DISPOSITION",
                        'disposition must be "restock", "quarantine", or "scrap".',
                    )
                qc_result = str(raw_it.get("qcResult") or disp_to_qc[disp]).strip().lower()
                if qc_result not in ("pass", "conditional", "fail"):
                    raise HttpError(400, "INVALID_QC_RESULT", 'qcResult must be "pass", "conditional", or "fail".')
                if qc_result != disp_to_qc[disp]:
                    raise HttpError(
                        400,
                        "QC_DISPOSITION_MISMATCH",
                        f'qcResult "{qc_result}" contradicts disposition "{disp}" (expected "{disp_to_qc[disp]}").',
                    )

                src_item = items_by_id[ri_id]
                pending_qty_by_item[ri_id] = pending_qty_by_item.get(ri_id, 0.0) + qty
                already_rec = _num(src_item.get("received_qty"))
                req_qty = _num(src_item.get("requested_qty"))
                if already_rec + pending_qty_by_item[ri_id] > req_qty + 1e-6:
                    raise HttpError(
                        409,
                        "RECEIVE_QUANTITY_EXCEEDED",
                        f"Cumulative received quantity {already_rec + pending_qty_by_item[ri_id]} exceeds authorized quantity {req_qty} for return item {ri_id}.",
                    )

                lot_id = str(raw_it.get("lotId") or src_item.get("lot_id") or "")
                mat_id = self._resolve_return_item_material(
                    src_item, ctx.tenant_id, str(raw_it.get("materialId") or "").strip()
                )
                validated_lines.append(
                    {
                        "src_item": src_item,
                        "qty": qty,
                        "disposition": disp,
                        "qc_result": qc_result,
                        "lot_id": lot_id,
                        "material_id": mat_id,
                        "notes": str(raw_it.get("notes") or notes or f"Customer return {rma_id} ({disp})"),
                    }
                )

            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                insp_seq = self._next_seq_number("qc_inspections", "inspection_id", "INSP-")
                mov_seq = self._next_seq_number("inventory_movements", "movement_id", "MOV-")
                stk_seq = self._next_seq_number("inventory_stock", "stock_id", "STK-")
                stk_created = 0

                # Track latest in-tx state per return_item and per stock_key to support multiple lines safely
                tx_items: Dict[str, CsvRow] = {k: dict(v) for k, v in items_by_id.items()}
                tx_stock_after: Dict[str, Tuple[CsvRow, Optional[CsvRow]]] = {}
                created_qcs: List[CsvRow] = []
                created_movs: List[CsvRow] = []

                for idx, entry in enumerate(validated_lines):
                    src = tx_items[entry["src_item"]["return_item_id"]]
                    ri_id = src["return_item_id"]
                    qty = entry["qty"]
                    disp = entry["disposition"]

                    insp_id = f"INSP-{insp_seq + idx:06d}"
                    qc_row: CsvRow = {
                        "inspection_id": insp_id,
                        "grn_line_id": ri_id,
                        "result": entry["qc_result"],
                        "defects": entry["notes"],
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": now,
                        "updated_at": now,
                    }
                    tx.upsert("qc_inspections", qc_row, None)
                    created_qcs.append(qc_row)

                    new_rec_qty = _num(src.get("received_qty")) + qty
                    next_item: CsvRow = {
                        **src,
                        "received_qty": self._fmt_qty(new_rec_qty),
                        "disposition": disp,
                        "qc_inspection_id": insp_id,
                        "lot_id": entry["lot_id"] or src.get("lot_id", ""),
                        "material_id": entry["material_id"],
                        "updated_at": now,
                    }
                    tx.upsert("return_items", next_item, items_by_id[ri_id] if src is tx_items[ri_id] else src)
                    tx_items[ri_id] = next_item

                    mat_id = entry["material_id"]
                    lot_id = entry["lot_id"]
                    stk_key = f"{mat_id}:{lot_id}"
                    if stk_key in tx_stock_after:
                        cur_stk, orig_prev = tx_stock_after[stk_key]
                    else:
                        existing_stk = self._find_stock_row(ctx.tenant_id, plant_id, mat_id, lot_id)
                        if existing_stk is None:
                            sid = f"STK-{stk_seq + stk_created:06d}"
                            stk_created += 1
                            cur_stk = {
                                "stock_id": sid,
                                "location_id": f"LOC-{plant_id}-RET",
                                "material_id": mat_id,
                                "lot_id": lot_id,
                                "on_hand": "0",
                                "allocated": "0",
                                "reserved": "0",
                                "damaged_rejected": "0",
                                "blocked": "0",
                                "qc_hold": "0",
                                "in_transit": "0",
                                "tenant_id": ctx.tenant_id,
                                "plant_id": plant_id,
                                "created_at": now,
                                "updated_at": now,
                            }
                            orig_prev = None
                        else:
                            cur_stk = existing_stk
                            orig_prev = existing_stk

                    bucket_col = disp_to_bucket[disp]
                    upd_stk: CsvRow = {
                        **cur_stk,
                        bucket_col: self._fmt_qty(_num(cur_stk.get(bucket_col)) + qty),
                        "updated_at": now,
                    }
                    tx.upsert("inventory_stock", upd_stk, orig_prev)
                    tx_stock_after[stk_key] = (upd_stk, orig_prev)

                    mov_row: CsvRow = {
                        "movement_id": f"MOV-{mov_seq + idx:07d}",
                        "material_id": mat_id,
                        "location_id": upd_stk.get("location_id", ""),
                        "lot_id": lot_id,
                        "movement_type": disp_to_mov[disp],
                        "quantity": self._fmt_qty(qty),
                        "reference": f"{rma_id}:{ri_id}",
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": now,
                        "updated_at": now,
                    }
                    tx.upsert("inventory_movements", mov_row, None)
                    created_movs.append(mov_row)

                all_received = all(
                    _num(it.get("received_qty")) >= _num(it.get("requested_qty")) - 1e-6
                    for it in tx_items.values()
                )
                next_status = "disposed" if all_received else "partially_received"
                next_rma: CsvRow = {**rma, "status": next_status, "updated_at": now}
                tx.upsert("return_authorizations", next_rma, rma)
                nxt_ver = tx.bump_version(f"rma:{rma_id}")

                resp = {
                    "id": rma_id,
                    "rmaId": rma_id,
                    "status": next_status,
                    "version": nxt_ver,
                    "receivedLines": [
                        {
                            "returnItemId": entry["src_item"]["return_item_id"],
                            "receivedQty": entry["qty"],
                            "disposition": entry["disposition"],
                            "qcInspectionId": created_qcs[idx]["inspection_id"],
                            "movementId": created_movs[idx]["movement_id"],
                        }
                        for idx, entry in enumerate(validated_lines)
                    ],
                    "items": [self._format_return_item(tx_items[k]) for k in items_by_id],
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=rma_id,
                        request_hash=request_hash,
                        status_code=200,
                        response=resp,
                    )

                def _after() -> None:
                    self.store.rmas_by_id[rma_id] = self.store.get_live_row("return_authorizations", rma_id) or next_rma
                    self.store.return_items_by_rma_id[rma_id] = [
                        self.store.get_live_row("return_items", k) or tx_items[k]
                        for k in items_by_id
                    ]
                    for qc in created_qcs:
                        self.store.qc_by_grn_line_id[qc["grn_line_id"]] = (
                            self.store.get_live_row("qc_inspections", qc["inspection_id"]) or qc
                        )

                tx.on_after_commit(_after)
                return resp

            return self.store.run_transaction(self._actor(ctx), "RECEIVE_CUSTOMER_RETURN", _tx_fn)

    def dispatch_supplier_return(
        self,
        rma_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        raw_items = payload.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            raise HttpError(400, "INVALID_DISPATCH_ITEMS", "items must be a non-empty list.")
        expected_version = payload.get("expectedVersion")
        dispatch_ref = str(payload.get("dispatchRef") or "").strip()

        operation = "POST:/returns/dispatch"
        request_hash = json.dumps(
            {
                "rmaId": rma_id,
                "items": raw_items,
                "dispatchRef": dispatch_ref,
                "expectedVersion": expected_version,
            },
            sort_keys=True,
        )

        with self._distributed_lock(
            [f"rma:{ctx.tenant_id}:{rma_id}", f"stock-tenant:{ctx.tenant_id}"],
            refresh_tables=[
                "return_authorizations",
                "return_items",
                "goods_receipt_notes",
                "grn_lines",
                "purchase_orders",
                "purchase_order_lines",
                "inventory_stock",
                "inventory_movements",
            ],
            row_locks=[("return_authorizations", rma_id)],
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, rma_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            rma = (
                self.store.get_tenant_row("return_authorizations", rma_id, ctx.tenant_id)
                if hasattr(self.store, "get_tenant_row")
                else self.store.rmas_by_id.get(rma_id)
            )
            if not rma:
                raise HttpError(404, "RMA_NOT_FOUND", f"Return authorization {rma_id} not found.")
            assert_entity_scope(ctx, rma, f"RMA {rma_id}")
            plant_id = str(rma.get("plant_id") or ctx.plant_id or "P01")
            assert_plant_access(ctx, plant_id, f"Plant {plant_id}")

            if rma.get("return_type") != "supplier_return":
                raise HttpError(
                    409,
                    "INVALID_RETURN_TYPE_FOR_DISPATCH",
                    f"RMA {rma_id} has return_type '{rma.get('return_type')}'; supplier dispatch requires 'supplier_return'.",
                )
            if rma.get("status") not in ("authorized", "partially_dispatched"):
                raise HttpError(
                    409,
                    "INVALID_RMA_STATE",
                    f"RMA {rma_id} is in status '{rma.get('status')}', expected 'authorized' or 'partially_dispatched'.",
                )

            current_version = self.store.get_version(f"rma:{rma_id}")
            if expected_version is not None and current_version != expected_version:
                raise HttpError(
                    409,
                    "VERSION_CONFLICT",
                    f"Expected version v{expected_version}, but active version is v{current_version}.",
                )

            grn_id = str(rma.get("grn_id") or "")
            po_id = str(rma.get("po_id") or "")
            if grn_id:
                grn_row = (
                    self.store.get_tenant_row("goods_receipt_notes", grn_id, ctx.tenant_id)
                    if hasattr(self.store, "get_tenant_row")
                    else self.store.grns_by_id.get(grn_id)
                )
                if not grn_row:
                    raise HttpError(404, "GRN_NOT_FOUND", f"Linked GRN {grn_id} not found.")
                assert_entity_scope(ctx, grn_row, f"GRN {grn_id}")
            if po_id:
                po_row = (
                    self.store.get_tenant_row("purchase_orders", po_id, ctx.tenant_id)
                    if hasattr(self.store, "get_tenant_row")
                    else self.store.po_by_id.get(po_id)
                )
                if not po_row:
                    raise HttpError(404, "PO_NOT_FOUND", f"Linked Purchase Order {po_id} not found.")
                assert_entity_scope(ctx, po_row, f"PO {po_id}")
                if rma.get("supplier_id") and po_row.get("supplier_id") and rma.get("supplier_id") != po_row.get("supplier_id"):
                    raise HttpError(400, "INVALID_RETURN_SOURCE", "RMA supplier_id does not match Purchase Order supplier.")

            rma_items = [
                it for it in self.store.return_items_by_rma_id.get(rma_id, [])
                if self._in_tenant(it, ctx) is not None
            ]
            items_by_id = {it["return_item_id"]: it for it in rma_items if it.get("return_item_id")}

            pending_qty_by_item: Dict[str, float] = {}
            pending_bucket_deductions: Dict[str, float] = {}
            validated_lines: List[Dict[str, Any]] = []
            for raw_it in raw_items:
                if not isinstance(raw_it, dict):
                    raise HttpError(400, "INVALID_DISPATCH_ITEMS", "Each dispatch item must be an object.")
                ri_id = str(raw_it.get("returnItemId") or "").strip()
                if not ri_id or ri_id not in items_by_id:
                    raise HttpError(404, "RETURN_ITEM_NOT_FOUND", f"Return item {ri_id or 'UNKNOWN'} not found on RMA {rma_id}.")

                qty = _num(raw_it.get("dispatchedQty"), -1.0)
                if qty <= 0:
                    raise HttpError(400, "INVALID_DISPATCH_QTY", "dispatchedQty must be greater than 0.")

                src_item = items_by_id[ri_id]
                pending_qty_by_item[ri_id] = pending_qty_by_item.get(ri_id, 0.0) + qty
                already_disp = _num(src_item.get("received_qty"))
                req_qty = _num(src_item.get("requested_qty"))
                if already_disp + pending_qty_by_item[ri_id] > req_qty + 1e-6:
                    raise HttpError(
                        409,
                        "DISPATCH_QUANTITY_EXCEEDED",
                        f"Cumulative dispatched quantity {already_disp + pending_qty_by_item[ri_id]} exceeds authorized quantity {req_qty} for return item {ri_id}.",
                    )

                mat_id = str(src_item.get("material_id") or raw_it.get("materialId") or "").strip()
                if not mat_id:
                    raise HttpError(400, "RETURN_MATERIAL_UNRESOLVED", f"Unable to resolve material for return item {ri_id}.")
                lot_id = str(raw_it.get("lotId") or src_item.get("lot_id") or "")
                stk_row = self._find_stock_row(ctx.tenant_id, plant_id, mat_id, lot_id)
                if stk_row is None:
                    raise HttpError(
                        409,
                        "INSUFFICIENT_STOCK",
                        f"No inventory stock record found for material {mat_id} in plant {plant_id}.",
                    )

                req_bucket = str(raw_it.get("sourceBucket") or "").strip().lower()
                if req_bucket:
                    if req_bucket not in ("damaged_rejected", "qc_hold", "on_hand"):
                        raise HttpError(400, "INVALID_STOCK_BUCKET", 'sourceBucket must be "damaged_rejected", "qc_hold", or "on_hand".')
                    bucket_col = req_bucket
                else:
                    if _num(stk_row.get("damaged_rejected")) >= qty - 1e-6:
                        bucket_col = "damaged_rejected"
                    elif _num(stk_row.get("qc_hold")) >= qty - 1e-6:
                        bucket_col = "qc_hold"
                    else:
                        bucket_col = "damaged_rejected"

                bkey = f"{stk_row['stock_id']}:{bucket_col}"
                pending_bucket_deductions[bkey] = pending_bucket_deductions.get(bkey, 0.0) + qty
                avail = _num(stk_row.get(bucket_col))
                if avail + 1e-6 < pending_bucket_deductions[bkey]:
                    raise HttpError(
                        409,
                        "INSUFFICIENT_STOCK",
                        f"Insufficient {bucket_col} stock for material {mat_id} (available {avail}, requested {pending_bucket_deductions[bkey]}).",
                    )

                validated_lines.append(
                    {
                        "src_item": src_item,
                        "qty": qty,
                        "material_id": mat_id,
                        "lot_id": lot_id,
                        "stock_row": stk_row,
                        "bucket_col": bucket_col,
                        "dispatch_ref": str(raw_it.get("dispatchRef") or dispatch_ref or f"RTS-{rma_id}"),
                    }
                )

            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                mov_seq = self._next_seq_number("inventory_movements", "movement_id", "MOV-")
                tx_items: Dict[str, CsvRow] = {k: dict(v) for k, v in items_by_id.items()}
                tx_stock_after: Dict[str, Tuple[CsvRow, CsvRow]] = {}
                created_movs: List[CsvRow] = []

                for idx, entry in enumerate(validated_lines):
                    ri_id = entry["src_item"]["return_item_id"]
                    src = tx_items[ri_id]
                    qty = entry["qty"]
                    bucket_col = entry["bucket_col"]
                    orig_stk = entry["stock_row"]
                    sid = orig_stk["stock_id"]

                    if sid in tx_stock_after:
                        cur_stk, prev_stk = tx_stock_after[sid]
                    else:
                        cur_stk, prev_stk = orig_stk, orig_stk

                    new_bucket_val = max(0.0, _num(cur_stk.get(bucket_col)) - qty)
                    upd_stk: CsvRow = {
                        **cur_stk,
                        bucket_col: self._fmt_qty(new_bucket_val),
                        "updated_at": now,
                    }
                    tx.upsert("inventory_stock", upd_stk, prev_stk)
                    tx_stock_after[sid] = (upd_stk, prev_stk)

                    next_item: CsvRow = {
                        **src,
                        "received_qty": self._fmt_qty(_num(src.get("received_qty")) + qty),
                        "disposition": "return_to_supplier",
                        "dispatch_ref": entry["dispatch_ref"],
                        "dispatched_at": now,
                        "updated_at": now,
                    }
                    tx.upsert("return_items", next_item, items_by_id[ri_id] if src is tx_items[ri_id] else src)
                    tx_items[ri_id] = next_item

                    mov_row: CsvRow = {
                        "movement_id": f"MOV-{mov_seq + idx:07d}",
                        "material_id": entry["material_id"],
                        "location_id": upd_stk.get("location_id", ""),
                        "lot_id": entry["lot_id"],
                        "movement_type": "RMA_SUPPLIER_RETURN",
                        "quantity": self._fmt_qty(qty),
                        "reference": f"{rma_id}:{ri_id}",
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": now,
                        "updated_at": now,
                    }
                    tx.upsert("inventory_movements", mov_row, None)
                    created_movs.append(mov_row)

                all_dispatched = all(
                    _num(it.get("received_qty")) >= _num(it.get("requested_qty")) - 1e-6
                    for it in tx_items.values()
                )
                next_status = "dispatched" if all_dispatched else "partially_dispatched"
                next_rma: CsvRow = {**rma, "status": next_status, "updated_at": now}
                tx.upsert("return_authorizations", next_rma, rma)
                nxt_ver = tx.bump_version(f"rma:{rma_id}")

                resp = {
                    "id": rma_id,
                    "rmaId": rma_id,
                    "status": next_status,
                    "version": nxt_ver,
                    "dispatchedLines": [
                        {
                            "returnItemId": entry["src_item"]["return_item_id"],
                            "dispatchedQty": entry["qty"],
                            "deductedBucket": entry["bucket_col"],
                            "dispatchRef": entry["dispatch_ref"],
                            "dispatchedAt": now,
                            "movementId": created_movs[idx]["movement_id"],
                        }
                        for idx, entry in enumerate(validated_lines)
                    ],
                    "items": [self._format_return_item(tx_items[k]) for k in items_by_id],
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=rma_id,
                        request_hash=request_hash,
                        status_code=200,
                        response=resp,
                    )

                def _after() -> None:
                    self.store.rmas_by_id[rma_id] = self.store.get_live_row("return_authorizations", rma_id) or next_rma
                    self.store.return_items_by_rma_id[rma_id] = [
                        self.store.get_live_row("return_items", k) or tx_items[k]
                        for k in items_by_id
                    ]

                tx.on_after_commit(_after)
                return resp

            return self.store.run_transaction(self._actor(ctx), "DISPATCH_SUPPLIER_RETURN", _tx_fn)

    # ------------------------------------------------------------------
    # Phase 3D: Debit Notes, Adjustments, DoA Approval & Finance Handoff
    # ------------------------------------------------------------------
    def _format_debit_note_adjustment(self, adj: CsvRow) -> Dict[str, Any]:
        return {
            "adjustmentId": adj.get("adjustment_id", ""),
            "debitNoteId": adj.get("debit_note_id", ""),
            "adjustmentType": adj.get("adjustment_type", ""),
            "description": adj.get("description", ""),
            "ratePct": _num_out(adj.get("rate_pct")) if adj.get("rate_pct") not in (None, "") else None,
            "amount": _num_out(adj.get("amount")),
        }

    def _format_debit_note(self, dn: CsvRow, ctx: Optional[RequestContext] = None) -> Dict[str, Any]:
        adjs = [
            self._format_debit_note_adjustment(a)
            for a in self.store.debit_note_adjustments_by_dn_id.get(dn["debit_note_id"], [])
            if self._in_tenant(a, ctx) is not None
        ]
        return {
            "id": dn["debit_note_id"],
            "debitNoteId": dn["debit_note_id"],
            "rmaId": dn.get("rma_id", ""),
            "poId": dn.get("po_id") or None,
            "grnId": dn.get("grn_id") or None,
            "supplierId": dn.get("supplier_id", ""),
            "currencyCode": dn.get("currency_code", "INR"),
            "subtotalAmount": _num_out(dn.get("subtotal_amount")),
            "taxAmount": _num_out(dn.get("tax_amount")),
            "taxBreakdown": _safe_json_parse(dn.get("tax_breakdown_json")),
            "freightAmount": _num_out(dn.get("freight_amount")),
            "deductionsAmount": _num_out(dn.get("deductions_amount")),
            "totalAmount": _num_out(dn.get("total_amount")),
            "approvalId": dn.get("approval_id") or None,
            "financeRequestId": dn.get("finance_request_id") or None,
            "financeHandoffRef": dn.get("finance_handoff_ref") or None,
            "status": dn.get("status", "draft"),
            "issuedAt": dn.get("issued_at") or None,
            "settledAt": dn.get("settled_at") or None,
            "plantId": dn.get("plant_id", ""),
            "version": self.store.get_version(f"debit_note:{dn['debit_note_id']}"),
            "adjustments": adjs,
            "createdAt": dn.get("created_at", ""),
            "updatedAt": dn.get("updated_at", ""),
        }

    def list_debit_notes(
        self,
        *,
        plant_id: Optional[str],
        status: Optional[str] = None,
        supplier_id: Optional[str] = None,
        page: int = 1,
        limit: int = 25,
        ctx: Optional[RequestContext] = None,
    ) -> Dict[str, Any]:
        rows = self._filter_scope(self.store.get_table("debit_notes"), plant_id, ctx)
        if status and status != "ALL":
            st_low = status.strip().lower()
            rows = [r for r in rows if (r.get("status") or "").lower() == st_low]
        if supplier_id and supplier_id != "ALL":
            rows = [r for r in rows if r.get("supplier_id") == supplier_id]
        sorted_rows = sorted(rows, key=lambda r: r.get("created_at", ""), reverse=True)
        total = len(sorted_rows)
        offset = (page - 1) * limit
        items = [self._format_debit_note(r, ctx) for r in sorted_rows[offset : offset + limit]]
        return {
            "items": items,
            "pagination": {
                "total": total,
                "page": page,
                "limit": limit,
                "totalPages": max(1, math.ceil(total / limit)),
            },
        }

    def get_debit_note_detail(
        self,
        debit_note_id: str,
        plant_id: Optional[str],
        ctx: RequestContext,
    ) -> Dict[str, Any]:
        dn = (
            self.store.get_tenant_row("debit_notes", debit_note_id, ctx.tenant_id)
            if hasattr(self.store, "get_tenant_row")
            else self.store.debit_notes_by_id.get(debit_note_id)
        )
        if not dn:
            raise HttpError(404, "DEBIT_NOTE_NOT_FOUND", f"Debit note {debit_note_id} not found.")
        assert_entity_scope(ctx, dn, f"Debit Note {debit_note_id}", plant_id)
        return self._format_debit_note(dn, ctx)

    def create_debit_note(
        self,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        rma_id = str(payload.get("rmaId") or "").strip()
        if not rma_id:
            raise HttpError(400, "MISSING_RMA_ID", "rmaId is required.")

        def _non_neg_num(key: str, default: Optional[float] = None) -> float:
            raw = payload.get(key)
            if raw is None or raw == "":
                if default is not None:
                    return default
                raise HttpError(400, "MISSING_AMOUNT", f"{key} is required.")
            val = _num(raw, -1.0)
            if val < 0:
                raise HttpError(400, "INVALID_AMOUNT", f"{key} must be non-negative.")
            return val

        subtotal_amt = _non_neg_num("subtotalAmount")
        tax_amt = _non_neg_num("taxAmount", 0.0)
        freight_amt = _non_neg_num("freightAmount", 0.0)
        deductions_amt = _non_neg_num("deductionsAmount", 0.0)
        total_amt = _non_neg_num("totalAmount")

        raw_adjs = payload.get("adjustments") or []
        if not isinstance(raw_adjs, list):
            raise HttpError(400, "INVALID_ADJUSTMENTS", "adjustments must be a list.")
        validated_adjs: List[Dict[str, Any]] = []
        for raw_a in raw_adjs:
            if not isinstance(raw_a, dict):
                raise HttpError(400, "INVALID_ADJUSTMENTS", "Each adjustment must be an object.")
            atype = str(raw_a.get("adjustmentType") or "").strip().lower()
            if atype not in ("tax", "freight", "deduction"):
                raise HttpError(400, "INVALID_ADJUSTMENT_TYPE", 'adjustmentType must be "tax", "freight", or "deduction".')
            desc = str(raw_a.get("description") or "").strip()
            if not desc:
                raise HttpError(400, "MISSING_ADJUSTMENT_DESCRIPTION", "Each adjustment requires a description.")
            amt = _num(raw_a.get("amount"), -1.0)
            if amt < 0:
                raise HttpError(400, "INVALID_AMOUNT", "Adjustment amount must be non-negative.")
            rate_pct = raw_a.get("ratePct")
            validated_adjs.append(
                {
                    "adjustment_type": atype,
                    "description": desc,
                    "rate_pct": "" if rate_pct is None or rate_pct == "" else self._fmt_qty(_num(rate_pct)),
                    "amount": amt,
                }
            )

        operation = "POST:/debit-notes"
        request_hash = json.dumps(
            {
                "rmaId": rma_id,
                "grnId": payload.get("grnId"),
                "currencyCode": payload.get("currencyCode"),
                "subtotalAmount": subtotal_amt,
                "taxAmount": tax_amt,
                "freightAmount": freight_amt,
                "deductionsAmount": deductions_amt,
                "totalAmount": total_amt,
                "adjustments": raw_adjs,
            },
            sort_keys=True,
        )

        with self._distributed_lock(
            [f"debit-note-rma:{ctx.tenant_id}:{rma_id}"],
            refresh_tables=[
                "debit_notes",
                "debit_note_adjustments",
                "return_authorizations",
                "return_items",
                "goods_receipt_notes",
                "grn_lines",
                "qc_inspections",
                "purchase_orders",
            ],
            row_locks=[("return_authorizations", rma_id)],
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, rma_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            rma = (
                self.store.get_tenant_row("return_authorizations", rma_id, ctx.tenant_id)
                if hasattr(self.store, "get_tenant_row")
                else self.store.rmas_by_id.get(rma_id)
            )
            if not rma:
                raise HttpError(404, "RMA_NOT_FOUND", f"Return authorization {rma_id} not found.")
            assert_entity_scope(ctx, rma, f"RMA {rma_id}")
            plant_id = str(rma.get("plant_id") or ctx.plant_id or "P01")
            assert_plant_access(ctx, plant_id, f"Plant {plant_id}")

            if rma.get("return_type") != "supplier_return":
                raise HttpError(
                    409,
                    "INVALID_RMA_TYPE",
                    f"Debit notes require a supplier_return RMA (got '{rma.get('return_type')}').",
                )
            if rma.get("status") not in ("authorized", "partially_dispatched", "dispatched"):
                raise HttpError(
                    409,
                    "INVALID_RMA_STATE",
                    f"RMA {rma_id} is in status '{rma.get('status')}', expected authorized or dispatched.",
                )

            existing_dns = [
                d for d in self.store.get_tenant_table("debit_notes", ctx.tenant_id)
                if d.get("rma_id") == rma_id and (d.get("status") or "").lower() not in ("voided", "rejected")
            ]
            if existing_dns:
                raise HttpError(
                    409,
                    "DEBIT_NOTE_ALREADY_EXISTS",
                    f"Active debit note {existing_dns[0]['debit_note_id']} already exists for RMA {rma_id}.",
                )

            grn_id = str(payload.get("grnId") or rma.get("grn_id") or "").strip()
            if grn_id:
                if rma.get("grn_id") and grn_id != rma.get("grn_id"):
                    raise HttpError(400, "INVALID_GRN_SOURCE", f"GRN {grn_id} does not match RMA {rma_id}.")
                grn_row = (
                    self.store.get_tenant_row("goods_receipt_notes", grn_id, ctx.tenant_id)
                    if hasattr(self.store, "get_tenant_row")
                    else self.store.grns_by_id.get(grn_id)
                )
                if not grn_row:
                    raise HttpError(404, "GRN_NOT_FOUND", f"GRN {grn_id} not found.")
                assert_entity_scope(ctx, grn_row, f"GRN {grn_id}")
                grn_lines = [
                    gl for gl in self.store.get_tenant_table("grn_lines", ctx.tenant_id)
                    if gl.get("grn_id") == grn_id
                ]
                has_rejected = any(_num(gl.get("qty_rejected")) > 0 for gl in grn_lines)
                has_fail_qc = any(
                    (self.store.qc_by_grn_line_id.get(gl["grn_line_id"]) or {}).get("result") in ("fail", "conditional")
                    for gl in grn_lines
                    if gl.get("grn_line_id")
                )
                if not (has_rejected or has_fail_qc):
                    raise HttpError(
                        409,
                        "GRN_NOT_REJECTED",
                        f"GRN {grn_id} has no rejected quantity or failed/conditional QC inspection.",
                    )

            po_id = str(rma.get("po_id") or payload.get("poId") or "").strip()
            supplier_id = str(payload.get("supplierId") or rma.get("supplier_id") or "").strip()
            if not supplier_id:
                raise HttpError(400, "MISSING_SUPPLIER_ID", "supplierId is required.")
            if rma.get("supplier_id") and supplier_id != rma.get("supplier_id"):
                raise HttpError(400, "SUPPLIER_MISMATCH", f"supplierId {supplier_id} does not match RMA supplier {rma.get('supplier_id')}.")

            rma_items = [
                it for it in self.store.return_items_by_rma_id.get(rma_id, [])
                if self._in_tenant(it, ctx) is not None
            ]
            expected_currency = str((rma_items[0].get("currency_code") if rma_items else "") or "INR")
            currency_code = str(payload.get("currencyCode") or expected_currency).strip().upper()
            if rma_items and rma_items[0].get("currency_code") and currency_code != str(rma_items[0]["currency_code"]).upper():
                raise HttpError(
                    400,
                    "CURRENCY_MISMATCH",
                    f"currencyCode {currency_code} does not match RMA currency {rma_items[0]['currency_code']}.",
                )

            now = self._now_str()
            tax_breakdown_json = json.dumps(payload.get("taxBreakdown")) if payload.get("taxBreakdown") is not None else ""

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                dn_id = f"DN-{self._next_seq_number('debit_notes', 'debit_note_id', 'DN-'):06d}"
                dn_row: CsvRow = {
                    "debit_note_id": dn_id,
                    "rma_id": rma_id,
                    "po_id": po_id,
                    "grn_id": grn_id,
                    "supplier_id": supplier_id,
                    "currency_code": currency_code,
                    "subtotal_amount": self._fmt_qty(subtotal_amt),
                    "tax_amount": self._fmt_qty(tax_amt),
                    "tax_breakdown_json": tax_breakdown_json,
                    "freight_amount": self._fmt_qty(freight_amt),
                    "deductions_amount": self._fmt_qty(deductions_amt),
                    "total_amount": self._fmt_qty(total_amt),
                    "approval_id": "",
                    "finance_request_id": "",
                    "finance_handoff_ref": "",
                    "status": "draft",
                    "issued_at": "",
                    "settled_at": "",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": plant_id,
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("debit_notes", dn_row, None)
                tx.set_version(f"debit_note:{dn_id}", 1)

                adj_seq = self._next_seq_number("debit_note_adjustments", "adjustment_id", "DNA-")
                created_adjs: List[CsvRow] = []
                for idx, va in enumerate(validated_adjs):
                    adj_id = f"DNA-{adj_seq + idx:06d}"
                    adj_row: CsvRow = {
                        "adjustment_id": adj_id,
                        "debit_note_id": dn_id,
                        "adjustment_type": va["adjustment_type"],
                        "description": va["description"],
                        "rate_pct": va["rate_pct"],
                        "amount": self._fmt_qty(va["amount"]),
                        "tenant_id": ctx.tenant_id,
                        "plant_id": plant_id,
                        "created_at": now,
                        "updated_at": now,
                    }
                    tx.upsert("debit_note_adjustments", adj_row, None)
                    created_adjs.append(adj_row)

                resp = {
                    **self._format_debit_note(dn_row, ctx),
                    "version": 1,
                    "adjustments": [self._format_debit_note_adjustment(a) for a in created_adjs],
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=rma_id,
                        request_hash=request_hash,
                        status_code=201,
                        response=resp,
                    )

                def _after() -> None:
                    live_dn = self.store.get_live_row("debit_notes", dn_id) or dn_row
                    self.store.debit_notes_by_id[dn_id] = live_dn
                    self.store.push_group(self.store.debit_notes_by_rma_id, rma_id, live_dn)
                    for a in created_adjs:
                        live_a = self.store.get_live_row("debit_note_adjustments", a["adjustment_id"]) or a
                        self.store.push_group(self.store.debit_note_adjustments_by_dn_id, dn_id, live_a)

                tx.on_after_commit(_after)
                return resp

            return self.store.run_transaction(self._actor(ctx), "CREATE_DEBIT_NOTE", _tx_fn)

    def submit_debit_note(
        self,
        debit_note_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        expected_version = payload.get("expectedVersion")
        operation = "POST:/debit-notes/submit"
        request_hash = json.dumps({"debitNoteId": debit_note_id, "expectedVersion": expected_version}, sort_keys=True)

        with self._distributed_lock(
            [f"debit-note:{ctx.tenant_id}:{debit_note_id}"],
            refresh_tables=["debit_notes", "debit_note_adjustments", "approval_requests", "approval_steps", "policy_rules"],
            row_locks=[("debit_notes", debit_note_id)],
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, debit_note_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            dn = (
                self.store.get_tenant_row("debit_notes", debit_note_id, ctx.tenant_id)
                if hasattr(self.store, "get_tenant_row")
                else self.store.debit_notes_by_id.get(debit_note_id)
            )
            if not dn:
                raise HttpError(404, "DEBIT_NOTE_NOT_FOUND", f"Debit note {debit_note_id} not found.")
            assert_entity_scope(ctx, dn, f"Debit Note {debit_note_id}")
            plant_id = str(dn.get("plant_id") or ctx.plant_id or "P01")
            assert_plant_access(ctx, plant_id, f"Plant {plant_id}")

            if dn.get("status") != "draft":
                raise HttpError(
                    409,
                    "INVALID_DEBIT_NOTE_STATE",
                    f"Debit note {debit_note_id} is in status '{dn.get('status')}', expected 'draft'.",
                )
            current_version = self.store.get_version(f"debit_note:{debit_note_id}")
            if expected_version is not None and current_version != expected_version:
                raise HttpError(
                    409,
                    "VERSION_CONFLICT",
                    f"Expected version v{expected_version}, but active version is v{current_version}.",
                )
            total_amt = _num(dn.get("total_amount"))
            if total_amt <= 0:
                raise HttpError(400, "INVALID_AMOUNT", "Debit note totalAmount must be greater than 0 before submission.")

            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                apr_row, step_rows = self._stage_centralized_approval(
                    tx,
                    subject_type="debit_note",
                    subject_id=debit_note_id,
                    amount=total_amt,
                    plant_id=plant_id,
                    ctx=ctx,
                    task_id=debit_note_id,
                    now=now,
                )
                next_dn: CsvRow = {
                    **dn,
                    "status": "pending_approval",
                    "approval_id": apr_row["approval_id"],
                    "updated_at": now,
                }
                tx.upsert("debit_notes", next_dn, dn)
                nxt_ver = tx.bump_version(f"debit_note:{debit_note_id}")

                resp = {
                    **self._format_debit_note(next_dn, ctx),
                    "version": nxt_ver,
                    "approvalVersion": 1,
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=debit_note_id,
                        request_hash=request_hash,
                        status_code=200,
                        response=resp,
                    )

                def _after() -> None:
                    live_dn = self.store.get_live_row("debit_notes", debit_note_id) or next_dn
                    self.store.debit_notes_by_id[debit_note_id] = live_dn
                    live_apr = self.store.get_live_row("approval_requests", apr_row["approval_id"]) or apr_row
                    self.store.approvals_by_id[apr_row["approval_id"]] = live_apr
                    self.store.push_group(self.store.approvals_by_subject_id, debit_note_id, live_apr)
                    self.store.approval_steps_by_approval_id[apr_row["approval_id"]] = [
                        self.store.get_live_row("approval_steps", s["approval_step_id"]) or s
                        for s in step_rows
                    ]

                tx.on_after_commit(_after)
                return resp

            return self.store.run_transaction(self._actor(ctx), "SUBMIT_DEBIT_NOTE", _tx_fn)

    def handoff_debit_note_to_finance(
        self,
        debit_note_id: str,
        payload: Dict[str, Any],
        ctx: RequestContext,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        expected_version = payload.get("expectedVersion")
        finance_ref = str(payload.get("financeRef") or f"FIN-DN-{debit_note_id}").strip()
        operation = "POST:/debit-notes/finance-handoff"
        request_hash = json.dumps(
            {"debitNoteId": debit_note_id, "financeRef": finance_ref, "expectedVersion": expected_version},
            sort_keys=True,
        )

        with self._distributed_lock(
            [f"debit-note:{ctx.tenant_id}:{debit_note_id}"],
            refresh_tables=["debit_notes", "debit_note_adjustments", "finance_requests"],
            row_locks=[("debit_notes", debit_note_id)],
        ):
            replayed = self._lookup_idempotent_replay(ctx, operation, debit_note_id, idempotency_key, request_hash)
            if replayed is not None:
                return replayed

            dn = (
                self.store.get_tenant_row("debit_notes", debit_note_id, ctx.tenant_id)
                if hasattr(self.store, "get_tenant_row")
                else self.store.debit_notes_by_id.get(debit_note_id)
            )
            if not dn:
                raise HttpError(404, "DEBIT_NOTE_NOT_FOUND", f"Debit note {debit_note_id} not found.")
            assert_entity_scope(ctx, dn, f"Debit Note {debit_note_id}")
            plant_id = str(dn.get("plant_id") or ctx.plant_id or "P01")
            assert_plant_access(ctx, plant_id, f"Plant {plant_id}")

            if dn.get("status") != "approved":
                raise HttpError(
                    409,
                    "INVALID_DEBIT_NOTE_STATE",
                    f"Debit note {debit_note_id} is in status '{dn.get('status')}', expected 'approved' before Finance handoff.",
                )
            current_version = self.store.get_version(f"debit_note:{debit_note_id}")
            if expected_version is not None and current_version != expected_version:
                raise HttpError(
                    409,
                    "VERSION_CONFLICT",
                    f"Expected version v{expected_version}, but active version is v{current_version}.",
                )

            now = self._now_str()

            def _tx_fn(tx: StoreTransaction) -> Dict[str, Any]:
                fin_req_id = f"FINR-{self._next_seq_number('finance_requests', 'finance_request_id', 'FINR-'):06d}"
                fin_row: CsvRow = {
                    "finance_request_id": fin_req_id,
                    "request_type": "debit_note_handoff",
                    "workflow_id": debit_note_id,
                    "order_id": dn.get("rma_id", ""),
                    "requested_by": ctx.user_id,
                    "status": "pending_settlement",
                    "finance_response_ref": finance_ref,
                    "requested_at": now,
                    "answered_at": "",
                    "tenant_id": ctx.tenant_id,
                    "plant_id": plant_id,
                    "created_at": now,
                    "updated_at": now,
                }
                tx.upsert("finance_requests", fin_row, None)

                next_dn: CsvRow = {
                    **dn,
                    "status": "handed_off",
                    "finance_request_id": fin_req_id,
                    "finance_handoff_ref": finance_ref,
                    "updated_at": now,
                }
                tx.upsert("debit_notes", next_dn, dn)
                nxt_ver = tx.bump_version(f"debit_note:{debit_note_id}")

                resp = {
                    **self._format_debit_note(next_dn, ctx),
                    "version": nxt_ver,
                    "financeHandoffStatus": "pending_settlement",
                }
                if idempotency_key:
                    tx.save_idempotency(
                        raw_key=idempotency_key,
                        operation=operation,
                        target_id=debit_note_id,
                        request_hash=request_hash,
                        status_code=200,
                        response=resp,
                    )

                def _after() -> None:
                    self.store.debit_notes_by_id[debit_note_id] = self.store.get_live_row("debit_notes", debit_note_id) or next_dn

                tx.on_after_commit(_after)
                return resp

            return self.store.run_transaction(self._actor(ctx), "FINANCE_HANDOFF_DEBIT_NOTE", _tx_fn)


