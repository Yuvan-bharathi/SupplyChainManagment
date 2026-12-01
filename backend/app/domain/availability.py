from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class InventoryBucketsInput:
    """Physical and committed stock buckets for Decision 11 availability calculation."""

    gross_physical_on_hand: float
    allocated: float
    reserved: float
    overlapping_alloc_reserved: float
    blocked: float
    quality_held: float
    damaged_or_rejected: float
    safety_stock: float


@dataclass(frozen=True)
class AvailabilityPolicyOptions:
    """Policy toggles controlling net available stock calculation."""

    deduct_safety_stock: bool = True
    is_pre_cleaned_source: bool = False


def calculate_current_net_available(
    buckets: InventoryBucketsInput,
    options: AvailabilityPolicyOptions | None = None,
) -> float:
    """
    Decision 11 Canonical Physical Availability Formula:
    Net = GrossPhysical - (Allocated + Reserved - Overlap) - Blocked - QualityHeld - DamagedOrRejected - SafetyStock
    """
    opts = options or AvailabilityPolicyOptions()
    effective_committed = (
        buckets.allocated + buckets.reserved - buckets.overlapping_alloc_reserved
    )
    quality_exclusions = (
        0.0
        if opts.is_pre_cleaned_source
        else buckets.blocked + buckets.quality_held + buckets.damaged_or_rejected
    )
    policy_safety_stock = buckets.safety_stock if opts.deduct_safety_stock else 0.0
    return (
        buckets.gross_physical_on_hand
        - effective_committed
        - quality_exclusions
        - policy_safety_stock
    )
