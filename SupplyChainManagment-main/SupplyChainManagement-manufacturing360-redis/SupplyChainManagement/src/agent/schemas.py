"""Pydantic v2 data models for Order Intake Agent."""

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

ALLOWED_CURRENCIES = {"INR", "USD", "EUR", "GBP", "JPY", "CAD", "AUD", "SGD", "AED"}


class OrderItemPayload(BaseModel):
    """Line item within a purchase order."""
    sku: str | None = Field(default=None, description="Product SKU code if mentioned")
    product: str = Field(..., min_length=1, description="Product description or name")
    quantity: int = Field(..., gt=0, description="Positive integer quantity ordered")
    unit_price: float | None = Field(default=None, ge=0.0, description="Unit price")
    line_total: float | None = Field(default=None, ge=0.0, description="Line total amount")
    expected_delivery_date: str | None = Field(
        default=None,
        description="ISO 8601 format delivery date (YYYY-MM-DD)"
    )

    @field_validator("expected_delivery_date")
    @classmethod
    def validate_delivery_date_format(cls, v: str | None) -> str | None:
        if v is None or v.strip() == "":
            return None
        # Must be valid ISO YYYY-MM-DD
        try:
            date.fromisoformat(v.strip())
            return v.strip()
        except ValueError:
            raise ValueError(f"expected_delivery_date must be YYYY-MM-DD, got '{v}'")


class OrderPayload(BaseModel):
    """Complete order structure including header and line items."""
    email_message_id: str = Field(..., description="RFC 5322 Message-ID")
    sender: str = Field(..., min_length=1, description="Sender email address")
    subject: str | None = Field(default=None, description="Email subject")
    received_at: str | None = Field(default=None, description="Email received timestamp in ISO format")
    client_name: str = Field(..., min_length=1, description="Customer or company placing the order")
    po_number: str | None = Field(default=None, description="Customer PO number")
    customer_tax_id: str | None = Field(default=None, description="GST / VAT / Tax ID")
    currency: str = Field(default="INR", description="ISO 4217 3-letter currency code")
    total_amount: float | None = Field(default=None, ge=0.0, description="Total order amount")
    payment_terms: str | None = Field(default=None, description="Agreed payment terms e.g. Net 30")
    ship_to_address: str | None = Field(default=None, description="Delivery shipping address")
    status: Literal["extracted", "needs_review", "approved", "rejected"] = Field(
        default="extracted",
        description="Workflow state"
    )
    confidence: float = Field(..., ge=0.0, le=1.0, description="Confidence score 0.0 - 1.0")
    raw_extraction: dict[str, Any] = Field(
        default_factory=dict,
        description="Full extraction details, notes, and audit trace"
    )
    items: list[OrderItemPayload] = Field(
        default_factory=list,
        description="List of order line items"
    )

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, v: str) -> str:
        code = v.strip().upper()
        if code not in ALLOWED_CURRENCIES:
            raise ValueError(f"Currency '{v}' is not in allowed currencies: {ALLOWED_CURRENCIES}")
        return code

    @field_validator("received_at")
    @classmethod
    def validate_received_at(cls, v: str | None) -> str | None:
        if v is None or v.strip() == "":
            return None
        v_clean = v.strip()
        # Check standard ISO format
        try:
            dt = datetime.fromisoformat(v_clean.replace("Z", "+00:00"))
            return dt.isoformat()
        except ValueError:
            pass
        # Check RFC 2822 email date format (e.g. "Wed, 26 Nov 2026 10:15:00 +0530")
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(v_clean)
            return dt.isoformat()
        except Exception:
            pass
        return v_clean

    @model_validator(mode="after")
    def validate_totals_and_items(self) -> "OrderPayload":
        # Calculate or check total amount if items exist
        if self.items:
            computed_sum = 0.0
            has_line_totals = True
            for item in self.items:
                if item.line_total is not None:
                    computed_sum += item.line_total
                elif item.unit_price is not None:
                    computed_sum += item.unit_price * item.quantity
                else:
                    has_line_totals = False

            if self.total_amount is None and has_line_totals:
                self.total_amount = round(computed_sum, 2)
        return self


class NonOrderRecordPayload(BaseModel):
    """Payload to record non-order or skipped emails."""
    message_id: str
    sender: str
    subject: str | None = None
    received_at: str | None = None
    classification: Literal["not_order", "needs_review", "error"]
    reason: str | None = None


class ExistingOrderResult(BaseModel):
    """Result returned when checking for existing duplicate orders."""
    order_id: int
    client_name: str
    po_number: str | None
    status: str
    created_at: str


class EnquiryPayload(BaseModel):
    """Customer enquiry regarding price, availability, lead time, or intent to buy without a formal PO."""
    client_name: str | None = Field(default=None, description="Customer or company name if mentioned")
    contact_email: str = Field(..., min_length=3, description="Customer contact email address")
    contact_phone: str | None = Field(default=None, description="Contact phone number if mentioned")
    enquiry_type: Literal["price_quote", "availability", "lead_time", "bulk_purchase", "general"] = Field(
        default="general",
        description="Type of commercial enquiry"
    )
    product: str | None = Field(default=None, description="Product description or requested item")
    quantity: int | None = Field(default=None, gt=0, description="Requested quantity if stated (must be > 0)")
    target_price: float | None = Field(default=None, ge=0.0, description="Target price or budget if mentioned")
    currency: str = Field(default="INR", description="ISO 4217 3-letter currency code")
    expected_delivery_date: str | None = Field(
        default=None,
        description="Desired delivery date in ISO 8601 format (YYYY-MM-DD)"
    )
    message_summary: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="1-3 sentence neutral summary of the enquiry written by the agent"
    )
    missing_information: list[str] = Field(
        default_factory=list,
        description="List of fields needed to turn this into a formal order, e.g. ['po_number', 'delivery_date']"
    )
    status: Literal["new", "quoted", "converted_to_order", "closed"] = Field(
        default="new",
        description="Enquiry status"
    )
    converted_order_id: int | None = Field(default=None, description="Linked order ID if converted to a PO")
    confidence: float = Field(default=0.90, ge=0.0, le=1.0, description="Confidence score 0.0 - 1.0")
    raw_extraction: dict[str, Any] = Field(
        default_factory=dict,
        description="Full extraction details, notes, and audit trace"
    )

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, v: str) -> str:
        code = v.strip().upper()
        if code not in ALLOWED_CURRENCIES:
            raise ValueError(f"Currency '{v}' is not in allowed currencies: {ALLOWED_CURRENCIES}")
        return code

    @field_validator("expected_delivery_date")
    @classmethod
    def validate_delivery_date_format(cls, v: str | None) -> str | None:
        if v is None or v.strip() == "":
            return None
        try:
            date.fromisoformat(v.strip())
            return v.strip()
        except ValueError:
            raise ValueError(f"expected_delivery_date must be YYYY-MM-DD, got '{v}'")

    @field_validator("message_summary")
    @classmethod
    def validate_message_summary(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("message_summary cannot be empty")
        if len(s) > 500:
            raise ValueError(f"message_summary must be at most 500 characters, got {len(s)}")
        return s


# ============================================================================
# Inventory Agent Contract Schemas (Section 5)
# ============================================================================

class InventoryCheckRequest(BaseModel):
    """Request payload sent by the Order Orchestrator to the Inventory Agent."""
    request_id: str = Field(..., description="Unique UUID idempotency key")
    order_id: str = Field(..., description="Customer Order ID (e.g. SO-000883 or PO number)")
    source: Literal["intake", "dataset"] = Field(
        default="dataset",
        description="Source of the order: intake (email orders) or dataset (customer_orders)"
    )
    plant_id: str | None = Field(
        default=None,
        description="Plant ID (e.g. a manufacturing360 plant id, or legacy P01/P02). If omitted, uses the default plant."
    )
    trigger: Literal["new_order", "order_amended", "supplier_date_moved", "rerun"] = Field(
        default="new_order",
        description="Trigger causing the inventory evaluation"
    )
    as_of: str | None = Field(
        default=None,
        description="Evaluation timestamp snapshot in ISO format (YYYY-MM-DDTHH:MM:SSZ)"
    )
    dry_run: bool = Field(
        default=False,
        description="If True, computes availability without committing DB reservations"
    )
    no_llm: bool = Field(
        default=False,
        description="If True, bypasses LLM and runs deterministic tools"
    )
    skip_ladder_steps: list[str] = Field(
        default_factory=list,
        description="Allocation ladder steps/proposals to skip on resume after planner rejection"
    )


class FGReservationInfo(BaseModel):
    available_qty: float = Field(default=0.0)
    reserved_qty: float = Field(default=0.0)
    origin_warehouse_id: str = Field(default="W02")
    reservation_ids: list[str] = Field(default_factory=list)


class MaterialReservation(BaseModel):
    material_id: str
    qty: float
    reservation_ids: list[str] = Field(default_factory=list)


class LotAInfo(BaseModel):
    qty: float = Field(default=0.0)
    reserved: list[MaterialReservation] = Field(default_factory=list)


class ShortfallDetail(BaseModel):
    material_id: str
    name: str
    uom: str
    required_qty: float
    available_qty: float
    short_qty: float
    need_by_date: str
    inbound_in_transit_qty: float = Field(default=0.0)
    other_plant_available_qty: float = Field(default=0.0)


class LotBInfo(BaseModel):
    qty: float = Field(default=0.0)
    shortfalls: list[ShortfallDetail] = Field(default_factory=list)


class InventoryItemResult(BaseModel):
    order_item_id: str
    product_id: str
    sku: str
    ordered_qty: float
    requested_date: str
    fg: FGReservationInfo
    build_qty: float
    route: Literal["stock_available", "full_material", "partial_material", "no_material", "exception"]
    bom_id: str | None = None
    bom_version: str | None = None
    lot_a: LotAInfo
    lot_b: LotBInfo
    limiting_materials: list[str] = Field(default_factory=list)
    exceptions: list[str] = Field(default_factory=list)


class HandoffsInfo(BaseModel):
    logistics: list[str] = Field(default_factory=list, description="Item IDs with FG reserved + origin warehouse")
    production_planning: list[str] = Field(default_factory=list, description="Item IDs with Lot A or full production")
    rfq: list[str] = Field(default_factory=list, description="Item IDs with Lot B shortfalls")


LotSource = Literal[
    "S1_free_fg",
    "S2_fg_reallocation",
    "S3_free_rm",
    "S4_rm_reallocation",
    "S5_purchase",
]
LotStatus = Literal["allocated", "pending_planner_approval", "shortfall"]
DownstreamAgentName = Literal["rfq", "production_planning", "transport"]


class InventoryLotShortfall(BaseModel):
    material_id: str
    qty: float
    uom: str
    need_by_date: str


class InventoryLot(BaseModel):
    lot_id: str
    order_item_id: str
    product_id: str
    qty: float
    source: LotSource
    status: LotStatus
    fg_origin_warehouse_id: str | None = None
    bom_id: str | None = None
    reserved_refs: list[str] = Field(default_factory=list)
    donor_orders: list[str] = Field(default_factory=list)
    proposal_id: str | None = None
    shortfalls: list[InventoryLotShortfall] = Field(default_factory=list)
    next_agents: list[DownstreamAgentName] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)


class InventoryResult(BaseModel):
    """Complete structured response contract for the Order Orchestrator."""
    schema_version: str = Field(default="2.0", description="InventoryResult contract version")
    request_id: str
    order_id: str
    plant_id: str
    plant_source: Literal["order", "request", "rule", "product", "default"] | None = None
    as_of: str
    overall_route: Literal[
        "stock_available",
        "full_material",
        "partial_material",
        "no_material",
        "mixed",
        "allocated_pending_approval",
        "exception",
    ]
    items: list[InventoryItemResult]
    lots: list[InventoryLot] = Field(default_factory=list)
    handoffs: HandoffsInfo
    warnings: list[str] = Field(default_factory=list)
    explanation: str = Field(
        default="",
        description="At most 3 plain sentences explaining the outcome, with zero invented numbers"
    )
    mode: Literal["agent", "deterministic"] = Field(default="deterministic")
    plan_id: str
    ladder_steps: list[dict[str, Any]] = Field(default_factory=list)
    pending_reallocations: list[dict[str, Any]] = Field(default_factory=list)
    urgency: dict[str, Any] | None = Field(default=None)
    slack_days: int | None = Field(default=None)



