"""
Procurement read models: RFQs, quotes, awards, purchase orders, quote
attachments and recommendation evidence.

Every value returned here comes from a database row or a calculation on rows.
Where there is no data the field is None, never a placeholder.
"""

from __future__ import annotations

import io
import math
import zipfile
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from app.data import attachment_store
from app.middleware.context import HttpError, RequestContext, assert_entity_scope

Row = Dict[str, str]

# Tables each read needs (PostgreSQL loads tables lazily per tenant).
RFQ_TABLES = (
    "rfqs",
    "rfq_suppliers",
    "supplier_quotes",
    "award_decisions",
    "purchase_orders",
    "purchase_order_lines",
    "replenishment_proposals",
    "suppliers",
    "supplier_scorecards",
    "materials",
    "users_and_roles",
    "approval_requests",
)
PO_TABLES = (
    "purchase_orders",
    "purchase_order_lines",
    "suppliers",
    "materials",
    "approval_requests",
    "approval_steps",
    "users_and_roles",
)
EVIDENCE_TABLES = RFQ_TABLES + (
    "approval_steps",
    "supplier_risk_assessments",
    "agents",
    "workflow_tasks",
    "grounding_checks",
)
MATERIAL_TABLES = ("materials", "supplier_materials")

PDF_TYPE = "application/pdf"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
XLS_TYPE = "application/vnd.ms-excel"

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_UNZIPPED_BYTES = 60 * 1024 * 1024
PREVIEW_MAX_SHEETS = 5
PREVIEW_MAX_ROWS = 200
PREVIEW_MAX_COLS = 40
HISTORY_MAX_ROWS = 2000


def _num(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _out(value: Any) -> Any:
    parsed = _num(value)
    if parsed is None:
        return None
    return int(parsed) if parsed.is_integer() else parsed


def _true(value: Any) -> bool:
    return str(value).strip().lower() in ("true", "1", "t", "yes")


def sniff_content_type(file_name: str, content: bytes) -> Optional[str]:
    """Type is decided from extension AND file signature; the stored value is not trusted."""
    name = (file_name or "").lower()
    if name.endswith(".pdf") and content.startswith(b"%PDF-"):
        return PDF_TYPE
    if name.endswith(".xlsx") and content.startswith(b"PK\x03\x04"):
        return XLSX_TYPE
    if name.endswith(".xls") and content.startswith(b"\xd0\xcf\x11\xe0"):
        return XLS_TYPE
    return None


class ProcurementReads:
    def __init__(self, service: Any) -> None:
        self.service = service

    @property
    def store(self) -> Any:
        return self.service.store

    # ------------------------------------------------------------------ helpers
    def _tenant(self, rows: List[Row], ctx: RequestContext) -> List[Row]:
        return [r for r in rows if r.get("tenant_id") == ctx.tenant_id]

    def _find(self, table: str, field: str, value: str, ctx: RequestContext) -> Optional[Row]:
        if not value:
            return None
        return next(
            (r for r in self.store.get_table(table) if r.get(field) == value and r.get("tenant_id") == ctx.tenant_id),
            None,
        )

    def _index(self, table: str, field: str, ctx: RequestContext) -> Dict[str, Row]:
        return {r[field]: r for r in self.store.get_table(table) if r.get(field) and r.get("tenant_id") == ctx.tenant_id}

    def _user_label(self, user_id: str) -> Optional[str]:
        if not user_id:
            return None
        user = self.store.users_by_id.get(user_id)
        return f"{user['name']} ({user['role']})" if user else user_id

    def requirement_for(self, rfq: Row, ctx: RequestContext) -> Optional[Row]:
        """The replenishment proposal holds the material and quantity of an RFQ."""
        return self._find("replenishment_proposals", "proposal_id", rfq.get("proposal_id", ""), ctx)

    def _latest(self, table: str, supplier_id: str, order_by: str, ctx: RequestContext) -> Optional[Row]:
        rows = [
            r
            for r in self.store.get_table(table)
            if r.get("supplier_id") == supplier_id and r.get("tenant_id") == ctx.tenant_id
        ]
        return max(rows, key=lambda r: r.get(order_by, "")) if rows else None

    def _award_for(self, rfq_id: str, ctx: RequestContext) -> Optional[Row]:
        return next(iter(self._tenant(self.store.awards_by_rfq_id.get(rfq_id, []), ctx)), None)

    def _po_for_rfq(self, rfq_id: str, ctx: RequestContext) -> Optional[Row]:
        return self._find("purchase_orders", "rfq_id", rfq_id, ctx)

    def _recommendation_approval_id(
        self, award: Optional[Row], po: Optional[Row], ctx: RequestContext
    ) -> Optional[str]:
        if award:
            rows = [
                a
                for a in self.store.approvals_by_subject_id.get(award["award_id"], [])
                if a.get("subject_type") == "award_decision" and a.get("tenant_id") == ctx.tenant_id
            ]
            if rows:
                return rows[-1]["approval_id"]
        if award and po and po.get("approval_id"):
            return po["approval_id"]
        return None

    def _attachments(self, quote_ids: List[str], ctx: RequestContext) -> Tuple[bool, List[Dict[str, Any]]]:
        try:
            return True, attachment_store.list_for_quotes(self.store.persistence, ctx.tenant_id, quote_ids)
        except attachment_store.AttachmentStorageUnavailable:
            return False, []

    @staticmethod
    def _attachment_dto(row: Dict[str, Any]) -> Dict[str, Any]:
        name = (row.get("file_name") or "").lower()
        kind = "pdf" if name.endswith(".pdf") else "excel" if name.endswith((".xlsx", ".xls")) else "other"
        return {
            "attachmentId": row["attachment_id"],
            "quoteId": row["quote_id"],
            "fileName": row["file_name"],
            "kind": kind,
            "previewable": name.endswith((".pdf", ".xlsx")),
            "sizeBytes": int(row.get("size_bytes") or 0),
            "receivedAt": row.get("received_at") or row.get("created_at") or None,
            "sourceMessageId": row.get("source_message_id") or None,
        }

    def _quote_dto(self, quote: Row, ctx: RequestContext) -> Dict[str, Any]:
        supplier_id = quote.get("supplier_id", "")
        supplier = self.service._in_tenant(self.store.suppliers_by_id.get(supplier_id), ctx) or {}
        scorecard = self._latest("supplier_scorecards", supplier_id, "period", ctx)
        reject_rate = _num(scorecard.get("reject_rate")) if scorecard else None
        return {
            "quoteId": quote["quote_id"],
            "supplierId": supplier_id,
            "supplierName": supplier.get("name") or supplier_id,
            "supplierCountry": supplier.get("country") or None,
            "riskTier": supplier.get("risk_tier") or None,
            "unitPrice": _out(quote.get("price")),
            "currencyCode": quote.get("currency_code") or None,
            "freightInr": _out(quote.get("freight")),
            "dutyTaxInr": _out(quote.get("duty_tax")),
            "landedCostInr": _out(quote.get("landed_cost")),
            "leadTimeDays": _out(quote.get("lead_time")),
            "paymentTerms": quote.get("payment_terms") or None,
            "validUntil": quote.get("valid_until") or None,
            "qualityRating": None if reject_rate is None else round(100 - reject_rate, 1),
            "isRecommended": _true(quote.get("is_selected")),
        }

    def _rfq_dto(
        self,
        rfq: Row,
        ctx: RequestContext,
        attachment_counts: Optional[Dict[str, int]],
    ) -> Dict[str, Any]:
        rfq_id = rfq["rfq_id"]
        requirement = self.requirement_for(rfq, ctx)
        material_id = requirement.get("material_id") if requirement else None
        material = self.service._in_tenant(self.store.materials_by_id.get(material_id or ""), ctx) or {}

        award = self._award_for(rfq_id, ctx)
        quotes = []
        for quote in self._tenant(self.store.quotes_by_rfq_id.get(rfq_id, []), ctx):
            dto = self._quote_dto(quote, ctx)
            # A recorded recommendation wins over the quote's selection flag.
            if award:
                dto["isRecommended"] = dto["quoteId"] == award.get("quote_id")
            dto["attachmentCount"] = None if attachment_counts is None else attachment_counts.get(quote["quote_id"], 0)
            quotes.append(dto)

        invited = []
        for invite in self._tenant(self.store.rfq_suppliers_by_rfq_id.get(rfq_id, []), ctx):
            supplier = self.store.suppliers_by_id.get(invite.get("supplier_id", "")) or {}
            invited.append(
                {
                    "supplierId": invite.get("supplier_id", ""),
                    "supplierName": supplier.get("name") or invite.get("supplier_id", ""),
                    "responseStatus": invite.get("response_status") or None,
                    "sentAt": invite.get("sent_at") or None,
                }
            )

        po = self._po_for_rfq(rfq_id, ctx)
        return {
            "id": rfq_id,
            "rfqNumber": rfq_id,
            "proposalId": rfq.get("proposal_id", ""),
            "plantId": rfq.get("plant_id", ""),
            "materialId": material_id,
            "materialName": material.get("name") or None,
            "unitOfMeasure": material.get("unit_of_measure") or None,
            "targetQuantity": _out(requirement.get("qty_needed")) if requirement else None,
            "requiredDate": rfq.get("deadline", ""),
            "status": (rfq.get("status") or "").upper(),
            "invitedSuppliers": invited,
            "quotes": quotes,
            "awardDecision": (
                {
                    "awardId": award["award_id"],
                    "quoteId": award.get("quote_id", ""),
                    "recommendedBy": award.get("recommended_by", ""),
                    "decidedBy": self._user_label(award.get("decided_by", "")),
                    "reason": award.get("reason", ""),
                    "decidedAt": award.get("decided_at", ""),
                }
                if award
                else None
            ),
            "linkedPoId": po["po_id"] if po else None,
            "recommendationApprovalId": self._recommendation_approval_id(award, po, ctx),
        }

    def _rfq_dtos(self, rfqs: List[Row], ctx: RequestContext) -> Tuple[bool, List[Dict[str, Any]]]:
        quote_ids = [q["quote_id"] for r in rfqs for q in self.store.quotes_by_rfq_id.get(r["rfq_id"], [])]
        available, attachments = self._attachments(quote_ids, ctx)
        counts: Optional[Dict[str, int]] = None
        if available:
            counts = {}
            for item in attachments:
                counts[item["quote_id"]] = counts.get(item["quote_id"], 0) + 1
        return available, [self._rfq_dto(r, ctx, counts) for r in rfqs]

    def _scoped_rfq(self, rfq_id: str, ctx: RequestContext) -> Row:
        rfq = self._find("rfqs", "rfq_id", rfq_id, ctx)
        if not rfq:
            raise HttpError(404, "RFQ_NOT_FOUND", f"RFQ {rfq_id} not found.")
        assert_entity_scope(ctx, rfq, f"RFQ {rfq_id}")
        return rfq

    # --------------------------------------------------------------------- reads
    def list_rfqs(self, *, plant_id: Optional[str], page: int, limit: int, ctx: RequestContext) -> Dict[str, Any]:
        rows = list(reversed(self.service._filter_scope(self.store.get_table("rfqs"), plant_id, ctx)))
        paged = self.service._paginate(rows, page, limit)
        available, items = self._rfq_dtos(paged["items"], ctx)
        paged["items"] = items
        paged["attachmentStorageAvailable"] = available
        return paged

    def get_rfq(self, rfq_id: str, ctx: RequestContext) -> Dict[str, Any]:
        available, items = self._rfq_dtos([self._scoped_rfq(rfq_id, ctx)], ctx)
        return {**items[0], "attachmentStorageAvailable": available}

    def list_awards(self, *, plant_id: Optional[str], page: int, limit: int, ctx: RequestContext) -> Dict[str, Any]:
        rows = self.service._filter_scope(self.store.get_table("award_decisions"), plant_id, ctx)
        rows = sorted(rows, key=lambda a: a.get("decided_at", ""), reverse=True)
        paged = self.service._paginate(rows, page, limit)
        quotes = self._index("supplier_quotes", "quote_id", ctx)
        items = []
        for award in paged["items"]:
            quote = quotes.get(award.get("quote_id", ""))
            po = self._po_for_rfq(award.get("rfq_id", ""), ctx)
            items.append(
                {
                    "awardId": award["award_id"],
                    "rfqId": award.get("rfq_id", ""),
                    "quoteId": award.get("quote_id", ""),
                    "supplierName": self._quote_dto(quote, ctx)["supplierName"] if quote else None,
                    "reason": award.get("reason", ""),
                    "awardedQuantity": _out(award.get("awarded_quantity")),
                    "decidedBy": self._user_label(award.get("decided_by", "")),
                    "decidedAt": award.get("decided_at", ""),
                    "poId": po["po_id"] if po else None,
                    "recommendationApprovalId": self._recommendation_approval_id(award, po, ctx),
                }
            )
        paged["items"] = items
        return paged

    def _approval_summary(self, approval_id: str, ctx: RequestContext) -> Optional[Dict[str, Any]]:
        approval = self._find("approval_requests", "approval_id", approval_id, ctx)
        if not approval:
            return None
        steps = sorted(
            self._tenant(self.store.approval_steps_by_approval_id.get(approval_id, []), ctx),
            key=lambda s: int(_num(s.get("sequence")) or 1),
        )
        return {
            "approvalId": approval_id,
            "subjectType": approval.get("subject_type", ""),
            "subjectReference": approval.get("subject_id", ""),
            "status": approval.get("status", ""),
            "approvalLevel": approval.get("approval_level", ""),
            "amountInr": _out(approval.get("amount")),
            "assignedTo": self._user_label(approval.get("approver_user_id", "")),
            "decisionReason": approval.get("decision_reason") or None,
            "requestedAt": approval.get("requested_at") or None,
            "respondedAt": approval.get("response_at") or None,
            "dueAt": approval.get("due_at") or None,
            "version": self.store.get_version(f"approval:{approval_id}"),
            "steps": [
                {
                    "sequence": _out(s.get("sequence")),
                    "approvalLevel": s.get("approval_level", ""),
                    "approverRole": s.get("approver_role", ""),
                    "approver": self._user_label(s.get("approver_user_id", "")),
                    "status": s.get("status", ""),
                    "decidedAt": s.get("decided_at") or None,
                }
                for s in steps
            ],
        }

    def get_purchase_order(self, po_id: str, ctx: RequestContext) -> Dict[str, Any]:
        po = self._find("purchase_orders", "po_id", po_id, ctx)
        if not po:
            raise HttpError(404, "PO_NOT_FOUND", f"Purchase Order {po_id} not found.")
        assert_entity_scope(ctx, po, f"Purchase Order {po_id}")
        supplier = self.store.suppliers_by_id.get(po.get("supplier_id", "")) or {}
        lines = []
        for line in self._tenant(self.store.po_lines_by_po_id.get(po_id, []), ctx):
            material = self.store.materials_by_id.get(line.get("material_id", "")) or {}
            lines.append(
                {
                    "poLineId": line.get("po_line_id", ""),
                    "materialId": line.get("material_id", ""),
                    "materialName": material.get("name") or None,
                    "quantity": _out(line.get("quantity")),
                    "unitPrice": _out(line.get("unit_price")),
                    "promisedDate": line.get("promised_date") or None,
                }
            )
        return {
            "poId": po_id,
            "rfqId": po.get("rfq_id") or None,
            "supplierId": po.get("supplier_id", ""),
            "supplierName": supplier.get("name") or po.get("supplier_id", ""),
            "budgetId": po.get("budget_id") or None,
            "totalCost": _out(po.get("total_cost")),
            "currencyCode": po.get("currency_code") or None,
            "status": po.get("status", ""),
            "plantId": po.get("plant_id", ""),
            "createdAt": po.get("created_at") or None,
            "lines": lines,
            "approval": self._approval_summary(po.get("approval_id", ""), ctx),
        }

    def list_sourcing_materials(self, *, plant_id: Optional[str], ctx: RequestContext) -> List[Dict[str, Any]]:
        approved: Dict[str, set] = {}
        for row in self._tenant(self.store.get_table("supplier_materials"), ctx):
            if _true(row.get("approved")) and (not plant_id or row.get("plant_id") in ("", None, plant_id)):
                approved.setdefault(row.get("material_id", ""), set()).add(row.get("supplier_id", ""))
        return [
            {
                "materialId": m["material_id"],
                "name": m.get("name", ""),
                "unitOfMeasure": m.get("unit_of_measure") or None,
                "approvedSupplierCount": len(approved.get(m["material_id"], ())),
            }
            for m in sorted(self._tenant(self.store.get_table("materials"), ctx), key=lambda m: m["material_id"])
        ]

    # ------------------------------------------------------------------- history
    def history(
        self,
        *,
        plant_id: Optional[str],
        ctx: RequestContext,
        date_from: str = "",
        date_to: str = "",
        material_id: str = "",
        supplier_id: str = "",
    ) -> Dict[str, Any]:
        """Totals and a row per RFQ. Dates filter on the day the RFQ was created."""
        proposals = self._index("replenishment_proposals", "proposal_id", ctx)
        quotes_by_id = self._index("supplier_quotes", "quote_id", ctx)
        pos = {p.get("rfq_id"): p for p in self._tenant(self.store.get_table("purchase_orders"), ctx) if p.get("rfq_id")}
        approvals_by_subject: Dict[Tuple[str, str], List[Row]] = {}
        for approval in self._tenant(self.store.get_table("approval_requests"), ctx):
            key = (approval.get("subject_type", ""), approval.get("subject_id", ""))
            approvals_by_subject.setdefault(key, []).append(approval)

        rows: List[Dict[str, Any]] = []
        statuses: Dict[str, int] = {}
        award_approvals = {"approved": 0, "rejected": 0, "pending": 0}
        po_approvals = {"approved": 0, "rejected": 0, "pending": 0}
        responses: Dict[str, int] = {}
        days_to_award: List[float] = []
        suppliers_seen: Dict[str, str] = {}
        materials_seen: Dict[str, str] = {}

        for rfq in self.service._filter_scope(self.store.get_table("rfqs"), plant_id, ctx):
            rfq_id = rfq["rfq_id"]
            requirement = proposals.get(rfq.get("proposal_id", "")) or {}
            material = requirement.get("material_id", "")
            invites = self._tenant(self.store.rfq_suppliers_by_rfq_id.get(rfq_id, []), ctx)
            quotes = self._tenant(self.store.quotes_by_rfq_id.get(rfq_id, []), ctx)
            involved = {r.get("supplier_id", "") for r in [*invites, *quotes]} - {""}

            # Filter choices come from everything in scope, so choosing one does not hide the others.
            if material:
                materials_seen[material] = (self.store.materials_by_id.get(material) or {}).get("name") or material
            for sid in involved:
                suppliers_seen[sid] = (self.store.suppliers_by_id.get(sid) or {}).get("name") or sid

            created = (rfq.get("created_at") or "")[:10]
            if (date_from and created < date_from) or (date_to and created > date_to):
                continue
            if material_id and material != material_id:
                continue
            if supplier_id and supplier_id not in involved:
                continue

            status = (rfq.get("status") or "").upper()
            statuses[status] = statuses.get(status, 0) + 1
            # With a supplier chosen, response figures describe that supplier only.
            for invite in invites:
                if not supplier_id or invite.get("supplier_id") == supplier_id:
                    response = invite.get("response_status") or "unknown"
                    responses[response] = responses.get(response, 0) + 1

            award = self._award_for(rfq_id, ctx)
            po = pos.get(rfq_id)
            awards_for_rfq = approvals_by_subject.get(("award_decision", award["award_id"]), []) if award else []
            for totals, items in (
                (award_approvals, awards_for_rfq),
                (po_approvals, approvals_by_subject.get(("purchase_order", po["po_id"]), []) if po else []),
            ):
                for approval in items:
                    outcome = approval.get("status", "")
                    totals[outcome] = totals.get(outcome, 0) + 1

            days = None
            if status == "AWARDED" and award and created and award.get("decided_at"):
                try:
                    days = (date.fromisoformat(award["decided_at"][:10]) - date.fromisoformat(created)).days
                    days_to_award.append(days)
                except ValueError:
                    days = None

            winner = quotes_by_id.get(award.get("quote_id", "")) if award and status == "AWARDED" else None
            outcomes = {a.get("status") for a in awards_for_rfq}
            rows.append(
                {
                    "rfqId": rfq_id,
                    "createdOn": created or None,
                    "plantId": rfq.get("plant_id", ""),
                    "materialId": material or None,
                    "materialName": materials_seen.get(material),
                    "quantity": _out(requirement.get("qty_needed")),
                    "status": status,
                    "invitedCount": len(invites),
                    "quoteCount": len(quotes),
                    "awardedSupplier": suppliers_seen.get(winner.get("supplier_id", "")) if winner else None,
                    "awardApproval": next((s for s in ("rejected", "pending", "approved") if s in outcomes), None),
                    "daysToAward": days,
                    "poId": po["po_id"] if po else None,
                }
            )

        rows.sort(key=lambda r: (r["createdOn"] or "", r["rfqId"]), reverse=True)
        invited_total = sum(responses.values())
        return {
            "summary": {
                "totalRfqs": len(rows),
                "byStatus": statuses,
                "awardApprovals": award_approvals,
                "poApprovals": po_approvals,
                "invitations": invited_total,
                "responses": responses,
                "responseRatePct": round(100 * responses.get("quoted", 0) / invited_total, 1) if invited_total else None,
                "avgDaysToAward": round(sum(days_to_award) / len(days_to_award), 1) if days_to_award else None,
            },
            "rows": rows[:HISTORY_MAX_ROWS],
            "truncated": len(rows) > HISTORY_MAX_ROWS,
            "materials": [{"id": k, "name": v} for k, v in sorted(materials_seen.items())],
            "suppliers": [{"id": k, "name": v} for k, v in sorted(suppliers_seen.items(), key=lambda kv: kv[1])],
        }

    # --------------------------------------------------------------- attachments
    def list_quote_attachments(self, quote_id: str, ctx: RequestContext) -> Dict[str, Any]:
        quote = self._find("supplier_quotes", "quote_id", quote_id, ctx)
        if not quote:
            raise HttpError(404, "QUOTE_NOT_FOUND", f"Quote {quote_id} not found.")
        assert_entity_scope(ctx, quote, f"Quote {quote_id}")
        available, rows = self._attachments([quote_id], ctx)
        return {"storageAvailable": available, "items": [self._attachment_dto(r) for r in rows]}

    def get_attachment_file(self, attachment_id: str, ctx: RequestContext) -> Tuple[str, str, bytes]:
        try:
            row = attachment_store.get_with_content(self.store.persistence, ctx.tenant_id, attachment_id)
        except attachment_store.AttachmentStorageUnavailable:
            raise HttpError(503, "ATTACHMENT_STORAGE_UNAVAILABLE", "Attachment storage is not set up in this database.")
        if not row:
            raise HttpError(404, "ATTACHMENT_NOT_FOUND", f"Attachment {attachment_id} not found.")
        assert_entity_scope(ctx, row, f"Attachment {attachment_id}")
        content = row["content"]
        if len(content) > MAX_ATTACHMENT_BYTES:
            raise HttpError(413, "ATTACHMENT_TOO_LARGE", "Attachment exceeds the 10 MB viewing limit.")
        content_type = sniff_content_type(row.get("file_name", ""), content)
        if not content_type:
            raise HttpError(415, "UNSUPPORTED_ATTACHMENT", "Only PDF and Excel attachments can be opened.")
        return row["file_name"], content_type, content

    def preview_spreadsheet(self, attachment_id: str, ctx: RequestContext) -> Dict[str, Any]:
        file_name, content_type, content = self.get_attachment_file(attachment_id, ctx)
        if content_type != XLSX_TYPE:
            raise HttpError(415, "PREVIEW_NOT_SUPPORTED", "On-screen preview is available for .xlsx files only.")
        from openpyxl import load_workbook

        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                if sum(i.file_size for i in archive.infolist()) > MAX_UNZIPPED_BYTES:
                    raise HttpError(413, "ATTACHMENT_TOO_LARGE", "Spreadsheet is too large to preview.")
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            sheets = []
            for sheet in workbook.worksheets[:PREVIEW_MAX_SHEETS]:
                rows: List[List[str]] = []
                truncated = False
                for index, values in enumerate(sheet.iter_rows(values_only=True)):
                    if index >= PREVIEW_MAX_ROWS:
                        truncated = True
                        break
                    truncated = truncated or len(values) > PREVIEW_MAX_COLS
                    rows.append(["" if v is None else str(v) for v in values[:PREVIEW_MAX_COLS]])
                sheets.append({"name": sheet.title, "rows": rows, "truncated": truncated})
            truncated_sheets = len(workbook.worksheets) > PREVIEW_MAX_SHEETS
            workbook.close()
        except HttpError:
            raise
        except Exception as exc:
            raise HttpError(422, "UNREADABLE_SPREADSHEET", "The spreadsheet could not be read.") from exc
        return {"fileName": file_name, "sheets": sheets, "moreSheets": truncated_sheets}

    # ------------------------------------------------------------------ evidence
    def get_approval_evidence(self, approval_id: str, ctx: RequestContext) -> Dict[str, Any]:
        approval = self._find("approval_requests", "approval_id", approval_id, ctx)
        if not approval:
            raise HttpError(404, "APPROVAL_NOT_FOUND", f"Approval {approval_id} not found.")
        assert_entity_scope(ctx, approval, f"Approval {approval_id}")
        result: Dict[str, Any] = {"approval": self._approval_summary(approval_id, ctx), "recommendation": None}

        subject_type = approval.get("subject_type")
        subject_id = approval.get("subject_id", "")
        award: Optional[Row] = None
        if subject_type == "award_decision":
            award = self._find("award_decisions", "award_id", subject_id, ctx)
        elif subject_type == "purchase_order":
            po = self._find("purchase_orders", "po_id", subject_id, ctx)
            if po:
                award = self._award_for(po.get("rfq_id", ""), ctx)
        if not award:
            return result
        if "system.all" not in ctx.permissions and not (
            {"rfq.view", "purchase_order.draft.view"} & set(ctx.permissions)
        ):
            return {**result, "restricted": True}

        rfq = self._scoped_rfq(award.get("rfq_id", ""), ctx)
        _, (rfq_dto,) = self._rfq_dtos([rfq], ctx)
        requirement = self.requirement_for(rfq, ctx)
        quotes = rfq_dto["quotes"]
        landed = [q["landedCostInr"] for q in quotes if q["landedCostInr"] is not None]
        leads = [q["leadTimeDays"] for q in quotes if q["leadTimeDays"] is not None]
        lowest = min(landed) if landed else None
        fastest = min(leads) if leads else None

        for quote in quotes:
            cost = quote["landedCostInr"]
            quote["aboveLowestPct"] = (
                round((cost - lowest) / lowest * 100, 1) if cost is not None and lowest else None
            )
            quote["isLowestCost"] = cost is not None and cost == lowest
            quote["isFastest"] = quote["leadTimeDays"] is not None and quote["leadTimeDays"] == fastest
            scorecard = self._latest("supplier_scorecards", quote["supplierId"], "period", ctx)
            quote["scorecard"] = (
                {
                    "period": scorecard.get("period"),
                    "onTimePct": _out(scorecard.get("on_time_pct")),
                    "fillRate": _out(scorecard.get("fill_rate")),
                    "rejectRate": _out(scorecard.get("reject_rate")),
                }
                if scorecard
                else None
            )
            risk = self._latest("supplier_risk_assessments", quote["supplierId"], "created_at", ctx)
            quote["riskAssessment"] = (
                {"level": risk.get("risk_level"), "reason": risk.get("reason"), "assessedAt": risk.get("created_at")}
                if risk
                else None
            )

        task_id = award.get("run_id", "")
        task = self._find("workflow_tasks", "task_id", task_id, ctx)
        grounding = self._find("grounding_checks", "task_id", task_id, ctx)
        agent = self._find("agents", "agent_id", award.get("recommended_by", ""), ctx)
        recommended = next((q for q in quotes if q["quoteId"] == award.get("quote_id")), None)

        result["recommendation"] = {
            "awardId": award["award_id"],
            "rfqId": rfq["rfq_id"],
            "recommendedQuoteId": award.get("quote_id", ""),
            "recommendedSupplierName": recommended["supplierName"] if recommended else None,
            "reason": award.get("reason") or None,
            "recommendedBy": (agent or {}).get("name") or award.get("recommended_by") or None,
            "recommendedAt": award.get("recommended_at") or None,
            "decidedBy": self._user_label(award.get("decided_by", "")),
            "decidedAt": award.get("decided_at") or None,
            "requirement": (
                {
                    "materialId": rfq_dto["materialId"],
                    "materialName": rfq_dto["materialName"],
                    "quantity": rfq_dto["targetQuantity"],
                    "unitOfMeasure": rfq_dto["unitOfMeasure"],
                    "rationale": requirement.get("rationale") or None,
                    "deadline": rfq.get("deadline") or None,
                }
                if requirement
                else None
            ),
            "agentRun": (
                {
                    "taskId": task_id,
                    "status": task.get("status"),
                    "summary": task.get("llm_reasoning_summary") or None,
                    "confidence": _out(task.get("confidence")),
                    "numbersChecked": _out(grounding.get("numbers_checked")) if grounding else None,
                    "ungroundedCount": _out(grounding.get("ungrounded_count")) if grounding else None,
                }
                if task
                else None
            ),
            "quotes": quotes,
            "invitedSuppliers": rfq_dto["invitedSuppliers"],
        }
        return result
