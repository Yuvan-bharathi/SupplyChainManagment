"""Mail MCP Server exposing least-privilege tools for reading and marking emails."""

import email
import email.header
import email.policy
import imaplib
import os
import re
from pathlib import Path
from typing import Any
from bs4 import BeautifulSoup
from mcp.server.fastmcp import FastMCP
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from src.config import get_settings
from src.logging_setup import setup_logger, redact_pii

logger = setup_logger("mail_mcp_server")
settings = get_settings()

mcp = FastMCP("mail-mcp")

# Shared cache directory for attachments accessible across MCP servers
ATTACHMENTS_CACHE_DIR = Path("cache/attachments")
ATTACHMENTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)


def get_imap_client() -> imaplib.IMAP4_SSL:
    """Connect and authenticate to the IMAP server with SSL."""
    client = imaplib.IMAP4_SSL(settings.imap_host, settings.imap_port)
    client.login(settings.imap_user, settings.imap_password)
    return client


def decode_str(header_val: str | None) -> str:
    """Safely decode an RFC 2047 email header string."""
    if not header_val:
        return ""
    decoded_fragments = []
    try:
        fragments = email.header.decode_header(header_val)
        for fragment, encoding in fragments:
            if isinstance(fragment, bytes):
                encoding = encoding or "utf-8"
                try:
                    decoded_fragments.append(fragment.decode(encoding, errors="replace"))
                except LookupError:
                    decoded_fragments.append(fragment.decode("utf-8", errors="replace"))
            else:
                decoded_fragments.append(str(fragment))
        return "".join(decoded_fragments).strip()
    except Exception:
        return str(header_val).strip()


def html_to_plain_text(html_content: str) -> str:
    """Convert HTML email body to readable plain text."""
    try:
        soup = BeautifulSoup(html_content, "html.parser")
        # Remove script and style elements
        for element in soup(["script", "style"]):
            element.decompose()
        text = soup.get_text(separator="\n")
        # Clean multiple newlines and spaces
        cleaned = re.sub(r"[ \t]+", " ", text)
        cleaned = re.sub(r"\n\s*\n+", "\n\n", cleaned)
        return cleaned.strip()
    except Exception:
        # Fallback to regex tag stripping
        return re.sub(r"<[^>]+>", " ", html_content).strip()


@retry(
    retry=retry_if_exception_type((imaplib.IMAP4.error, OSError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def list_unread_emails(limit: int = 10) -> list[dict[str, Any]]:
    """List unread emails from the inbox with envelope metadata.
    
    Args:
        limit: Maximum number of unread emails to retrieve (default: 10).
        
    Returns:
        List of objects containing {uid, message_id, sender, subject, received_at, has_attachments}.
    """
    results: list[dict[str, Any]] = []
    client = get_imap_client()
    try:
        status, _ = client.select(settings.mail_poll_folder)
        if status != "OK":
            logger.error("Failed to select poll folder", extra={"folder": settings.mail_poll_folder})
            return []

        # Search for unseen/unread emails using IMAP UID
        status, data = client.uid("search", None, "UNSEEN")
        if status != "OK" or not data or not data[0]:
            return []

        message_uids = data[0].split()
        # Take the most recent up to limit (highest UIDs first)
        target_uids = list(reversed(message_uids))[:limit]

        for uid_bytes in target_uids:
            uid = uid_bytes.decode()
            # Fetch headers and flags by UID
            status, msg_data = client.uid("fetch", uid_bytes, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID FROM SUBJECT DATE CONTENT-TYPE)])")
            if status != "OK" or not msg_data:
                continue

            header_bytes = b""
            for part in msg_data:
                if isinstance(part, tuple):
                    header_bytes = part[1]
                    break

            msg = email.message_from_bytes(header_bytes, policy=email.policy.default)
            message_id = msg.get("Message-ID", f"<auto-{uid}@ethereal.email>").strip()
            sender = decode_str(msg.get("From", "unknown@sender.com"))
            subject = decode_str(msg.get("Subject", "(No Subject)"))
            date_str = msg.get("Date", "")
            content_type = msg.get_content_type()

            has_attachments = "multipart" in content_type.lower()

            results.append({
                "uid": uid,
                "message_id": message_id,
                "sender": sender,
                "subject": subject,
                "received_at": date_str,
                "has_attachments": has_attachments
            })

        logger.info(
            f"Listed {len(results)} unread emails from {settings.mail_poll_folder}",
            extra={"count": len(results)}
        )
        return results
    finally:
        try:
            client.close()
            client.logout()
        except Exception:
            pass


@retry(
    retry=retry_if_exception_type((imaplib.IMAP4.error, OSError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def get_email(uid: str) -> dict[str, Any]:
    """Retrieve full email content by UID, extracting text body and caching attachments for document extraction.
    
    Args:
        uid: The IMAP message UID.
        
    Returns:
        Dictionary with message_id, sender, subject, received_at, body_text (truncated to 20k chars),
        and list of attachments with metadata {filename, content_type, size}.
    """
    client = get_imap_client()
    try:
        client.select(settings.mail_poll_folder)
        status, data = client.uid("fetch", uid.encode(), "(RFC822)")
        if status != "OK" or not data:
            raise ValueError(f"Could not fetch email with UID {uid}")

        raw_email = b""
        for part in data:
            if isinstance(part, tuple):
                raw_email = part[1]
                break

        msg = email.message_from_bytes(raw_email, policy=email.policy.default)

        message_id = msg.get("Message-ID", f"<auto-{uid}@ethereal.email>").strip()
        sender = decode_str(msg.get("From", "unknown@sender.com"))
        subject = decode_str(msg.get("Subject", "(No Subject)"))
        received_at = msg.get("Date", "")

        plain_parts: list[str] = []
        html_parts: list[str] = []
        attachments: list[dict[str, Any]] = []

        # Directory to cache attachments for this specific UID
        uid_attach_dir = ATTACHMENTS_CACHE_DIR / uid
        uid_attach_dir.mkdir(parents=True, exist_ok=True)

        for part in msg.walk():
            content_disposition = str(part.get("Content-Disposition", ""))
            content_type = part.get_content_type()
            filename = part.get_filename()

            is_attachment = ("attachment" in content_disposition.lower()) or bool(filename)

            if is_attachment:
                safe_filename = filename or f"attachment_{len(attachments)+1}.bin"
                # Decode filename if encoded
                safe_filename = decode_str(safe_filename)
                payload = part.get_payload(decode=True)
                if payload:
                    attach_path = uid_attach_dir / safe_filename
                    with open(attach_path, "wb") as f:
                        f.write(payload)

                    attachments.append({
                        "filename": safe_filename,
                        "content_type": content_type,
                        "size": len(payload)
                    })
            else:
                if content_type == "text/plain":
                    try:
                        content = part.get_content()
                        if isinstance(content, str):
                            plain_parts.append(content)
                    except Exception:
                        payload = part.get_payload(decode=True)
                        if payload:
                            plain_parts.append(payload.decode("utf-8", errors="replace"))
                elif content_type == "text/html":
                    try:
                        content = part.get_content()
                        if isinstance(content, str):
                            html_parts.append(content)
                    except Exception:
                        payload = part.get_payload(decode=True)
                        if payload:
                            html_parts.append(payload.decode("utf-8", errors="replace"))

        # Determine body text
        if plain_parts:
            body_text = "\n\n".join(plain_parts)
        elif html_parts:
            body_text = html_to_plain_text("\n\n".join(html_parts))
        else:
            body_text = ""

        # Truncate to safe limit (20,000 characters)
        if len(body_text) > 20000:
            body_text = body_text[:20000] + "\n...[TRUNCATED TO 20,000 CHARS]"

        logger.info(
            "Retrieved email",
            extra={
                "message_id": message_id,
                "status": f"attachments={len(attachments)}"
            }
        )

        return {
            "uid": uid,
            "message_id": message_id,
            "sender": sender,
            "subject": subject,
            "received_at": received_at,
            "body_text": body_text,
            "attachments": attachments
        }
    finally:
        try:
            client.close()
            client.logout()
        except Exception:
            pass


@retry(
    retry=retry_if_exception_type((imaplib.IMAP4.error, OSError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=5),
    reraise=True
)
@mcp.tool()
def mark_email_processed(uid: str) -> dict[str, Any]:
    """Mark an email as processed by flagging it as Seen in the IMAP mailbox.
    
    Args:
        uid: The IMAP message UID.
        
    Returns:
        Status confirmation.
    """
    client = get_imap_client()
    try:
        client.select(settings.mail_poll_folder)
        # Add Seen flag by UID
        status, _ = client.uid("store", uid.encode(), "+FLAGS", "(\\Seen)")
        logger.info("Marked email as processed (Seen)", extra={"tool_args_summary": f"uid={uid}"})
        return {"status": "marked_seen", "uid": uid}
    finally:
        try:
            client.close()
            client.logout()
        except Exception:
            pass


if __name__ == "__main__":
    mcp.run(transport="stdio")
