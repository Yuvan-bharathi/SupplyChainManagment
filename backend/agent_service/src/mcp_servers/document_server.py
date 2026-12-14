"""Document MCP Server exposing least-privilege tools for extracting text from attachments."""

import csv
import email
import email.policy
import imaplib
import io
from pathlib import Path
from typing import Any
import docx
import pdfplumber
from mcp.server.fastmcp import FastMCP
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from src.config import get_settings
from src.logging_setup import setup_logger

logger = setup_logger("document_mcp_server")
settings = get_settings()

mcp = FastMCP("document-mcp")

ATTACHMENTS_CACHE_DIR = Path("cache/attachments")
ATTACHMENTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)


def _ensure_attachment_file(uid: str, filename: str) -> Path | None:
    """Ensure the attachment exists in local cache, fetching via IMAP if not present."""
    target_path = ATTACHMENTS_CACHE_DIR / uid / filename
    if target_path.exists():
        return target_path

    # Try to fetch from IMAP
    try:
        client = imaplib.IMAP4_SSL(settings.imap_host, settings.imap_port)
        client.login(settings.imap_user, settings.imap_password)
        client.select(settings.mail_poll_folder)
        status, data = client.uid("fetch", uid.encode(), "(RFC822)")
        client.close()
        client.logout()

        if status != "OK" or not data:
            return None

        raw_bytes = b""
        for part in data:
            if isinstance(part, tuple):
                raw_bytes = part[1]
                break

        msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
        target_dir = ATTACHMENTS_CACHE_DIR / uid
        target_dir.mkdir(parents=True, exist_ok=True)

        for part in msg.walk():
            fname = part.get_filename()
            if fname and fname.strip().lower() == filename.strip().lower():
                payload = part.get_payload(decode=True)
                if payload:
                    with open(target_path, "wb") as f:
                        f.write(payload)
                    return target_path
    except Exception as e:
        logger.warning(f"Could not fetch attachment {filename} for UID {uid} from IMAP: {e}")

    return None


@mcp.tool()
def extract_attachment_text(uid: str, filename: str) -> dict[str, Any]:
    """Extract readable text from a PO attachment (PDF incl. OCR, DOCX, XLSX, TXT, CSV).
    
    Returns a structured dictionary with the extracted text. If the file is scanned,
    image-only, or unsupported, returns a clear error so the order can be routed to needs_review.
    
    Args:
        uid: The IMAP email message UID.
        filename: The filename of the attachment.
        
    Returns:
        Dictionary with filename, content_type, text (safe length), and error/status metadata.
    """
    clean_filename = filename.strip()
    file_path = _ensure_attachment_file(uid, clean_filename)

    if not file_path or not file_path.exists():
        return {
            "filename": clean_filename,
            "error": f"Attachment '{clean_filename}' could not be located or retrieved",
            "text": "",
            "is_scanned": False,
            "is_supported": False
        }

    ext = file_path.suffix.lower()

    # 1. PDF Extraction via pdfplumber
    if ext == ".pdf":
        try:
            page_texts: list[str] = []
            with pdfplumber.open(file_path) as pdf:
                page_count = len(pdf.pages)
                for page in pdf.pages:
                    # Try text extraction
                    txt = page.extract_text()
                    if txt and txt.strip():
                        page_texts.append(txt.strip())
                    else:
                        # Try table extraction
                        tables = page.extract_tables()
                        for table in tables:
                            table_lines = [
                                " | ".join([cell if cell else "" for cell in row])
                                for row in table if any(row)
                            ]
                            if table_lines:
                                page_texts.append("\n".join(table_lines))

            combined_text = "\n\n--- Page Break ---\n\n".join(page_texts).strip()

            # Scanned/image-only PDF: try OCR (optional dependency) before giving up
            if not combined_text and settings.ocr_enabled:
                from src.services.document_extract import ocr_pdf

                ocr = ocr_pdf(file_path)
                if ocr.get("text"):
                    return {
                        "filename": clean_filename,
                        "content_type": "application/pdf",
                        "page_count": page_count,
                        "text": ocr["text"],
                        "is_scanned": True,
                        "is_supported": True,
                        "extraction_method": "ocr",
                        "ocr_confidence": ocr.get("mean_confidence"),
                        "warning": "Text recovered by OCR; verify quantities, dates and part numbers.",
                    }
                logger.info(f"OCR not applied to {clean_filename}: {ocr.get('error', 'no text')}")

            # Check if scanned/empty
            if not combined_text:
                logger.warning(
                    f"PDF {clean_filename} contains no extractable text (likely scanned)",
                    extra={"tool_name": "extract_attachment_text"}
                )
                return {
                    "filename": clean_filename,
                    "content_type": "application/pdf",
                    "page_count": page_count,
                    "error": "Scanned or image-only PDF containing no machine-readable text",
                    "is_scanned": True,
                    "is_supported": True,
                    "text": ""
                }

            # Truncate text if excessively long
            if len(combined_text) > 20000:
                combined_text = combined_text[:20000] + "\n...[TRUNCATED TO 20,000 CHARS]"

            return {
                "filename": clean_filename,
                "content_type": "application/pdf",
                "page_count": page_count,
                "text": combined_text,
                "is_scanned": False,
                "is_supported": True
            }
        except Exception as e:
            return {
                "filename": clean_filename,
                "error": f"Failed to parse PDF: {str(e)}",
                "text": "",
                "is_scanned": False,
                "is_supported": True
            }

    # 2. DOCX Extraction via python-docx
    elif ext in (".docx", ".doc"):
        try:
            doc = docx.Document(file_path)
            lines: list[str] = []
            # Extract paragraphs
            for p in doc.paragraphs:
                if p.text.strip():
                    lines.append(p.text.strip())
            # Extract tables
            for table in doc.tables:
                for row in table.rows:
                    row_cells = [c.text.strip() for c in row.cells]
                    if any(row_cells):
                        lines.append(" | ".join(row_cells))

            doc_text = "\n".join(lines).strip()
            if len(doc_text) > 20000:
                doc_text = doc_text[:20000] + "\n...[TRUNCATED]"

            return {
                "filename": clean_filename,
                "content_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "text": doc_text,
                "is_scanned": False,
                "is_supported": True
            }
        except Exception as e:
            return {
                "filename": clean_filename,
                "error": f"Failed to parse DOCX document: {str(e)}",
                "text": "",
                "is_scanned": False,
                "is_supported": True
            }

    # 3. Excel purchase orders (cached values only; macros never executed)
    elif ext in (".xlsx", ".xlsm"):
        try:
            from src.services.document_extract import xlsx_to_text

            res = xlsx_to_text(file_path)
            return {
                "filename": clean_filename,
                "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "text": res["text"],
                "sheet_count": res["sheet_count"],
                "is_scanned": False,
                "is_supported": True,
            }
        except Exception as e:
            return {
                "filename": clean_filename,
                "error": f"Failed to parse Excel workbook: {str(e)}",
                "text": "",
                "is_scanned": False,
                "is_supported": True,
            }

    # 4. CSV Extraction
    elif ext == ".csv":
        try:
            csv_lines: list[str] = []
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                reader = csv.reader(f)
                for row in reader:
                    if any(row):
                        csv_lines.append(" | ".join(row))

            csv_text = "\n".join(csv_lines).strip()
            return {
                "filename": clean_filename,
                "content_type": "text/csv",
                "text": csv_text,
                "is_scanned": False,
                "is_supported": True
            }
        except Exception as e:
            return {
                "filename": clean_filename,
                "error": f"Failed to parse CSV file: {str(e)}",
                "text": "",
                "is_scanned": False,
                "is_supported": True
            }

    # 5. TXT / Log / Markdown
    elif ext in (".txt", ".log", ".md", ".json"):
        try:
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read(20000)
            return {
                "filename": clean_filename,
                "content_type": "text/plain",
                "text": txt,
                "is_scanned": False,
                "is_supported": True
            }
        except Exception as e:
            return {
                "filename": clean_filename,
                "error": f"Failed to read text file: {str(e)}",
                "text": "",
                "is_scanned": False,
                "is_supported": True
            }

    # Unsupported formats (e.g. .exe, .zip, raw binary, audio, video)
    else:
        return {
            "filename": clean_filename,
            "error": f"Unsupported attachment format '{ext}'. Only PDF, DOCX, XLSX, TXT, and CSV are supported for automated extraction.",
            "is_scanned": False,
            "is_supported": False,
            "text": ""
        }


if __name__ == "__main__":
    mcp.run(transport="stdio")
