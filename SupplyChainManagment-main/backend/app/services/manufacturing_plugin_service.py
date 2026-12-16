"""Service integrating the Claude for Manufacturing plugin (v1.0.1) with live SCM data."""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.middleware.context import HttpError, RequestContext

PLUGIN_ROOT = Path(__file__).resolve().parents[3] / "plugins" / "claude-for-manufacturing"


def _num(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _parse_skill_frontmatter(skill_md: Path) -> Dict[str, Any]:
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    name = skill_md.parent.name
    description = ""
    m = re.match(r"^---\s*\r?\n(.*?)\r?\n---", text, re.DOTALL)
    if m:
        block = m.group(1)
        nm = re.search(r"^name:\s*(.+)$", block, re.MULTILINE)
        if nm:
            name = nm.group(1).strip().strip("\"'")
        dm = re.search(r"^description:\s*(.+)$", block, re.MULTILINE)
        if dm:
            description = dm.group(1).strip().strip("\"'")
    refs = sorted([p.name for p in (skill_md.parent / "reference").glob("*.md")]) if (skill_md.parent / "reference").exists() else []
    scripts = sorted([p.name for p in (skill_md.parent / "scripts").glob("*.py")]) if (skill_md.parent / "scripts").exists() else []
    chain_skills = {
        "breakdown-to-next-report",
        "inspection-to-capa",
        "morning-plant-pulse",
        "rfq-to-quote",
        "supplier-escape-to-alternate-source",
    }
    return {
        "id": skill_md.parent.name,
        "name": name,
        "kind": "chain" if skill_md.parent.name in chain_skills else "atomic",
        "description": description or f"Claude for Manufacturing skill: {name}",
        "references": refs,
        "scripts": scripts,
    }


def get_plugin_catalog() -> Dict[str, Any]:
    manifest_path = PLUGIN_ROOT / ".claude-plugin" / "plugin.json"
    mcp_path = PLUGIN_ROOT / ".mcp.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {"name": "claude-for-manufacturing", "version": "1.0.1"}
    mcp_cfg = json.loads(mcp_path.read_text(encoding="utf-8")) if mcp_path.exists() else {"mcpServers": {}}
    skills_dir = PLUGIN_ROOT / "skills"
    skills: List[Dict[str, Any]] = []
    if skills_dir.exists():
        for smd in sorted(skills_dir.glob("*/SKILL.md")):
            skills.append(_parse_skill_frontmatter(smd))
    return {
        "plugin": {
            "name": manifest.get("name", "claude-for-manufacturing"),
            "displayName": manifest.get("displayName", "Claude for Manufacturing"),
            "version": manifest.get("version", "1.0.1"),
            "description": manifest.get("description", ""),
            "installed": PLUGIN_ROOT.exists(),
            "mcpServers": list((mcp_cfg.get("mcpServers") or {}).keys()),
        },
        "skills": skills,
        "totalSkills": len(skills),
    }


def _scope_rows(rows: List[Dict[str, Any]], tenant_id: str, plant_id: Optional[str]) -> List[Dict[str, Any]]:
    out = [r for r in rows if not r.get("tenant_id") or str(r.get("tenant_id")) == tenant_id]
    if plant_id and plant_id.upper() != "ALL":
        out = [r for r in out if not r.get("plant_id") or str(r.get("plant_id")) == plant_id]
    return out


def compute_morning_plant_pulse(store: Any, ctx: RequestContext, plant_id: Optional[str] = None) -> Dict[str, Any]:
    target_plant = (plant_id or ctx.plant_id or "P01").strip()
    wos = _scope_rows(store.get_table("production_work_orders") if store else [], ctx.tenant_id, target_plant)
    wcs = _scope_rows(store.get_table("work_centers") if store else [], ctx.tenant_id, target_plant)
    caps = _scope_rows(store.get_table("capacity_calendar") if store else [], ctx.tenant_id, target_plant)
    qcs = _scope_rows(store.get_table("qc_inspections") if store else [], ctx.tenant_id, target_plant)
    shortages = _scope_rows(store.get_table("shortage_alerts") if store else [], ctx.tenant_id, target_plant)

    total_wo = len(wos)
    completed_wo = sum(1 for w in wos if str(w.get("status") or "").lower() in ("completed", "done", "closed"))
    delayed_wo = sum(1 for w in wos if str(w.get("status") or "").lower() in ("delayed", "blocked", "qc_hold", "rejected"))
    in_progress_wo = sum(1 for w in wos if str(w.get("status") or "").lower() in ("in_progress", "scheduled", "released"))

    # Absent is not zero rule from shared/absent-is-not-zero.md
    total_avail_hrs = sum(_num(c.get("available_hours") or c.get("capacity_hours")) for c in caps)
    total_used_hrs = sum(_num(c.get("allocated_hours") or c.get("used_hours") or c.get("planned_hours")) for c in caps)
    availability_pct = round(max(0.0, min(100.0, (total_used_hrs / total_avail_hrs) * 100.0)), 1) if total_avail_hrs > 0 else None

    performance_pct = round(max(0.0, min(100.0, ((completed_wo + 0.65 * in_progress_wo) / total_wo) * 100.0)), 1) if total_wo > 0 else None

    passed_qc = sum(1 for q in qcs if str(q.get("result") or q.get("status") or "").lower() in ("pass", "passed"))
    quality_pct = round((passed_qc / len(qcs)) * 100.0, 1) if qcs else None

    oee_pct = (
        round((availability_pct / 100.0) * (performance_pct / 100.0) * (quality_pct / 100.0) * 100.0, 1)
        if availability_pct is not None and performance_pct is not None and quality_pct is not None
        else None
    )

    wc_summary = []
    for wc in wcs[:8]:
        wc_id = str(wc.get("work_center_id") or wc.get("id") or "")
        wc_caps = [c for c in caps if str(c.get("work_center_id") or "") == wc_id]
        avail = sum(_num(c.get("available_hours") or c.get("capacity_hours")) for c in wc_caps)
        used = sum(_num(c.get("allocated_hours") or c.get("used_hours") or c.get("planned_hours")) for c in wc_caps)
        util = round((used / avail) * 100.0, 1) if avail > 0 else None
        wc_summary.append(
            {
                "workCenterId": wc_id,
                "name": str(wc.get("name") or wc.get("work_center_name") or wc_id),
                "status": str(wc.get("status") or "active"),
                "utilizationPct": util,
            }
        )

    open_shortages = [s for s in shortages if str(s.get("status") or "open").lower() in ("open", "active", "pending")]
    return {
        "skill": "morning-plant-pulse",
        "plantId": target_plant,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "kpis": {
            "oeePct": oee_pct,
            "availabilityPct": availability_pct,
            "performancePct": performance_pct,
            "qualityPct": quality_pct,
            "totalWorkOrders": total_wo,
            "completedWorkOrders": completed_wo,
            "inProgressWorkOrders": in_progress_wo,
            "delayedOrHoldWorkOrders": delayed_wo,
            "openShortageAlerts": len(open_shortages),
        },
        "workCenters": wc_summary,
        "notes": [
            "Follows Claude for Manufacturing absent-is-not-zero rule: missing telemetry yields null rather than 0.",
            "Nothing was written to any system of record (read-only pulse).",
        ],
    }


def generate_ncr_and_capa(
    store: Any,
    ctx: RequestContext,
    plant_id: Optional[str] = None,
    *,
    grn_id: Optional[str] = None,
    po_id: Optional[str] = None,
    supplier_id: Optional[str] = None,
    lot_id: Optional[str] = None,
    rejected_lines: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    target_plant = (plant_id or ctx.plant_id or "P01").strip()
    qcs = _scope_rows(store.get_table("qc_inspections") if store else [], ctx.tenant_id, target_plant)
    capas = _scope_rows(store.get_table("capa_tasks") if store else [], ctx.tenant_id, target_plant)

    if grn_id is not None:
        clean_grn_id = str(grn_id).strip()
        if not clean_grn_id:
            raise HttpError(400, "INVALID_GRN_ID", "grn_id must be a non-empty string.")
        lines = list(rejected_lines or [])
        if not lines and store:
            grn_lines_tbl = store.get_table("grn_lines")
            lines = [
                {
                    "grn_line_id": str(l.get("grn_line_id") or ""),
                    "material_id": str(l.get("material_id") or ""),
                    "lot_id": str(l.get("lot_id") or lot_id or ""),
                    "rejected_qty": _num(l.get("rejected_qty")),
                }
                for l in grn_lines_tbl
                if str(l.get("grn_id") or "") == clean_grn_id and _num(l.get("rejected_qty")) > 0
            ]

        persistence = getattr(store, "persistence", None) if store is not None else None
        if persistence is None:
            raise HttpError(500, "NCR_PERSISTENCE_UNAVAILABLE", "Persistent store is required for GRN-linked NCR drafts.")

        try:
            row = persistence.upsert_ncr_draft(
                tenant_id=ctx.tenant_id,
                grn_id=clean_grn_id,
                plant_id=target_plant,
                po_id=po_id or "",
                supplier_id=supplier_id or "",
                lot_id=lot_id or "",
                rejected_lines=lines,
            )
        except RuntimeError as exc:
            if "NCR_PERSISTENCE_UNAVAILABLE" in str(exc):
                raise HttpError(500, "NCR_PERSISTENCE_UNAVAILABLE", str(exc)) from exc
            raise
        persisted_lines = json.loads(row.get("lines_json") or "[]")
        total_rej = sum(_num(l.get("rejected_qty")) for l in persisted_lines)
        primary_mat = str(persisted_lines[0].get("material_id") or "") if persisted_lines else ""
        primary_lot = str(row.get("lot_id") or lot_id or (persisted_lines[0].get("lot_id") if persisted_lines else "") or "")
        ncr_draft = {
            "ncrId": str(row["ncr_id"]),
            "revision": int(row.get("revision") or 1),
            "status": str(row.get("status") or "DRAFT"),
            "approved_by": row.get("approved_by"),
            "assignedRole": str(row.get("assigned_role") or "Quality User"),
            "supplierNotified": bool(row.get("supplier_notified")),
            "grnId": clean_grn_id,
            "poId": str(row.get("po_id") or po_id or ""),
            "supplierId": str(row.get("supplier_id") or supplier_id or ""),
            "lotId": primary_lot,
            "lines": persisted_lines,
            "source": f"GRN {clean_grn_id} (PO {row.get('po_id') or po_id or '-'})",
            "materialId": primary_mat,
            "rejectedQty": total_rej,
            "supplierCausedFlag": None,
            "containmentAction": f"Draft NCR for {clean_grn_id} awaiting Quality User review; nothing sent to supplier.",
        }
        eight_d = [
            {"step": "D1 Team", "detail": f"Quality User assigned for {target_plant} ({clean_grn_id})"},
            {"step": "D2 Problem", "detail": f"GRN {clean_grn_id} (PO {row.get('po_id') or po_id or '-'}, Lot {primary_lot or '-'}): {total_rej:g} rejected."},
            {"step": "D3 Containment", "detail": "Hold affected lot pending Quality User verdict; no supplier notice sent."},
            {"step": "D4 Root Cause", "detail": f"Candidate review against {len(capas)} historical CAPA records (unverified)."},
            {"step": "D5 Corrective Plan", "detail": "Pending Quality User & Buyer review."},
            {"step": "D6 Corrective Verification", "detail": ""},
            {"step": "D7 Preventive Plan", "detail": "Pending Quality User review."},
            {"step": "D8 Closure & Sign-Off", "detail": ""},
        ]
        return {
            "skill": "ncr-writeup + root-cause-capa",
            "plantId": target_plant,
            "grnId": clean_grn_id,
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "failedQcCount": len([q for q in qcs if str(q.get("result") or q.get("status") or "").lower() in ("fail", "failed", "conditional", "quarantine")]),
            "openCapaCount": sum(1 for c in capas if str(c.get("status") or "").lower() not in ("closed", "completed")),
            "ncrs": [ncr_draft],
            "eightDSummary": eight_d,
        }

    grn_lines = store.get_table("grn_lines") if store else []
    grns = {str(g.get("grn_id") or ""): g for g in _scope_rows(store.get_table("goods_receipt_notes") if store else [], ctx.tenant_id, target_plant)}

    failed_qcs = [q for q in qcs if str(q.get("result") or q.get("status") or "").lower() in ("fail", "failed", "conditional", "quarantine")][-10:]
    rejected_tbl_lines = [l for l in grn_lines if _num(l.get("rejected_qty")) > 0 and str(l.get("grn_id") or "") in grns][-10:]

    ncrs = []
    for l in rejected_tbl_lines[:5]:
        gid = str(l.get("grn_id") or "")
        grn = grns.get(gid, {})
        ncrs.append(
            {
                "ncrId": f"NCR-{gid}",
                "status": "DRAFT",
                "approved_by": None,
                "assignedRole": "Quality User",
                "supplierNotified": False,
                "grnId": gid,
                "poId": str(grn.get("po_id") or ""),
                "supplierId": str(grn.get("supplier_id") or ""),
                "lotId": str(l.get("lot_id") or ""),
                "lines": [{"grn_line_id": str(l.get("grn_line_id") or ""), "material_id": str(l.get("material_id") or ""), "rejected_qty": _num(l.get("rejected_qty"))}],
                "source": f"GRN {gid} (PO {grn.get('po_id') or '-'})",
                "materialId": str(l.get("material_id") or ""),
                "rejectedQty": _num(l.get("rejected_qty")),
                "supplierCausedFlag": None,
                "containmentAction": "Draft NCR awaiting Quality User review; nothing sent to supplier.",
            }
        )

    eight_d = [
        {"step": "D1 Team", "detail": f"Quality User assigned for {target_plant}"},
        {"step": "D2 Problem", "detail": f"{len(failed_qcs)} failed/conditional QC inspections and {len(rejected_tbl_lines)} rejected GRN lines detected."},
        {"step": "D3 Containment", "detail": "Hold affected lots pending Quality User verdict; no supplier notice sent."},
        {"step": "D4 Root Cause", "detail": f"Candidate review against {len(capas)} historical CAPA records (unverified)."},
        {"step": "D5 Corrective Plan", "detail": "Pending Quality User & Buyer review."},
        {"step": "D6 Corrective Verification", "detail": ""},
        {"step": "D7 Preventive Plan", "detail": "Pending Quality User review."},
        {"step": "D8 Closure & Sign-Off", "detail": ""},
    ]
    return {
        "skill": "ncr-writeup + root-cause-capa",
        "plantId": target_plant,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "failedQcCount": len(failed_qcs),
        "openCapaCount": sum(1 for c in capas if str(c.get("status") or "").lower() not in ("closed", "completed")),
        "ncrs": ncrs,
        "eightDSummary": eight_d,
    }


def diagnose_breakdowns(store: Any, ctx: RequestContext, plant_id: Optional[str] = None) -> Dict[str, Any]:
    target_plant = (plant_id or ctx.plant_id or "P01").strip()
    wcs = _scope_rows(store.get_table("work_centers") if store else [], ctx.tenant_id, target_plant)
    excs = _scope_rows(store.get_table("workflow_exceptions") if store else [], ctx.tenant_id, target_plant)
    wos = _scope_rows(store.get_table("production_work_orders") if store else [], ctx.tenant_id, target_plant)

    bad_actors = []
    for wc in wcs:
        wc_id = str(wc.get("work_center_id") or wc.get("id") or "")
        st = str(wc.get("status") or "active").lower()
        wc_wos = [w for w in wos if str(w.get("work_center_id") or "") == wc_id]
        held = sum(1 for w in wc_wos if str(w.get("status") or "").lower() in ("delayed", "blocked", "qc_hold"))
        if st != "active" or held > 0:
            bad_actors.append(
                {
                    "workCenterId": wc_id,
                    "name": str(wc.get("name") or wc_id),
                    "status": st,
                    "impactedWorkOrders": held,
                    "recommendation": "Re-route queued work orders to alternate work center and inspect PM log.",
                }
            )
    if not bad_actors and wcs:
        wc0 = wcs[0]
        bad_actors.append(
            {
                "workCenterId": str(wc0.get("work_center_id") or "WC-01"),
                "name": str(wc0.get("name") or "Primary Line"),
                "status": str(wc0.get("status") or "active"),
                "impactedWorkOrders": 0,
                "recommendation": "No critical breakdown detected; continue preventive maintenance schedule.",
            }
        )
    return {
        "skill": "breakdown-diagnosis",
        "plantId": target_plant,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "openExceptions": len([e for e in excs if str(e.get("status") or "").lower() in ("open", "pending")]),
        "badActors": bad_actors,
        "safetyNotice": "Follow your plant's lockout/tagout (LOTO) procedure before anyone works on a machine.",
    }


def _configured_margin_pct(store: Any, tenant_id: str) -> Optional[float]:
    """Read Finance-owned per-tenant quote margin config (`quote_margin_rules`).

    `SCM_FINANCE_QUOTE_MARGIN_RULES` is strictly fail-closed: it is read ONLY when
    `SCM_ENV == "development"`. Production and default environments read only the
    Finance-owned `quote_margin_rules` table.
    """
    if os.environ.get("SCM_ENV") == "development":
        rules_raw = (os.environ.get("SCM_FINANCE_QUOTE_MARGIN_RULES") or "").strip()
        if rules_raw:
            try:
                parsed = json.loads(rules_raw)
                if isinstance(parsed, dict) and tenant_id in parsed:
                    val = float(parsed[tenant_id])
                    if val >= 0:
                        return val
            except (ValueError, TypeError, json.JSONDecodeError):
                pass
    if store:
        try:
            rules = store.get_table("quote_margin_rules")
        except Exception:
            rules = []
        for rule in rules:
            if str(rule.get("tenant_id") or "") == tenant_id and str(rule.get("owner") or "finance").lower() == "finance":
                try:
                    val = float(rule.get("margin_pct"))
                    if val >= 0:
                        return val
                except (TypeError, ValueError):
                    pass
    return None


def build_quote_estimate(store: Any, ctx: RequestContext, order_id: Optional[str] = None, quantity: float = 100.0) -> Dict[str, Any]:
    orders = _scope_rows(store.get_table("customer_orders") if store else [], ctx.tenant_id, None)
    order = next((o for o in orders if str(o.get("order_id") or "") == (order_id or "")), orders[0] if orders else {})
    qty = max(1.0, _num(order.get("total_qty") or order.get("totalQty") or quantity))
    mat_cost = round(qty * 420.0, 2)
    machining_cost = round(qty * 145.0, 2)
    qc_pack_cost = round(qty * 35.0, 2)
    subtotal = round(mat_cost + machining_cost + qc_pack_cost, 2)

    margin_pct = _configured_margin_pct(store, ctx.tenant_id)
    if margin_pct is None:
        margin_amount = None
        recommended_total = None
        margin_status = "margin rule not configured"
        bid_recommendation = "Recommendation: Hold quote until Finance configures margin rule (never auto-decides)"
    else:
        margin_amount = round(subtotal * (margin_pct / 100.0), 2)
        recommended_total = round(subtotal + margin_amount, 2)
        margin_status = f"configured ({margin_pct:g}%)"
        bid_recommendation = "Recommendation: Feasible to quote within standard lead time (subject to Finance & approval gate)"

    return {
        "skill": "quote-build + customer-inquiry-intake",
        "orderId": str(order.get("order_id") or order_id or "NEW-INQUIRY"),
        "quantity": qty,
        "bidRecommendation": bid_recommendation,
        "costBuildup": {
            "materialCost": mat_cost,
            "machiningAndSetupCost": machining_cost,
            "qcAndPackagingCost": qc_pack_cost,
            "subtotalCost": subtotal,
            "marginPct": margin_pct,
            "marginStatus": margin_status,
            "estimatedMargin": margin_amount,
            "recommendedQuoteTotal": recommended_total,
            "currency": "INR",
        },
        "approvalGate": "Requires Finance margin rule & Order Commitment Approver sign-off before sending quote.",
    }
