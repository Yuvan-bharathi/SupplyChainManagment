from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from fastapi import Request

from app.data.data_store import RelationalDataStore


@dataclass(frozen=True)
class VerifiedIdentity:
    """Provider-neutral verified authentication claims supplied by a verifier."""

    user_id: str
    role: Optional[str] = None
    tenant_ids: Optional[List[str]] = None
    email: Optional[str] = None
    auth_kind: str = "browser_session"
    issuer: Optional[str] = None
    subject: Optional[str] = None
    service_permissions: Optional[Tuple[str, ...]] = None
    service_plants: Optional[Tuple[str, ...]] = None


IdentityVerifier = Callable[[Request], Optional[VerifiedIdentity]]


@dataclass
class RequestContext:
    tenant_id: str
    allowed_tenants: List[str]
    plant_id: Optional[str]
    user_id: str
    role: str
    permissions: List[str]
    allowed_plants: List[str]
    auth_kind: str = "dev"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tenantId": self.tenant_id,
            "allowedTenants": self.allowed_tenants,
            "plantId": self.plant_id,
            "userId": self.user_id,
            "role": self.role,
            "permissions": self.permissions,
            "allowedPlants": self.allowed_plants,
        }


class HttpError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


ROLE_PERMISSION_MAP: Dict[str, List[str]] = {
    "Platform Administrator": [
        "system.all",
        "platform.dashboard.view",
        "platform.settings.manage",
        "tenant.view",
        "tenant.configure",
        "user.view",
        "user.invite",
        "role.view",
        "role.assign",
        "policy.view",
        "policy.manage",
        "order.view",
        "inventory.view",
        "rfq.view",
        "approval.assigned.view",
        "approval.department.view",
        "approval.decide",
        "grn.view",
        "grn.record",
        "shipment.view",
        "audit.view",
        "agent_run.view",
    ],
    "Supply Chain Manager": [
        "platform.dashboard.view",
        "order.view",
        "order.validate",
        "inventory.view",
        "inventory.ledger.view",
        "inventory.batch.view",
        "inventory.cycle_count.view",
        "inventory.forecast.view",
        "inventory.transfer.propose",
        "rfq.view",
        "quotation.compare",
        "quotation.submit",
        "supplier.view",
        "supplier.performance.view",
        "production_plan.view",
        "production_readiness.view",
        "shipment.view",
        "asn.view",
        "grn.view",
        "approval.assigned.view",
        "approval.department.view",
        "approval.decide",
        "exception.view",
        "exception.resolve",
        "analytics.view",
        "quality_handoff.request",
        "rma.view",
        "rma.create",
        "rma.authorize",
        "rma.receive",
        "rma.disposition",
        "rma.dispatch",
        "debit_note.view",
        "debit_note.create",
        "debit_note.submit",
        "debit_note.handoff",
    ],
    "Order Manager": [
        "platform.dashboard.view",
        "order.view",
        "order.create",
        "order.update_draft",
        "order.validate",
        "order.fulfilment.propose",
        "order.fulfilment.acceptance.record",
        "inventory.view",
        "exception.view",
        "rma.view",
        "rma.create",
        "rma.authorize",
    ],
    "Order Commitment Approver": [
        "platform.dashboard.view",
        "order.view",
        "order.commitment.approve",
        "approval.assigned.view",
        "approval.decide",
    ],
    "Inventory Manager": [
        "platform.dashboard.view",
        "inventory.view",
        "inventory.ledger.view",
        "inventory.batch.view",
        "inventory.cycle_count.view",
        "inventory.cycle_count.request",
        "inventory.forecast.view",
        "inventory.transfer.propose",
        "inventory.transfer.approve",
        "inventory.transfer.execution.request",
        "order.view",
        "asn.view",
        "grn.view",
        "production_readiness.view",
        "rma.view",
        "rma.receive",
        "rma.disposition",
        "rma.dispatch",
    ],
    "Warehouse / Receiving User": [
        "platform.dashboard.view",
        "asn.view",
        "grn.view",
        "grn.record",
        "receipt.discrepancy.record",
        "quality_inspection.handoff.request",
        "inventory.view",
        "inventory.ledger.view",
        "inventory.cycle_count.view",
        "inventory.cycle_count.request",
        "inventory.transfer.execution.request",
        "rma.view",
        "rma.create",
        "rma.receive",
        "rma.dispatch",
    ],
    "Buyer / Procurement User": [
        "platform.dashboard.view",
        "rfq.view",
        "rfq.create",
        "rfq.issue.request",
        "quotation.compare",
        "quotation.submit",
        "supplier.award.recommend",
        "supplier.award.approve",
        "purchase_order.draft.view",
        "purchase_order.draft.approve",
        "purchase_order.send_to_erp",
        "supplier.view",
        "supplier.performance.view",
        "approval.assigned.view",
        "approval.decide",
        "inventory.view",
        "rma.view",
        "rma.create",
        "rma.dispatch",
        "debit_note.view",
        "debit_note.create",
        "debit_note.submit",
    ],
    "Logistics Manager": [
        "platform.dashboard.view",
        "shipment.view",
        "shipment.create.request",
        "shipment.track",
        "pod.review",
        "order.view",
        "rma.view",
    ],
    "Logistics Lead": [
        "platform.dashboard.view",
        "shipment.view",
        "shipment.booking.approve",
        "approval.assigned.view",
        "approval.decide",
    ],
    "Quality User": [
        "platform.dashboard.view",
        "quality_status.view",
        "quality_handoff.request",
        "grn.view",
        "inventory.batch.view",
        "approval.assigned.view",
        "rma.view",
        "rma.receive",
        "rma.disposition",
    ],
    "Finance Approver / User": [
        "platform.dashboard.view",
        "finance_gate.view",
        "finance_action.request",
        "purchase_order.draft.view",
        "purchase_order.draft.approve",
        "approval.assigned.view",
        "approval.decide",
        "pod.review",
        "rma.view",
        "debit_note.view",
        "debit_note.submit",
        "debit_note.handoff",
    ],
    "Level Approver (DoA)": [
        "platform.dashboard.view",
        "approval.assigned.view",
        "approval.department.view",
        "approval.decide",
        "approval.delegate",
        "supplier.award.approve",
    ],
    "Auditor": [
        "platform.dashboard.view",
        "audit.view",
        "audit.export",
        "order.view",
        "inventory.view",
        "inventory.ledger.view",
        "inventory.batch.view",
        "inventory.cycle_count.view",
        "inventory.forecast.view",
        "rfq.view",
        "shipment.view",
        "pod.review",
        "asn.view",
        "grn.view",
        "analytics.view",
        "agent_run.view",
        "rma.view",
        "debit_note.view",
    ],
    "Platform Support / Operations": [
        "platform.dashboard.view",
        "agent_run.view",
        "agent_task.view",
        "agent.retry.technical",
        "integration.view",
        "integration.manage",
        "exception.view",
        "exception.resolve",
        "order.view",
    ],
}

STORED_ROLE_MAP: Dict[str, str] = {
    "plant_head": "Supply Chain Manager",
    "procurement_manager": "Buyer / Procurement User",
    "finance_controller": "Finance Approver / User",
    "sales_manager": "Order Commitment Approver",
    "planner": "Inventory Manager",
    "logistics_coordinator": "Logistics Manager",
    "quality_engineer": "Quality User",
    "order_desk_executive": "Order Manager",
    "buyer": "Buyer / Procurement User",
    "logistics_lead": "Logistics Lead",
    "platform_admin": "Platform Administrator",
    "auditor": "Auditor",
    "support": "Platform Support / Operations",
}

DEV_PERSONA_CONFIG: Dict[str, Dict[str, List[str]]] = {
    "USR-01": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-02": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-03": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-04": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-05": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-06": {"allowed_tenants": ["T001"], "allowed_plants": ["P01"]},
    "USR-07": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-08": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-09": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-10": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-11": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-12": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-13": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-14": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-15": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-16": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
    "USR-PROD-ACTIVE": {"allowed_tenants": ["T001"], "allowed_plants": ["P01", "P02"]},
}


def _resolve_user_allowed_tenants(
    user_id: str,
    store: RelationalDataStore,
    is_prod: bool,
) -> tuple[List[str], Optional[Dict[str, List[str]]]]:
    user_row = store.users_by_id.get(user_id)
    if user_row and str(user_row.get("is_active") or "true").lower() == "false":
        raise HttpError(403, "USER_INACTIVE", f'User "{user_id}" is inactive.')

    explicit_tenants: List[str] = []
    if user_row and user_row.get("tenant_id"):
        explicit_tenants.append(user_row["tenant_id"])

    for grant in store.get_table("user_plants"):
        if grant.get("user_id") == user_id and grant.get("tenant_id"):
            tid = grant["tenant_id"]
            if tid not in explicit_tenants:
                explicit_tenants.append(tid)

    if explicit_tenants:
        return explicit_tenants, None

    if not is_prod and user_id in DEV_PERSONA_CONFIG:
        dev_cfg = DEV_PERSONA_CONFIG[user_id]
        return list(dev_cfg["allowed_tenants"]), dev_cfg

    raise HttpError(
        403,
        "USER_TENANT_FORBIDDEN",
        f'Access denied: user "{user_id}" is unknown or has no tenant membership.',
    )


def resolve_request_context(
    request: Request,
    store: RelationalDataStore,
    identity_verifier: Optional[IdentityVerifier] = None,
) -> RequestContext:
    is_prod = (
        os.environ.get("NODE_ENV") == "production"
        or os.environ.get("APP_ENV") == "production"
        or os.environ.get("SCM_ENV") == "production"
    )
    headers = request.headers

    if is_prod:
        # Never trust X-Dev-User-Id / X-Dev-Role in production; require verified identity claims.
        verifier = identity_verifier or getattr(request.app.state, "identity_verifier", None)
        verified = verifier(request) if verifier is not None else None
        if verified is None or not (verified.user_id or "").strip():
            raise HttpError(
                401,
                "UNAUTHENTICATED",
                "Authentication is required in production.",
            )
        user_id = verified.user_id.strip()
        auth_kind = verified.auth_kind or "browser_session"
        verified_tenants = set(verified.tenant_ids) if verified.tenant_ids is not None else None

        if auth_kind == "service_jwt":
            allowed_tenants = list(verified.tenant_ids or [])
            requested_tenant = (headers.get("x-tenant-id") or "").strip()
            tenant_id = requested_tenant or (allowed_tenants[0] if allowed_tenants else "")
            active_known_tenants = {
                t["tenant_id"]
                for t in store.get_table("tenants")
                if str(t.get("status") or "active").lower() == "active" and t.get("tenant_id")
            }
            if (
                not tenant_id
                or tenant_id not in allowed_tenants
                or (active_known_tenants and tenant_id not in active_known_tenants)
            ):
                raise HttpError(
                    403,
                    "TENANT_SCOPE_FORBIDDEN",
                    f'Service {user_id} is not authorized for tenant "{tenant_id or "UNASSIGNED"}".',
                )
            store.ensure_tenant_tables_loaded(tenant_id, ["tenants"])
            active_after_load = {
                t["tenant_id"]
                for t in store.get_table("tenants")
                if str(t.get("status") or "active").lower() == "active" and t.get("tenant_id")
            }
            if active_after_load and tenant_id not in active_after_load:
                raise HttpError(
                    403,
                    "TENANT_SCOPE_FORBIDDEN",
                    f'Service {user_id} is not authorized for tenant "{tenant_id or "UNASSIGNED"}".',
                )
            forbidden_svc = {"approval.decide", "approval.delegate", "system.all"}
            permissions = [p for p in (verified.service_permissions or ()) if p not in forbidden_svc]
            allowed_plants = list(verified.service_plants or ())
            raw_plant = headers.get("x-plant-id")
            raw_plant = raw_plant.strip() if raw_plant is not None and raw_plant.strip() else None
            if raw_plant and raw_plant != "ALL" and raw_plant not in allowed_plants:
                raise HttpError(
                    403,
                    "PLANT_SCOPE_FORBIDDEN",
                    f"Service {user_id} does not have access to plant {raw_plant}",
                )
            return RequestContext(
                tenant_id=tenant_id,
                allowed_tenants=allowed_tenants,
                plant_id=None if raw_plant == "ALL" else raw_plant,
                user_id=user_id,
                role="Service Worker",
                permissions=permissions,
                allowed_plants=allowed_plants,
                auth_kind="service_jwt",
            )

        store.ensure_user_scope_loaded(user_id)
        stored_user = store.users_by_id.get(user_id)
        if not stored_user:
            raise HttpError(
                403,
                "USER_NOT_PROVISIONED",
                f'User "{user_id}" is not provisioned in users_and_roles.',
            )
        stored_role = str(stored_user.get("role") or "").strip()
        mapped_stored_role = STORED_ROLE_MAP.get(stored_role, stored_role) if stored_role else ""
        if not mapped_stored_role or mapped_stored_role not in ROLE_PERMISSION_MAP:
            raise HttpError(
                403,
                "USER_ROLE_UNASSIGNED",
                f'User "{user_id}" has no valid platform role assignment.',
            )
        # Authoritative internal role only; external verified.role claims are never trusted.
        role = mapped_stored_role
    else:
        dev_role = headers.get("x-dev-role")
        dev_user = headers.get("x-dev-user-id")
        if not dev_role and not dev_user:
            verifier = identity_verifier or getattr(request.app.state, "identity_verifier", None)
            verified = verifier(request) if verifier is not None else None
            if verified is not None and (verified.user_id or "").strip():
                user_id = verified.user_id.strip()
                auth_kind = verified.auth_kind or "browser_session"
                verified_tenants = set(verified.tenant_ids) if verified.tenant_ids is not None else None
                store.ensure_user_scope_loaded(user_id)
                stored_user = store.users_by_id.get(user_id)
                if not stored_user:
                    raise HttpError(
                        403,
                        "USER_NOT_PROVISIONED",
                        f'User "{user_id}" is not provisioned in users_and_roles.',
                    )
                stored_role = str(stored_user.get("role") or "").strip()
                mapped_stored_role = STORED_ROLE_MAP.get(stored_role, stored_role) if stored_role else ""
                if not mapped_stored_role or mapped_stored_role not in ROLE_PERMISSION_MAP:
                    raise HttpError(
                        403,
                        "USER_ROLE_UNASSIGNED",
                        f'User "{user_id}" has no valid platform role assignment.',
                    )
                role = mapped_stored_role
            else:
                role = "Supply Chain Manager"
                user_id = "USR-005"
                auth_kind = "dev"
                verified_tenants = None
        else:
            role = dev_role or "Supply Chain Manager"
            user_id = dev_user or "USR-005"
            auth_kind = "dev"
            verified_tenants = None
        store.ensure_user_scope_loaded(user_id)

    allowed_tenants, dev_fallback = _resolve_user_allowed_tenants(user_id, store, is_prod)
    if verified_tenants is not None:
        allowed_tenants = [t for t in allowed_tenants if t in verified_tenants]

    requested_tenant = (headers.get("x-tenant-id") or "").strip()
    tenant_id = requested_tenant or (allowed_tenants[0] if allowed_tenants else "")

    active_known_tenants = {
        t["tenant_id"]
        for t in store.get_table("tenants")
        if str(t.get("status") or "active").lower() == "active" and t.get("tenant_id")
    }
    if (
        not tenant_id
        or tenant_id not in allowed_tenants
        or (active_known_tenants and tenant_id not in active_known_tenants)
    ):
        raise HttpError(
            403,
            "TENANT_SCOPE_FORBIDDEN",
            f'User {user_id} is not authorized for tenant "{tenant_id or "UNASSIGNED"}".',
        )

    permissions = ROLE_PERMISSION_MAP.get(
        role, ["platform.dashboard.view", "order.view", "inventory.view"]
    )

    tenant_plant_grants = store.get_user_plants(user_id, tenant_id)
    if tenant_plant_grants:
        allowed_plants = list(tenant_plant_grants)
    elif dev_fallback and tenant_id in dev_fallback["allowed_tenants"]:
        allowed_plants = list(dev_fallback["allowed_plants"])
    elif "system.all" in permissions:
        store.ensure_tenant_tables_loaded(tenant_id, ["plants"])
        allowed_plants = [
            p["plant_id"]
            for p in store.get_table("plants")
            if p.get("tenant_id") == tenant_id and p.get("plant_id")
        ]
    else:
        allowed_plants = []

    raw_plant = headers.get("x-plant-id")
    raw_plant = raw_plant.strip() if raw_plant is not None and raw_plant.strip() else None
    if (
        raw_plant
        and raw_plant != "ALL"
        and raw_plant not in allowed_plants
        and "system.all" not in permissions
    ):
        raise HttpError(
            403,
            "PLANT_SCOPE_FORBIDDEN",
            f"User {user_id} does not have access to plant {raw_plant}",
        )

    return RequestContext(
        tenant_id=tenant_id,
        allowed_tenants=allowed_tenants,
        plant_id=None if raw_plant == "ALL" else raw_plant,
        user_id=user_id,
        role=role,
        permissions=permissions,
        allowed_plants=allowed_plants,
        auth_kind=auth_kind,
    )


def assert_permission(ctx: RequestContext, permission: str) -> None:
    if "system.all" in ctx.permissions:
        return
    if permission not in ctx.permissions:
        raise HttpError(
            403,
            "PERMISSION_DENIED",
            f'Role "{ctx.role}" lacks required permission "{permission}".',
        )


def resolve_query_plant_scope(ctx: RequestContext, requested_plant: Optional[str]) -> Optional[str]:
    is_super_user = "system.all" in ctx.permissions
    if requested_plant and requested_plant.strip() != "":
        target = requested_plant.strip()
        if target == "ALL":
            if not is_super_user and len(ctx.allowed_plants) < 2:
                raise HttpError(
                    403,
                    "PLANT_SCOPE_FORBIDDEN",
                    f"User {ctx.user_id} does not have cross-plant access.",
                )
            return None
        if not is_super_user and target not in ctx.allowed_plants:
            raise HttpError(
                403,
                "PLANT_SCOPE_FORBIDDEN",
                f"User {ctx.user_id} does not have access to plant {target}",
            )
        if not is_super_user and ctx.plant_id and ctx.plant_id != target:
            raise HttpError(
                403,
                "PLANT_SCOPE_MISMATCH",
                f"Query plant_id={target} conflicts with active X-Plant-Id={ctx.plant_id}",
            )
        return target

    if ctx.plant_id:
        return ctx.plant_id
    if not is_super_user and len(ctx.allowed_plants) == 1:
        return ctx.allowed_plants[0]
    return None


def assert_tenant_access(
    ctx: RequestContext,
    entity_tenant_id: Optional[str],
    resource_name: str,
) -> None:
    if not entity_tenant_id or entity_tenant_id != ctx.tenant_id:
        raise HttpError(
            403,
            "TENANT_SCOPE_FORBIDDEN",
            f'Access denied: {resource_name} belongs to tenant "{entity_tenant_id or "UNASSIGNED"}", not "{ctx.tenant_id}".',
        )


def assert_plant_access(
    ctx: RequestContext,
    entity_plant_id: Optional[str],
    resource_name: str,
    explicit_plant_filter: Optional[str] = None,
) -> None:
    if "system.all" in ctx.permissions:
        if explicit_plant_filter and entity_plant_id and entity_plant_id != explicit_plant_filter:
            raise HttpError(
                403,
                "PLANT_SCOPE_MISMATCH",
                f"{resource_name} belongs to plant {entity_plant_id}, not {explicit_plant_filter}.",
            )
        return

    if not entity_plant_id:
        return

    if entity_plant_id not in ctx.allowed_plants:
        raise HttpError(
            403,
            "PLANT_SCOPE_FORBIDDEN",
            f"Access denied: {resource_name} belongs to plant {entity_plant_id}, outside user {ctx.user_id} scope.",
        )

    active_scope = explicit_plant_filter or ctx.plant_id
    if active_scope and entity_plant_id != active_scope:
        raise HttpError(
            403,
            "PLANT_SCOPE_MISMATCH",
            f"{resource_name} belongs to plant {entity_plant_id}, which conflicts with active scope {active_scope}.",
        )


def assert_entity_scope(
    ctx: RequestContext,
    entity: Mapping[str, Optional[str]],
    resource_name: str,
    explicit_plant_filter: Optional[str] = None,
) -> None:
    assert_tenant_access(ctx, entity.get("tenant_id"), resource_name)
    assert_plant_access(ctx, entity.get("plant_id"), resource_name, explicit_plant_filter)
