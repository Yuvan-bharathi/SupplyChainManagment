"""Integration test running the full ReAct agent workflow on a single email."""

from email.message import EmailMessage
import pytest
import smtplib
import uuid
from src.config import get_settings
from src.mcp_servers.mail_server import list_unread_emails
from src.agent.graph import process_email_message


@pytest.mark.asyncio
async def test_process_single_clean_email():
    settings = get_settings()
    if not settings.smtp_user or not settings.smtp_password:
        pytest.skip("Ethereal credentials not available")

    # Send a clean single-item purchase order
    po_num = f"PO-{uuid.uuid4().hex[:6].upper()}"
    client = "Apex Industrial Systems"
    msg = EmailMessage()
    msg["Message-ID"] = f"<order-{uuid.uuid4()}@apexindustrial.com>"
    msg["Subject"] = f"Purchase Order {po_num} from {client}"
    msg["From"] = "procurement@apexindustrial.com"
    msg["To"] = settings.smtp_user
    msg.set_content(
        f"Dear Team,\n\n"
        f"Please accept our purchase order {po_num}.\n"
        f"Customer: {client}\n"
        f"Item: High Precision Linear Guide Rails 20mm\n"
        f"Quantity: 20\n"
        f"Unit Price: Rs 4,500.00\n"
        f"Expected Delivery Date: 2026-12-25\n"
        f"Payment Terms: Net 30\n\n"
        f"Regards,\nProcurement Department"
    )

    from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

    @retry(
        retry=retry_if_exception_type((smtplib.SMTPException, OSError, ConnectionError)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        reraise=True
    )
    def _send_mail():
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as server:
            server.starttls()
            server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)

    _send_mail()

    # Find the email in unread
    unreads = list_unread_emails(limit=25)
    target = next((e for e in unreads if po_num in e["subject"]), None)
    assert target is not None, f"Could not find sent email with subject containing {po_num}"

    # Process through ReAct agent
    result = await process_email_message(target["uid"])
    print("Agent execution result:", result)
    assert result["status"] in ("completed", "extracted", "needs_review")
    if result.get("order_id"):
        # order ids are business keys such as "SO-E02316" (legacy rows may still be integers)
        oid = result["order_id"]
        assert (isinstance(oid, int) and oid > 0) or (isinstance(oid, str) and oid.startswith("SO-"))


if __name__ == "__main__":
    import asyncio
    asyncio.run(test_process_single_clean_email())
