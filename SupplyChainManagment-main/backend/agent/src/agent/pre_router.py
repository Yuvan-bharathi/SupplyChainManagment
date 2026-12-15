"""Pre-routing for inbound email before the Order & Enquiry Intake agent runs.

Routes two email kinds that must NOT be treated as new orders/enquiries:
1. Supplier replies (sender is a known supplier)  -> supplier follow-up agent.
2. Order changes / cancellations for existing orders -> order-change agent (human-approved apply).

For everything else it returns a context dict with few-shot precedents (past human corrections of the
intake agent on similar emails) that the caller appends to the intake prompt.

Fail-open by design: any error here is logged and the email continues down the normal intake path,
so this layer can never block intake.
"""

from __future__ import annotations

from typing import Any

from src.agent.guardrails import detect_prompt_injection
from src.logging_setup import setup_logger

logger = setup_logger("pre_router")


def _parse(raw: Any) -> Any:
    from src.agent.graph import parse_tool_output

    return parse_tool_output(raw)


def _record_processed(message_id: str, sender: str, subject: str, received_at: Any, classification: str) -> None:
    from src.data.backend import is_hybrid

    if is_hybrid():
        from src.data.factory import get_order_store

        get_order_store().record_email(message_id, sender, subject, str(received_at or "") or None, classification)
        return

    from src.platform.db import execute

    execute(
        """
        INSERT INTO public.processed_emails (message_id, sender, subject, received_at, classification)
        VALUES (%s, %s, %s, NULLIF(%s, '')::timestamptz, %s)
        ON CONFLICT (message_id) DO UPDATE SET classification = EXCLUDED.classification;
        """,
        (message_id, sender, subject, str(received_at or ""), classification),
    )


async def pre_route_email(uid: str, tools_map: dict[str, Any]) -> dict[str, Any]:
    """Return {'handled': True, ...} when routed here, else {'handled': False, 'few_shot': str}."""
    try:
        email = _parse(await tools_map["get_email"].ainvoke({"uid": uid}))
        message_id = email["message_id"]
        sender = email.get("sender") or ""
        subject = email.get("subject") or ""
        body = email.get("body_text") or ""
        received_at = email.get("received_at")
        if _parse(await tools_map["is_email_already_processed"].ainvoke({"message_id": message_id})):
            return {"handled": False, "few_shot": ""}
        if detect_prompt_injection(f"{subject}\n{body}"):
            return {"handled": False, "few_shot": ""}  # the intake path quarantines it as needs_review

        from src.agents.suppliers.agent import find_supplier_by_sender, ingest_supplier_email

        supplier = find_supplier_by_sender(sender)
        if supplier:
            upd = ingest_supplier_email(supplier=supplier, email_message_id=message_id, subject=subject, body=body)
            _record_processed(message_id, sender, subject, received_at, "supplier_update")
            await tools_map["mark_email_processed"].ainvoke({"uid": uid})
            logger.info("Routed supplier email", extra={"message_id": message_id, "status": upd.get("update_type")})
            return {"handled": True, "outcome": "supplier_update", "update_id": upd.get("update_id")}

        from src.agents.order_changes.detector import detect_change_intent
        from src.agents.order_changes.service import create_change_request

        intent = detect_change_intent(subject, body)
        if intent.is_change:
            req = create_change_request(email_message_id=message_id, sender=sender, subject=subject, body=body, intent=intent)
            if req is not None:
                _record_processed(message_id, sender, subject, received_at, "order_change")
                await tools_map["mark_email_processed"].ainvoke({"uid": uid})
                logger.info("Routed order change email", extra={"message_id": message_id, "order_id": req.get("order_id")})
                return {"handled": True, "outcome": "order_change", "change_id": req.get("change_id"),
                        "order_id": req.get("order_id")}

        from src.services.feedback import few_shot_examples, format_few_shot_block

        block = format_few_shot_block(few_shot_examples("intake", f"{subject}\n{body[:2000]}", k=3))
        return {"handled": False, "few_shot": block}
    except Exception as exc:  # fail-open
        logger.warning(f"pre_route_email failed open for uid={uid}: {type(exc).__name__}: {exc}")
        return {"handled": False, "few_shot": ""}
