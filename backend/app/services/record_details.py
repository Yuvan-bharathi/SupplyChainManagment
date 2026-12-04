"""
Read-only detail records for transfers, suppliers, ASNs, goods receipts, audit
events, workflows and agent tasks.

All share one shape so the UI renders them with one component:
    {kind, id, title, status, fields: [{label, value, href?}],
     sections: [{title, columns, rows, emptyText}]}
A cell is a string, number, None, or {"text", "href"}. Values come from database
rows only; missing data stays None.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence
from urllib.parse import quote

from app.middleware.context import HttpError, RequestContext, assert_entity_scope, assert_tenant_access

Row = Dict[str, str]

TRANSFER_TABLES = ("transfer_proposals", "materials", "plants", "inventory_movements", "approval_requests")
SUPPLIER_TABLES = (
    "suppliers",
    "supplier_materials",
    "materials",
    "supplier_scorecards",
    "supplier_risk_assessments",
    "supplier_delay_events",
    "capa_tasks",
    "purchase_orders",
    "supplier_quotes",
)
ASN_TABLES = ("asns", "asn_lines", "purchase_orders", "purchase_order_lines", "suppliers", "materials", "goods_receipt_notes")
RECEIPT_TABLES = (
    "goods_receipt_notes",
    "grn_lines",
    "qc_inspections",
    "purchase_orders",
    "purchase_order_lines",
    "suppliers",
    "materials",
    "inventory_movements",
    "debit_note_drafts",
)
TASK_TABLES = ("workflow_tasks", "agents", "llm_calls", "agent_tool_executions", "grounding_checks", "workflow_exceptions")
EVENT_TABLES = TASK_TABLES + ("workflow_events", "workflows")
WORKFLOW_TABLES = (
    "workflows",
    "workflow_events",
    "workflow_tasks",
    "workflow_exceptions",
    "approval_requests",
    "agents",
    "inbound_messages",
    "trade_documents",
)

MAX_ROWS = 100
AUDIT_SCAN_LIMIT = 2000


def link(path: str, record_id: Optional[str]) -> Any:
    if not record_id:
        return None
    return {"text": record_id, "href": f"{path}/{quote(str(record_id), safe='')}"}


def field(label: str, value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return {"label": label, "value": value["text"], "href": value["href"]}
    return {"label": label, "value": value if value not in ("",) else None}


def section(title: str, columns: Sequence[str], rows: Iterable[Sequence[Any]], empty: str = "No records.") -> Dict[str, Any]:
    all_rows = [[None if cell == "" else cell for cell in row] for row in rows]
    out = {"title": title, "columns": list(columns), "rows": all_rows[:MAX_ROWS], "emptyText": empty}
    if len(all_rows) > MAX_ROWS:
        out["title"] = f"{title} (latest {MAX_ROWS} of {len(all_rows)})"
    return out


def record(kind: str, record_id: str, title: str, status: Optional[str], fields: list, sections: list) -> Dict[str, Any]:
    return {"kind": kind, "id": record_id, "title": title, "status": status or None, "fields": fields, "sections": sections}


class RecordDetails:
    def __init__(self, service: Any) -> None:
        self.service = service

    @property
    def store(self) -> Any:
        return self.service.store

    # ------------------------------------------------------------------ helpers
    def _tenant_rows(self, table: str, ctx: RequestContext) -> List[Row]:
        return [r for r in self.store.get_table(table) if r.get("tenant_id") == ctx.tenant_id]

    def _scoped(self, table: str, ctx: RequestContext) -> List[Row]:
        """Tenant rows limited to the caller's allowed plants."""
        return self.service._filter_scope(self.store.get_table(table), None, ctx)

    def _where(self, table: str, ctx: RequestContext, column: str, value: str) -> List[Row]:
        return [r for r in self._scoped(table, ctx) if r.get(column) == value]

    def _get(self, table: str, column: str, value: str, ctx: RequestContext, label: str) -> Row:
        row = next((r for r in self._tenant_rows(table, ctx) if r.get(column) == value), None)
        if not row:
            raise HttpError(404, "RECORD_NOT_FOUND", f"{label} {value} not found.")
        assert_entity_scope(ctx, row, f"{label} {value}")
        return row

    def _names(self, table: str, key: str, ctx: RequestContext, name: str = "name") -> Dict[str, str]:
        return {r[key]: r.get(name, "") for r in self._tenant_rows(table, ctx) if r.get(key)}

    # ---------------------------------------------------------------- transfers
    def transfer(self, transfer_id: str, ctx: RequestContext) -> Dict[str, Any]:
        row = next((r for r in self._tenant_rows("transfer_proposals", ctx) if r.get("transfer_id") == transfer_id), None)
        if not row:
            raise HttpError(404, "RECORD_NOT_FOUND", f"Transfer {transfer_id} not found.")
        assert_tenant_access(ctx, row.get("tenant_id"), f"Transfer {transfer_id}")
        plants = {row.get("plant_id"), row.get("from_plant"), row.get("to_plant")}
        if "system.all" not in ctx.permissions and not plants & set(ctx.allowed_plants):
            raise HttpError(403, "PLANT_ACCESS_DENIED", f"Transfer {transfer_id} is outside your plants.")
        materials = self._names("materials", "material_id", ctx)
        movements = [m for m in self._tenant_rows("inventory_movements", ctx) if m.get("reference") == transfer_id]
        approvals = [a for a in self._tenant_rows("approval_requests", ctx) if a.get("subject_id") == transfer_id]
        return record(
            "transfer",
            transfer_id,
            f"Stock transfer {transfer_id}",
            row.get("status"),
            [
                field("Material", link("/app/inventory/materials", row.get("material_id"))),
                field("Material name", materials.get(row.get("material_id", ""))),
                field("Quantity", row.get("quantity")),
                field("From plant", row.get("from_plant")),
                field("To plant", row.get("to_plant")),
                field("Proposed by run", link("/app/agent-operations/tasks", row.get("run_id"))),
                field("Created", row.get("created_at")),
                field("Updated", row.get("updated_at")),
            ],
            [
                section(
                    "Approvals",
                    ["Approval", "Status", "Level", "Requested", "Decided"],
                    [
                        [link("/app/approvals", a.get("approval_id")), a.get("status"), a.get("approval_level"), a.get("requested_at"), a.get("response_at")]
                        for a in approvals
                    ],
                    "No approval record for this transfer.",
                ),
                section(
                    "Stock movements",
                    ["Movement", "Type", "Quantity", "Plant", "Time"],
                    [[m.get("movement_id"), m.get("movement_type"), m.get("quantity"), m.get("plant_id"), m.get("created_at")] for m in movements],
                    "No stock has moved yet.",
                ),
            ],
        )

    # ---------------------------------------------------------------- suppliers
    def supplier(self, supplier_id: str, ctx: RequestContext, *, performance_only: bool = False) -> Dict[str, Any]:
        row = self._get("suppliers", "supplier_id", supplier_id, ctx, "Supplier")
        materials = self._names("materials", "material_id", ctx)
        pos = self._where("purchase_orders", ctx, "supplier_id", supplier_id)
        po_ids = {p.get("po_id") for p in pos}
        scorecards = sorted(self._where("supplier_scorecards", ctx, "supplier_id", supplier_id), key=lambda r: r.get("period", ""), reverse=True)
        risks = sorted(self._where("supplier_risk_assessments", ctx, "supplier_id", supplier_id), key=lambda r: r.get("created_at", ""), reverse=True)
        delays = sorted(
            (d for d in self._scoped("supplier_delay_events", ctx) if d.get("po_id") in po_ids),
            key=lambda r: r.get("created_at", ""),
            reverse=True,
        )
        capas = self._where("capa_tasks", ctx, "supplier_id", supplier_id)

        performance = [
            section(
                "Scorecards",
                ["Period", "On time %", "Fill rate %", "Reject rate %"],
                [[s.get("period"), s.get("on_time_pct"), s.get("fill_rate"), s.get("reject_rate")] for s in scorecards],
            ),
            section(
                "Risk assessments",
                ["Assessed", "Level", "Reason"],
                [[r.get("created_at"), r.get("risk_level"), r.get("reason")] for r in risks],
            ),
            section(
                "Delivery date changes",
                ["Purchase order", "Was", "Now", "Reported"],
                [[link("/app/procurement/purchase-orders", d.get("po_id")), d.get("old_date"), d.get("new_date"), d.get("created_at")] for d in delays],
            ),
            section(
                "Corrective actions",
                ["CAPA", "Issue", "Owner", "Due", "Status"],
                [[c.get("capa_id"), c.get("issue"), c.get("owner"), c.get("due_date"), c.get("status")] for c in capas],
            ),
        ]
        sections = performance
        if not performance_only:
            sections = [
                section(
                    "Supplied materials",
                    ["Material", "Name", "Price", "Currency", "Lead time (days)", "MOQ", "Approved"],
                    [
                        [
                            link("/app/inventory/materials", m.get("material_id")),
                            materials.get(m.get("material_id", "")),
                            m.get("current_price"),
                            m.get("currency_code"),
                            m.get("avg_lead_time"),
                            m.get("moq"),
                            "Yes" if str(m.get("approved")).lower() == "true" else "No",
                        ]
                        for m in self._where("supplier_materials", ctx, "supplier_id", supplier_id)
                    ],
                ),
                section(
                    "Purchase orders",
                    ["Purchase order", "Status", "Total", "Currency", "Created"],
                    [
                        [link("/app/procurement/purchase-orders", p.get("po_id")), p.get("status"), p.get("total_cost"), p.get("currency_code"), p.get("created_at")]
                        for p in sorted(pos, key=lambda r: r.get("created_at", ""), reverse=True)
                    ],
                ),
                *performance,
            ]
        return record(
            "supplier",
            supplier_id,
            f"{row.get('name') or supplier_id}{' performance' if performance_only else ''}",
            f"Risk tier {row['risk_tier']}" if row.get("risk_tier") else None,
            [
                field("Supplier ID", supplier_id),
                field("Country", row.get("country")),
                field("Email", row.get("email")),
                field("GSTIN", row.get("gstin")),
            ],
            sections,
        )

    # ------------------------------------------------------------------ inbound
    def _po_line_materials(self, ctx: RequestContext) -> Dict[str, str]:
        return self._names("purchase_order_lines", "po_line_id", ctx, name="material_id")

    def asn(self, asn_id: str, ctx: RequestContext) -> Dict[str, Any]:
        row = self._get("asns", "asn_id", asn_id, ctx, "ASN")
        line_materials = self._po_line_materials(ctx)
        materials = self._names("materials", "material_id", ctx)
        suppliers = self._names("suppliers", "supplier_id", ctx)
        lines = self._where("asn_lines", ctx, "asn_id", asn_id)
        receipts = self._where("goods_receipt_notes", ctx, "asn_id", asn_id)
        return record(
            "asn",
            asn_id,
            f"Advance shipment notice {asn_id}",
            None,
            [
                field("Purchase order", link("/app/procurement/purchase-orders", row.get("po_id"))),
                field("Supplier", link("/app/suppliers", row.get("supplier_id"))),
                field("Supplier name", suppliers.get(row.get("supplier_id", ""))),
                field("Ship date", row.get("ship_date")),
                field("ETA", row.get("eta")),
                field("E-way bill", row.get("eway_bill_no")),
                field("Plant", row.get("plant_id")),
            ],
            [
                section(
                    "Lines",
                    ["ASN line", "PO line", "Material", "Name", "Quantity", "Lot"],
                    [
                        [
                            l.get("asn_line_id"),
                            l.get("po_line_id"),
                            line_materials.get(l.get("po_line_id", "")),
                            materials.get(line_materials.get(l.get("po_line_id", ""), "")),
                            l.get("quantity"),
                            l.get("lot_no"),
                        ]
                        for l in lines
                    ],
                ),
                section(
                    "Goods receipts",
                    ["Receipt", "Arrived", "Status"],
                    [[link("/app/inbound/receipts", g.get("grn_id")), g.get("arrival_date"), g.get("status")] for g in receipts],
                    "Not received yet.",
                ),
            ],
        )

    def receipt(self, grn_id: str, ctx: RequestContext) -> Dict[str, Any]:
        row = self._get("goods_receipt_notes", "grn_id", grn_id, ctx, "Goods receipt")
        line_materials = self._po_line_materials(ctx)
        materials = self._names("materials", "material_id", ctx)
        lines = self._where("grn_lines", ctx, "grn_id", grn_id)
        line_ids = {l.get("grn_line_id") for l in lines}
        po = next((p for p in self._tenant_rows("purchase_orders", ctx) if p.get("po_id") == row.get("po_id")), {})
        suppliers = self._names("suppliers", "supplier_id", ctx)
        inspections = [q for q in self._scoped("qc_inspections", ctx) if q.get("grn_line_id") in line_ids]
        movements = [m for m in self._scoped("inventory_movements", ctx) if m.get("reference") == grn_id]
        debits = [d for d in self._scoped("debit_note_drafts", ctx) if d.get("grn_line_id") in line_ids]
        return record(
            "receipt",
            grn_id,
            f"Goods receipt {grn_id}",
            row.get("status"),
            [
                field("Purchase order", link("/app/procurement/purchase-orders", row.get("po_id"))),
                field("ASN", link("/app/inbound/asns", row.get("asn_id"))),
                field("Supplier", suppliers.get(po.get("supplier_id", ""))),
                field("Arrived", row.get("arrival_date")),
                field("Plant", row.get("plant_id")),
            ],
            [
                section(
                    "Lines",
                    ["Line", "Material", "Name", "Received", "Accepted", "Rejected", "Lot"],
                    [
                        [
                            l.get("grn_line_id"),
                            line_materials.get(l.get("po_line_id", "")),
                            materials.get(line_materials.get(l.get("po_line_id", ""), "")),
                            l.get("qty_received"),
                            l.get("qty_accepted"),
                            l.get("qty_rejected"),
                            l.get("lot_id"),
                        ]
                        for l in lines
                    ],
                ),
                section(
                    "Quality inspections",
                    ["Inspection", "Line", "Result", "Defects"],
                    [[q.get("inspection_id"), q.get("grn_line_id"), q.get("result"), q.get("defects")] for q in inspections],
                ),
                section(
                    "Stock movements",
                    ["Movement", "Type", "Quantity", "Time"],
                    [[m.get("movement_id"), m.get("movement_type"), m.get("quantity"), m.get("created_at")] for m in movements],
                ),
                section(
                    "Debit note drafts",
                    ["Draft", "Amount", "Reason", "Status"],
                    [[d.get("draft_id"), d.get("amount"), d.get("reason"), d.get("status")] for d in debits],
                ),
            ],
        )

    # ------------------------------------------------------------- agent tasks
    def task(self, task_id: str, ctx: RequestContext) -> Dict[str, Any]:
        row = self._get("workflow_tasks", "task_id", task_id, ctx, "Agent task")
        agents = self._names("agents", "agent_id", ctx)
        grounding = self._where("grounding_checks", ctx, "task_id", task_id)
        return record(
            "agent_task",
            task_id,
            f"Agent task {task_id}",
            row.get("status"),
            [
                field("Agent", agents.get(row.get("agent_id", "")) or row.get("agent_id")),
                field("Workflow", link("/app/audit/workflows", row.get("workflow_id"))),
                field("Confidence", row.get("confidence")),
                field("Summary", row.get("llm_reasoning_summary")),
                field("Input", row.get("input_payload")),
                field("Response", row.get("agent_response_contract")),
                field("Created", row.get("created_at")),
                field("Updated", row.get("updated_at")),
            ],
            [
                section(
                    "Model calls",
                    ["Call", "Provider", "Model", "Input tokens", "Output tokens", "Latency (ms)", "Cost (USD)", "Status"],
                    [
                        [
                            link("/app/audit/events", c.get("call_id")),
                            c.get("provider"),
                            c.get("model"),
                            c.get("input_tokens"),
                            c.get("output_tokens"),
                            c.get("latency_ms"),
                            c.get("cost_usd"),
                            c.get("status"),
                        ]
                        for c in self._where("llm_calls", ctx, "task_id", task_id)
                    ],
                ),
                section(
                    "Tool calls",
                    ["Execution", "Tool", "Status", "Duration (ms)", "Executed"],
                    [
                        [t.get("execution_id"), t.get("tool_name"), t.get("status"), t.get("duration_ms"), t.get("executed_at")]
                        for t in self._where("agent_tool_executions", ctx, "task_id", task_id)
                    ],
                ),
                section(
                    "Grounding checks",
                    ["Check", "Figures checked", "Ungrounded", "Passed"],
                    [[g.get("check_id"), g.get("numbers_checked"), g.get("ungrounded_count"), g.get("passed")] for g in grounding],
                    "No grounding check recorded.",
                ),
                section(
                    "Exceptions",
                    ["Exception", "Type", "Status", "Recommendation"],
                    [
                        [link("/app/exceptions", e.get("exception_id")), e.get("exception_type"), e.get("status"), e.get("recommendation")]
                        for e in self._where("workflow_exceptions", ctx, "task_id", task_id)
                    ],
                ),
            ],
        )

    # -------------------------------------------------------------------- audit
    def _mutations(self, ctx: RequestContext) -> List[Dict[str, Any]]:
        """Human and system actions written by this application, newest first."""
        allowed = set(ctx.allowed_plants)
        return [
            e
            for e in self.store.persistence.get_audit_entries(AUDIT_SCAN_LIMIT)
            if e.get("tenant_id") == ctx.tenant_id
            and ("system.all" in ctx.permissions or not e.get("plant_id") or e.get("plant_id") in allowed)
        ]

    def list_actions(self, *, page: int, limit: int, ctx: RequestContext) -> Dict[str, Any]:
        paged = self.service._paginate(self._mutations(ctx), page, limit)
        paged["items"] = [
            {
                "id": f"ACT-{e.get('seq_id')}",
                "action": e.get("action"),
                "tableName": e.get("table_name"),
                "recordId": e.get("pk_id"),
                "actorUserId": e.get("actor_user_id"),
                "actorRole": e.get("actor_role"),
                "plantId": e.get("plant_id") or None,
                "createdAt": str(e.get("created_at") or ""),
            }
            for e in paged["items"]
        ]
        return paged

    def audit_event(self, event_id: str, ctx: RequestContext) -> Dict[str, Any]:
        if event_id.startswith("ACT-"):
            entry = next((e for e in self._mutations(ctx) if f"ACT-{e.get('seq_id')}" == event_id), None)
            if not entry:
                raise HttpError(404, "RECORD_NOT_FOUND", f"Audit event {event_id} not found.")
            return record(
                "audit_action",
                event_id,
                f"Recorded action {entry.get('action')}",
                None,
                [
                    field("Table", entry.get("table_name")),
                    field("Record", entry.get("pk_id")),
                    field("Actor", entry.get("actor_user_id")),
                    field("Role", entry.get("actor_role")),
                    field("Plant", entry.get("plant_id")),
                    field("Time", str(entry.get("created_at") or "")),
                    field("Before", entry.get("before_json")),
                    field("After", entry.get("after_json")),
                ],
                [],
            )

        call = next((c for c in self._scoped("llm_calls", ctx) if c.get("call_id") == event_id), None)
        if call:
            agents = self._names("agents", "agent_id", ctx)
            return record(
                "model_call",
                event_id,
                f"Model call {event_id}",
                call.get("status"),
                [
                    field("Agent task", link("/app/agent-operations/tasks", call.get("task_id"))),
                    field("Agent", agents.get(call.get("agent_id", "")) or call.get("agent_id")),
                    field("Provider", call.get("provider")),
                    field("Model", call.get("model")),
                    field("Prompt version", call.get("prompt_version")),
                    field("Input tokens", call.get("input_tokens")),
                    field("Output tokens", call.get("output_tokens")),
                    field("Latency (ms)", call.get("latency_ms")),
                    field("Cost (USD)", call.get("cost_usd")),
                    field("Time", call.get("created_at")),
                ],
                [],
            )

        event = self._get("workflow_events", "event_id", event_id, ctx, "Audit event")
        return record(
            "workflow_event",
            event_id,
            f"Workflow event {event.get('event_type')}",
            None,
            [
                field("Workflow", link("/app/audit/workflows", event.get("workflow_id"))),
                field("Time", event.get("timestamp") or event.get("created_at")),
                field("Payload", event.get("payload")),
            ],
            [],
        )

    def workflow(self, workflow_id: str, ctx: RequestContext) -> Dict[str, Any]:
        row = self._get("workflows", "workflow_id", workflow_id, ctx, "Workflow")
        agents = self._names("agents", "agent_id", ctx)
        tasks = self._where("workflow_tasks", ctx, "workflow_id", workflow_id)
        task_ids = {t.get("task_id") for t in tasks}
        events = sorted(
            self._where("workflow_events", ctx, "workflow_id", workflow_id),
            key=lambda e: e.get("timestamp") or e.get("created_at") or "",
        )
        approvals = [a for a in self._scoped("approval_requests", ctx) if a.get("task_id") in task_ids]
        return record(
            "workflow",
            workflow_id,
            f"Workflow {workflow_id}",
            row.get("status"),
            [
                field("Order", link("/app/orders", row.get("order_id"))),
                field("Started", row.get("started_at")),
                field("Plant", row.get("plant_id")),
            ],
            [
                section(
                    "Events",
                    ["Event", "Type", "Time", "Detail"],
                    [
                        [link("/app/audit/events", e.get("event_id")), e.get("event_type"), e.get("timestamp") or e.get("created_at"), e.get("payload")]
                        for e in events
                    ],
                ),
                section(
                    "Agent tasks",
                    ["Task", "Agent", "Status", "Summary"],
                    [
                        [link("/app/agent-operations/tasks", t.get("task_id")), agents.get(t.get("agent_id", "")), t.get("status"), t.get("llm_reasoning_summary")]
                        for t in tasks
                    ],
                ),
                section(
                    "Approvals",
                    ["Approval", "Subject", "Status", "Decision notes"],
                    [
                        [link("/app/approvals", a.get("approval_id")), a.get("subject_id"), a.get("status"), a.get("decision_reason")]
                        for a in approvals
                    ],
                ),
                section(
                    "Inbound messages",
                    ["Message", "Channel", "Sender", "Received"],
                    [
                        [m.get("message_id"), m.get("channel"), m.get("sender"), m.get("received_at")]
                        for m in self._where("inbound_messages", ctx, "workflow_id", workflow_id)
                    ],
                ),
                section(
                    "Documents",
                    ["Document", "Type", "Stored at"],
                    [
                        [d.get("document_id"), d.get("doc_type"), d.get("file_path")]
                        for d in self._where("trade_documents", ctx, "workflow_id", workflow_id)
                    ],
                ),
                section(
                    "Exceptions",
                    ["Exception", "Type", "Status"],
                    [
                        [link("/app/exceptions", e.get("exception_id")), e.get("exception_type"), e.get("status")]
                        for e in self._where("workflow_exceptions", ctx, "workflow_id", workflow_id)
                    ],
                ),
            ],
        )
