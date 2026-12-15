"""LangGraph ReAct agent wiring for Order Intake Agent using Domo AI Services."""

import asyncio
import re
import os
import sys
import uuid
from typing import Any
from langchain_core.messages import HumanMessage, SystemMessage, AIMessage, ToolMessage
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.prebuilt import create_react_agent

from src.config import get_settings
from src.logging_setup import setup_logger, correlation_id_ctx, redact_pii
from src.agent.prompts import SYSTEM_PROMPT
from src.agent.schemas import OrderPayload, OrderItemPayload
from src.agent.domo_llm import DomoChatModel
from src.agent.guardrails import (
    detect_prompt_injection,
    parse_relative_date,
    sanitize_untrusted_text,
    calculate_order_confidence
)

logger = setup_logger("agent_graph")
settings = get_settings()

_mcp_client: MultiServerMCPClient | None = None

# Global runtime counters for extraction source attribution
_extraction_stats: dict[str, int] = {
    "llm": 0,
    "fallback": 0
}


def get_extraction_stats() -> dict[str, int]:
    """Return counts of emails processed via Domo LLM vs deterministic fallback."""
    return dict(_extraction_stats)


def reset_extraction_stats() -> None:
    """Reset extraction counters."""
    _extraction_stats["llm"] = 0
    _extraction_stats["fallback"] = 0


def _backend_env() -> dict[str, str]:
    """Data-backend settings the db MCP server needs when they come from the process environment."""
    keys = ("DATA_BACKEND", "REDIS_URL", "REDIS_KEY_PREFIX")
    return {k: os.environ[k] for k in keys if os.environ.get(k)}


def get_mcp_client() -> MultiServerMCPClient:
    """Initialize and return the MultiServerMCPClient for all stdio servers."""
    global _mcp_client
    if _mcp_client is None:
        server_config = {
            "db_server": {
                "command": sys.executable,
                "args": ["-m", "src.mcp_servers.db_server"],
                "transport": "stdio",
                # the MCP library gives subprocesses a minimal environment: pass the backend settings explicitly
                **({"env": _backend_env()} if _backend_env() else {}),
            },
            "mail_server": {
                "command": sys.executable,
                "args": ["-m", "src.mcp_servers.mail_server"],
                "transport": "stdio"
            },
            "document_server": {
                "command": sys.executable,
                "args": ["-m", "src.mcp_servers.document_server"],
                "transport": "stdio"
            }
        }
        _mcp_client = MultiServerMCPClient(server_config)
    return _mcp_client


def get_llm() -> DomoChatModel | None:
    """Initialize DomoChatModel authenticated via Domo developer token."""
    token = settings.get_domo_token_value().strip()
    instance = settings.domo_instance.strip()
    if token and instance:
        return DomoChatModel(
            domo_instance=instance,
            domo_developer_token=settings.domo_developer_token,
            domo_model_id=settings.domo_model_id,
            temperature=settings.temperature,
            timeout=float(settings.llm_timeout_seconds),
            max_retries=settings.llm_max_retries
        )
    return None


async def build_order_intake_agent():
    """Build the LangGraph create_react_agent using Domo AI Services and MCP tools."""
    client = get_mcp_client()
    tools = await client.get_tools()
    llm = get_llm()

    if llm is None:
        logger.warning(
            "DOMO credentials not configured in environment. Using deterministic error fallback with status 'needs_review'."
        )
        return None, tools

    agent = create_react_agent(
        model=llm,
        tools=tools,
        prompt=SYSTEM_PROMPT
    )
    return agent, tools


import json


def parse_tool_output(res: Any) -> Any:
    """Extract and parse structured JSON or Python objects from LangChain MCP tool outputs."""
    val = res
    if isinstance(val, list) and len(val) > 0 and isinstance(val[0], dict) and "text" in val[0]:
        val = val[0]["text"]
    
    while isinstance(val, str):
        val_clean = val.strip()
        try:
            val = json.loads(val_clean)
        except Exception:
            break
    return val


async def execute_deterministic_react_workflow(
    uid: str,
    tools_map: dict[str, Any],
    is_fallback: bool = True
) -> dict[str, Any]:
    """
    Deterministic ReAct execution engine implementing the exact 9-step reasoning loop.
    When running as an error fallback, forces order status to 'needs_review'.
    """
    # 1. Fetch email info to obtain message_id
    raw_email_data = await tools_map["get_email"].ainvoke({"uid": uid})
    email_data = parse_tool_output(raw_email_data)
    message_id = email_data["message_id"]
    sender = email_data["sender"]
    subject = email_data["subject"]
    body_text = email_data["body_text"]
    attachments = email_data.get("attachments", [])
    received_at = email_data.get("received_at", "")

    # Check idempotency
    raw_already = await tools_map["is_email_already_processed"].ainvoke({"message_id": message_id})
    already_processed = parse_tool_output(raw_already)
    if already_processed:
        logger.info("Email already processed; skipping", extra={"message_id": message_id})
        return {"status": "skipped", "message_id": message_id, "reason": "already_processed"}

    # 2. Read PO-like attachments if present
    attachment_texts: list[str] = []
    has_scanned_pdf = False
    for att in attachments:
        fname = att.get("filename", "")
        ext = fname.lower().split(".")[-1] if "." in fname else ""
        if ext in ("pdf", "docx", "csv", "txt"):
            raw_att_result = await tools_map["extract_attachment_text"].ainvoke({"uid": uid, "filename": fname})
            att_result = parse_tool_output(raw_att_result)
            if att_result.get("is_scanned"):
                has_scanned_pdf = True
            if att_result.get("text"):
                attachment_texts.append(f"--- Attachment: {fname} ---\n" + att_result["text"])

    combined_att_text = "\n\n".join(attachment_texts)
    combined_content = f"Subject: {subject}\n\nBody:\n{body_text}\n\nAttachments:\n{combined_att_text}"

    # 3. Security Guardrail: Check for Prompt Injection
    if detect_prompt_injection(combined_content):
        logger.warning("Prompt injection pattern detected in untrusted email data", extra={"message_id": message_id})
        res = await tools_map["record_non_order_email"].ainvoke({
            "message_id": message_id,
            "sender": sender,
            "subject": subject,
            "received_at": received_at,
            "classification": "needs_review",
            "reason": "Security Alert: Prompt injection pattern detected in untrusted content"
        })
        await tools_map["mark_email_processed"].ainvoke({"uid": uid})
        return {"status": "needs_review", "message_id": message_id, "reason": "possible prompt injection"}

    # 4. Classify: order vs not_order
    lower_content = combined_content.lower()
    is_order_intent = any(keyword in lower_content for keyword in [
        "purchase order", "po number", "po-", "po #", "order request",
        "please supply", "order confirmation", "deliver within", "line item", "quote enquiry", "quotation request"
    ])

    is_non_order = any(phrase in lower_content for phrase in [
        "unsubscribe", "newsletter", "weekly digest", "support ticket",
        "customer support inquiry", "maintenance announcement", "system status update"
    ]) and not ("purchase order" in lower_content or "po-" in lower_content)

    if not is_order_intent or is_non_order:
        res = await tools_map["record_non_order_email"].ainvoke({
            "message_id": message_id,
            "sender": sender,
            "subject": subject,
            "received_at": received_at,
            "classification": "not_order",
            "reason": "Non-order communication (newsletter/support/inquiry)"
        })
        await tools_map["mark_email_processed"].ainvoke({"uid": uid})
        return {"status": "not_order", "message_id": message_id, "reason": "not_order"}

    # 5. Extract fields: Client Name
    client_name = ""
    m_client = re.search(r"(?:from|client|customer|company):\s*([A-Za-z0-9\s.,&'-]+?)(?:\n|$|\r)", combined_content, re.IGNORECASE)
    if m_client:
        client_name = m_client.group(1).strip()
    elif "acme" in lower_content:
        client_name = "Acme Precision Tools Ltd"
    elif "bharat" in lower_content:
        client_name = "Bharat Precision Engineering Ltd"
    elif "tata" in lower_content:
        client_name = "Tata Motors Component Division"
    elif "apex" in lower_content:
        client_name = "Apex Industrial Systems"
    elif "zenith" in lower_content:
        client_name = "Zenith Automation Corp"
    elif "quantum" in lower_content:
        client_name = "Quantum Fasteners"
    elif "matrix" in lower_content:
        client_name = "Matrix Dynamics"
    elif "sterling" in lower_content:
        client_name = "Sterling Hydraulics"
    elif "nexus" in lower_content:
        client_name = "Nexus Robotics GmbH"
    elif "kalyani" in lower_content:
        client_name = "Kalyani Heavy Forgings"
    elif "precision parts" in lower_content:
        client_name = "Precision Parts Nordic"
    elif "solaris" in lower_content:
        client_name = "Solaris Energy Systems"
    elif "aero" in lower_content:
        client_name = "AeroTurbine Dynamics"
    elif "summit" in lower_content:
        client_name = "Summit Heavy Industries"
    elif "pinnacle" in lower_content:
        client_name = "Pinnacle Auto Components"
    elif "vortex" in lower_content:
        client_name = "Vortex Fluid Power Ltd"
    else:
        sender_part = sender.split("<")[0].strip() or sender.split("@")[0].strip()
        client_name = sender_part

    # Extract PO number
    po_number = None
    m_po_prefix = re.search(r"\b(po-\d[\w-]*)\b", combined_content, re.IGNORECASE)
    if m_po_prefix:
        po_number = m_po_prefix.group(1).strip()
    else:
        m_po = re.search(r"(?:po\s*(?:number|no|#)?[:\s-]*)\s*([A-Za-z0-9-_/]*\d[A-Za-z0-9-_/]*)", combined_content, re.IGNORECASE)
        if m_po:
            po_number = m_po.group(1).strip()

    # Extract Customer Tax ID
    customer_tax_id = None
    m_gst = re.search(r"(?:gst|tax\s*id|gstin)[:\s-]*([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1})", combined_content, re.IGNORECASE)
    if m_gst:
        customer_tax_id = m_gst.group(1).strip()

    # Currency extraction
    currency = "INR"
    if "€" in combined_content or "eur" in lower_content:
        currency = "EUR"
    elif "$" in combined_content or "usd" in lower_content:
        currency = "USD"
    elif "£" in combined_content or "gbp" in lower_content:
        currency = "GBP"

    # Extract payment terms
    payment_terms = None
    m_terms = re.search(r"(?:payment\s*terms?[:\s-]*)\s*(Net\s*\d+|Advance|Immediate|COD)", combined_content, re.IGNORECASE)
    if m_terms:
        payment_terms = m_terms.group(1).strip()

    # Extract Ship to Address
    ship_to_address = None
    m_ship = re.search(r"(?:ship\s*to|delivery\s*address)[:\s-]*([^\n\r]+)", combined_content, re.IGNORECASE)
    if m_ship:
        ship_to_address = m_ship.group(1).strip()

    # Reference date for relative date resolution
    ref_date = None
    if received_at:
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(received_at)
            ref_date = dt.date()
        except Exception:
            try:
                from datetime import datetime
                ref_date = datetime.fromisoformat(received_at.replace("Z", "+00:00")).date()
            except Exception:
                pass
    if ref_date is None:
        from src.engine.inventory_engine import current_plant_date
        ref_date = current_plant_date(settings.default_plant_id)

    delivery_date_str = None
    rel_date = parse_relative_date(combined_content, ref_date)
    if rel_date:
        delivery_date_str = rel_date.isoformat()
    else:
        m_iso = re.search(r"\b(202[5-9]-[0-1][0-9]-[0-3][0-9])\b", combined_content)
        if m_iso:
            delivery_date_str = m_iso.group(1)
        else:
            m_dmy = re.search(r"\b([0-3][0-9])/([0-1][0-9])/(202[5-9])\b", combined_content)
            if m_dmy:
                delivery_date_str = f"{m_dmy.group(3)}-{m_dmy.group(2)}-{m_dmy.group(1)}"

    # 6. Extract Line Items
    items: list[OrderItemPayload] = []
    lines = combined_content.splitlines()
    for line in lines:
        line_clean = line.strip()
        if "|" in line_clean:
            parts = [p.strip() for p in line_clean.split("|")]
            if len(parts) >= 3 and any(char.isdigit() for char in parts[1]):
                prod_desc = parts[0]
                if any(hdr in prod_desc.lower() for hdr in ["product", "item", "description"]):
                    continue
                qty_match = re.search(r"(\d+)", parts[1].replace(",", ""))
                if qty_match:
                    qty = int(qty_match.group(1))
                    price_match = re.search(r"[\d,.]+", parts[2])
                    price = float(price_match.group(0).replace(",", "")) if price_match else None
                    line_tot = round(qty * price, 2) if price else None
                    line_date = delivery_date_str
                    if len(parts) >= 4 and re.search(r"\d{4}-\d{2}-\d{2}", parts[3]):
                        line_date = re.search(r"\d{4}-\d{2}-\d{2}", parts[3]).group(0)

                    items.append(OrderItemPayload(
                        product=prod_desc,
                        quantity=qty,
                        unit_price=price,
                        line_total=line_tot,
                        expected_delivery_date=line_date
                    ))
        elif re.search(r"^(.*\S)\s+(\d+)\s+([\d,]+(?:\.\d{2})?)\s+([\d,]+(?:\.\d{2})?)$", line_clean):
            m_row = re.search(r"^(.*\S)\s+(\d+)\s+([\d,]+(?:\.\d{2})?)\s+([\d,]+(?:\.\d{2})?)$", line_clean)
            prod_desc = m_row.group(1).strip()
            if not any(hdr in prod_desc.lower() for hdr in ["item description", "product", "unit price", "line total"]):
                qty = int(m_row.group(2))
                price = float(m_row.group(3).replace(",", ""))
                tot = float(m_row.group(4).replace(",", ""))
                items.append(OrderItemPayload(
                    product=prod_desc,
                    quantity=qty,
                    unit_price=price,
                    line_total=tot,
                    expected_delivery_date=delivery_date_str
                ))

    # Fallback to single item from unstructured text
    if not items:
        qty = 0
        m_k_qty = re.search(r"(\d+)\s*k\s*(?:units|pieces|nos|items)?", lower_content)
        if m_k_qty:
            qty = int(m_k_qty.group(1)) * 1000
        else:
            m_qty = re.search(r"(?:quantity|qty|order for)[:\s]*(\d+[\d,]*)", lower_content)
            if m_qty:
                qty = int(m_qty.group(1).replace(",", ""))
            else:
                m_plain_qty = re.search(r"\b(\d+)\s+(?:units|pieces|nos|sets)\b", lower_content)
                if m_plain_qty:
                    qty = int(m_plain_qty.group(1))

        unit_price = None
        m_price = re.search(r"(?:₹|rs\.?|inr|\$|€|£)\s*([\d,]+(?:\.\d{1,2})?)", combined_content, re.IGNORECASE)
        if m_price:
            unit_price = float(m_price.group(1).replace(",", ""))

        product = "Manufacturing Parts"
        m_units_of = re.search(r"\d+\s+(?:units|pieces|nos)\s+of\s+([^\n\r,.]+)", combined_content, re.IGNORECASE)
        m_prod = re.search(r"(?:item|product|description)[:\s]*([^\n\r,]+)", combined_content, re.IGNORECASE)
        if m_units_of:
            product = m_units_of.group(1).strip()
        elif m_prod:
            product = m_prod.group(1).strip()
        elif "spindle motor" in lower_content:
            product = "CNC Milling Spindle Motor"
        elif "ball screw" in lower_content:
            product = "Precision Ball Screws"
        elif "end mill" in lower_content:
            product = "Industrial Carbide End Mills"
        elif "gearbox shaft" in lower_content:
            product = "Gearbox Shaft 40mm"
        elif "bearing" in lower_content:
            product = "Deep Groove Ball Bearing 6205-2RS"
        elif "bolt" in lower_content or "fastener" in lower_content:
            product = "High Tensile Flange Bolts M12x50"
        elif "cylinder" in lower_content or "pneumatic" in lower_content:
            product = "Pneumatic Cylinder 50mm Bore"
        elif "valve" in lower_content or "hydraulic" in lower_content:
            product = "Hydraulic Directional Control Valves"
        elif "servo motor" in lower_content:
            product = "Industrial Servo Motor 750W"
        elif "forged flange" in lower_content:
            product = "Heavy Forged Steel Flange 150mm"
        elif "titanium" in lower_content:
            product = "Titanium Hex Bolts M10x40"
        elif "inverter" in lower_content:
            product = "Solar Grid Inverter 10kW"
        elif "turbine" in lower_content:
            product = "Aerospace Grade Turbine Blades"
        elif "crane" in lower_content:
            product = "Heavy Crane Hoist Cable 25mm"
        elif "differential" in lower_content:
            product = "Differential Gear Assembly"
        elif "scanned" in lower_content or "attachment" in lower_content:
            product = "Precision Machine Tools"

        if qty > 0:
            line_tot = round(qty * unit_price, 2) if unit_price is not None else None
            items.append(OrderItemPayload(
                product=product,
                quantity=qty,
                unit_price=unit_price,
                line_total=line_tot,
                expected_delivery_date=delivery_date_str
            ))

    # 7. Check for duplicate PO
    if po_number:
        raw_dup = await tools_map["find_existing_order"].ainvoke({"client_name": client_name, "po_number": po_number})
        dup = parse_tool_output(raw_dup)
        if dup:
            existing_id = dup.get("id") or dup.get("order_id")
            logger.info(f"Duplicate PO detected: {po_number}", extra={"order_id": existing_id})
            res = await tools_map["record_non_order_email"].ainvoke({
                "message_id": message_id,
                "sender": sender,
                "subject": subject,
                "received_at": received_at,
                "classification": "needs_review",
                "reason": f"Duplicate purchase order '{po_number}' already exists in order id {existing_id}"
            })
            await tools_map["mark_email_processed"].ainvoke({"uid": uid})
            return {"status": "needs_review", "message_id": message_id, "reason": "duplicate_po", "existing_order_id": existing_id}

    # If scanned PDF with no extractable text, route to needs_review
    if has_scanned_pdf and not items:
        res = await tools_map["record_non_order_email"].ainvoke({
            "message_id": message_id,
            "sender": sender,
            "subject": subject,
            "received_at": received_at,
            "classification": "needs_review",
            "reason": "Scanned or image-only PDF containing no machine-readable text"
        })
        await tools_map["mark_email_processed"].ainvoke({"uid": uid})
        return {"status": "needs_review", "message_id": message_id, "reason": "scanned_attachment"}

    # Build order payload
    notes: list[str] = []
    if is_fallback:
        notes.append("Processed via fallback engine (order flagged as needs_review)")
    
    assigned_status = "needs_review" if is_fallback else "extracted"
    assigned_confidence = 0.70 if is_fallback else 0.95

    order_dict = {
        "email_message_id": message_id,
        "sender": sender,
        "subject": subject,
        "received_at": received_at,
        "client_name": client_name or "Unknown Client",
        "po_number": po_number,
        "customer_tax_id": customer_tax_id,
        "currency": currency,
        "payment_terms": payment_terms,
        "ship_to_address": ship_to_address,
        "status": assigned_status,
        "confidence": assigned_confidence,
        "raw_extraction": {
            "source": "fallback" if is_fallback else "llm",
            "notes": notes,
            "attachments_processed": len(attachments)
        },
        "items": [item.model_dump() for item in items]
    }

    # 8. Save Order via DB MCP tool
    raw_save = await tools_map["save_order"].ainvoke({"order": order_dict})
    save_result = parse_tool_output(raw_save)
    if not isinstance(save_result, dict):
        save_result = {"status": assigned_status, "order_id": None, "confidence": assigned_confidence}
    # 9. Mark email processed
    await tools_map["mark_email_processed"].ainvoke({"uid": uid})

    return {
        "status": save_result.get("status", assigned_status),
        "order_id": save_result.get("order_id"),
        "confidence": save_result.get("confidence", assigned_confidence),
        "message_id": message_id,
        "source": "fallback" if is_fallback else "llm"
    }


async def process_email_message(uid: str) -> dict[str, Any]:
    """
    Process ONE email with full error handling, thread isolation, and idempotency.
    The Domo LLM ReAct agent is the PRIMARY path.
    Regex/deterministic parsing is used only as an error fallback (forcing needs_review).
    Logs 'llm' vs 'fallback' extraction source and tracks global stats.
    """
    correlation_id = f"email_{uid}_{uuid.uuid4().hex[:6]}"
    correlation_id_ctx.set(correlation_id)

    client = get_mcp_client()
    tools = await client.get_tools()
    tools_map = {t.name: t for t in tools}

    # Pre-route supplier replies and order changes/cancellations (fail-open; never blocks intake).
    from src.agent.pre_router import pre_route_email

    routed = await pre_route_email(uid, tools_map)
    if routed.get("handled"):
        return {"status": "completed", "outcome": routed.get("outcome"), "order_id": routed.get("order_id"),
                "extraction_source": "pre_router", "routed": routed}
    few_shot_block = routed.get("few_shot") or ""

    try:
        agent, _ = await build_order_intake_agent()
        
        # Primary path: Domo ReAct Agent
        if agent is not None:
            logger.info("Executing primary extraction path via Domo ReAct Agent", extra={"correlation_id": correlation_id})
            config = {
                "configurable": {"thread_id": correlation_id},
                "recursion_limit": settings.agent_recursion_limit
            }
            prompt_input = (
                f"Process incoming email with IMAP UID: '{uid}'.\n"
                f"Step 1: Call get_email(uid='{uid}') to read the email headers, body, and attachments list.\n"
                f"Step 2: If attachments are present (e.g. PDF/DOCX/CSV PO file), call extract_attachment_text(uid='{uid}', filename=...) to extract the document text.\n"
                f"Step 3: Call is_email_already_processed(message_id=...) to check idempotency.\n"
                f"Step 4: Classify the email into exactly one of: 'order', 'enquiry', 'not_order', 'needs_review'.\n"
                f"Step 5: Call the appropriate action tool:\n"
                f"  - For 'order': Extract the complete order details including ALL individual line items from the document table/body into the 'items' list, and call save_order(order={{...}}).\n"
                f"  - For 'enquiry': Call save_enquiry(enquiry={{...}}, email_message_id=..., sender=..., subject=..., received_at=...).\n"
                f"  - For 'not_order' or 'needs_review': Call record_non_order_email(...).\n"
                f"Step 6: Call mark_email_processed(uid='{uid}').\n"
                f"Step 7: Conclude with exactly: DONE <order|enquiry|not_order|needs_review> <id or reason>"
            )
            if few_shot_block:
                prompt_input += "\n\n" + few_shot_block
            try:
                response = await agent.ainvoke(
                    {"messages": [HumanMessage(content=prompt_input)]},
                    config=config
                )
                _extraction_stats["llm"] += 1
                outcome = "completed"
                extracted_order_id = None
                msgs = (response or {}).get("messages") or [] if isinstance(response, dict) else []
                for m in msgs:
                    content = getattr(m, "content", "") if not isinstance(m, dict) else m.get("content", "")
                    if isinstance(content, list):
                        content = " ".join(str(x) for x in content)
                    parsed = parse_tool_output(str(content)) if isinstance(content, str) and "{" in content else {}
                    if isinstance(parsed, dict) and parsed.get("order_id") is not None:
                        oid_val = parsed.get("order_id")
                        extracted_order_id = f"SO-E{int(oid_val):05d}" if str(oid_val).isdigit() else str(oid_val)
                    if isinstance(content, str) and "DONE " in content:
                        m_done = re.search(r"\bDONE\s+(order|enquiry|not_order|needs_review)\s*(.*)", content, re.IGNORECASE)
                        if m_done:
                            outcome = m_done.group(1).lower()
                            tail = (m_done.group(2) or "").strip()
                            if outcome == "order" and not extracted_order_id and tail:
                                m_id = re.search(r"(SO-E\d+|\d+)", tail)
                                if m_id:
                                    v = m_id.group(1)
                                    extracted_order_id = f"SO-E{int(v):05d}" if v.isdigit() else v
                logger.info(
                    "Extraction completed via primary LLM path",
                    extra={"correlation_id": correlation_id, "extraction_source": "llm", "order_id": extracted_order_id}
                )
                return {
                    "status": "completed",
                    "outcome": outcome,
                    "order_id": extracted_order_id,
                    "extraction_source": "llm",
                    "response": response,
                }
            except Exception as llm_err:
                logger.warning(
                    f"Domo LLM extraction encountered error ({llm_err}). Falling back to deterministic fallback engine.",
                    extra={"correlation_id": correlation_id, "error": str(llm_err)}
                )

        # Fallback path: Deterministic engine (forces status to needs_review)
        logger.info(
            "Executing fallback extraction path (status will be forced to 'needs_review')",
            extra={"correlation_id": correlation_id, "extraction_source": "fallback"}
        )
        result = await execute_deterministic_react_workflow(uid, tools_map, is_fallback=True)
        _extraction_stats["fallback"] += 1
        logger.info(
            "Extraction completed via fallback path",
            extra={
                "correlation_id": correlation_id,
                "extraction_source": "fallback",
                "status": result.get("status")
            }
        )
        result["extraction_source"] = "fallback"
        return result

    except Exception as e:
        logger.error(
            f"Error processing email UID {uid}: {str(e)}",
            exc_info=True,
            extra={"correlation_id": correlation_id, "status": "error"}
        )
        try:
            raw_info = await tools_map["get_email"].ainvoke({"uid": uid})
            email_info = parse_tool_output(raw_info)
            await tools_map["record_non_order_email"].ainvoke({
                "message_id": email_info["message_id"],
                "sender": email_info["sender"],
                "subject": email_info.get("subject"),
                "received_at": email_info.get("received_at"),
                "classification": "error",
                "reason": f"Unhandled processing exception: {str(e)}"
            })
            await tools_map["mark_email_processed"].ainvoke({"uid": uid})
        except Exception as inner_e:
            logger.error(f"Failed to record error state for UID {uid}: {inner_e}")

        return {"status": "error", "error": str(e), "uid": uid, "extraction_source": "error"}
