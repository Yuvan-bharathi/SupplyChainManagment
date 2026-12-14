"""Pydantic schemas for the RFQ / Supplier Selection Agent."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class ShortfallInput(BaseModel):
    material_id: str
    short_qty: float = Field(..., gt=0)
    uom: str = Field(default="PC")
    need_by_date: str

    @model_validator(mode="before")
    @classmethod
    def _accept_qty_alias(cls, data: Any) -> Any:
        if isinstance(data, dict) and "short_qty" not in data and "qty" in data:
            copied = dict(data)
            copied["short_qty"] = copied["qty"]
            return copied
        return data


class RFQRequest(BaseModel):
    request_id: str
    order_id: str
    lot_id: str
    plant_id: str
    shortfalls: list[ShortfallInput] = Field(default_factory=list)
    as_of: str | None = None
    mode: Literal["agentic", "deterministic"] | None = None


class SupplierCandidate(BaseModel):
    supplier_id: str
    supplier_name: str
    material_id: str
    approved: bool
    risk_level: str
    unit_price_inr: float
    currency_code: str
    raw_unit_price: float
    moq: int
    order_multiple: int
    reject_rate: float
    adjusted_raw_qty: int
    order_qty: int
    moq_applied: bool
    excess_qty: float
    est_freight_inr: float
    est_duty_inr: float
    est_landed_cost_inr: float
    procurement_cycle_days: int
    lead_time_days_p50: float
    lead_time_days_p80: float
    expected_arrival_p50: str
    expected_arrival_p80: str
    confidence: Literal["high", "medium", "low"]
    basis: dict[str, Any]
    on_time_rate: float
    fill_rate: float
    meets_need_by: bool
    days_late_vs_need_by: int
    baseline_score: float
    baseline_rank: int
    flags: list[str] = Field(default_factory=list)
    open_po_signals: list[dict[str, Any]] = Field(default_factory=list)


class RFQAlternative(BaseModel):
    supplier_id: str
    supplier_name: str
    moq: int = 1
    order_qty: int
    est_landed_cost_inr: float
    expected_arrival_p80: str
    meets_need_by: bool
    baseline_rank: int


class RFQMaterialRecommendation(BaseModel):
    material_id: str
    supplier_id: str | None = None
    supplier_name: str | None = None
    is_split: bool = False
    split_allocations: list[dict[str, Any]] = Field(default_factory=list)
    order_qty: int = 0
    moq_applied: bool = False
    excess_qty: float = 0.0
    unit_price: float = 0.0
    est_landed_cost: float = 0.0
    expected_arrival_p50: str | None = None
    expected_arrival_p80: str | None = None
    procurement_cycle_days: int = 0
    lead_time_days_p80: float = 0.0
    confidence: Literal["high", "medium", "low"] = "low"
    basis: dict[str, Any] = Field(default_factory=dict)
    meets_need_by: bool = False
    days_late_vs_need_by: int = 0
    baseline_rank: int = 0
    reason_code: str | None = None
    alternatives: list[RFQAlternative] = Field(default_factory=list)
    overbuy_details: dict[str, Any] | None = None
    assumptions: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)


class RFQResponse(BaseModel):
    recommendation_id: str
    request_id: str
    order_id: str
    lot_id: str
    plant_id: str
    status: Literal["proposed", "needs_information", "no_supplier", "failed"]
    critical_material_id: str | None = None
    latest_arrival_date: str | None = None
    material_ready_date: str | None = None
    materials: list[RFQMaterialRecommendation] = Field(default_factory=list)
    rationale: str = ""
    mode: Literal["agentic", "deterministic"] = "deterministic"
    verifier_report: dict[str, Any] | None = None
    llm_calls: int = 0
    repair_count: int = 0
    flags: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
