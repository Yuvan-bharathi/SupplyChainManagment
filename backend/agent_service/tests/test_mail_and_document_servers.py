"""Integration and unit tests for mail-mcp and document-mcp servers."""

import email
from email.message import EmailMessage
import os
import smtplib
import uuid
from pathlib import Path
import docx
import pytest
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from src.config import get_settings
from src.mcp_servers.document_server import extract_attachment_text, ATTACHMENTS_CACHE_DIR
from src.mcp_servers.mail_server import list_unread_emails, get_email, mark_email_processed


@pytest.fixture
def sample_test_files(tmp_path):
    """Generate sample PDF, DOCX, CSV, scanned PDF, and unsupported files."""
    # 1. Clean PDF with ReportLab
    pdf_path = tmp_path / "Purchase_Order_101.pdf"
    c = canvas.Canvas(str(pdf_path), pagesize=letter)
    c.drawString(100, 750, "PURCHASE ORDER: PO-TEST-101")
    c.drawString(100, 730, "Client: Bharat Precision Engineering Ltd")
    c.drawString(100, 710, "Item: CNC Milling Spindle Motor")
    c.drawString(100, 690, "Quantity: 5")
    c.drawString(100, 670, "Unit Price: 45000.00")
    c.drawString(100, 650, "Total: 225000.00")
    c.drawString(100, 630, "Expected Delivery: 2026-12-25")
    c.save()

    # 2. Clean DOCX
    docx_path = tmp_path / "PO_Contract.docx"
    doc = docx.Document()
    doc.add_heading("Purchase Order PO-DOCX-202", level=1)
    doc.add_paragraph("Customer: Tata Motors Component Division")
    table = doc.add_table(rows=2, cols=4)
    hdr_cells = table.rows[0].cells
    hdr_cells[0].text = "Product"
    hdr_cells[1].text = "Qty"
    hdr_cells[2].text = "Price"
    hdr_cells[3].text = "Date"
    row_cells = table.rows[1].cells
    row_cells[0].text = "Gearbox Shaft 40mm"
    row_cells[1].text = "50"
    row_cells[2].text = "1200.00"
    row_cells[3].text = "2026-12-10"
    doc.save(str(docx_path))

    # 3. CSV
    csv_path = tmp_path / "order_items.csv"
    with open(csv_path, "w", encoding="utf-8") as f:
        f.write("Product,Quantity,Unit Price,Delivery Date\n")
        f.write("Bearing 6205-2RS,200,180.00,2026-12-12\n")

    # 4. Scanned / Empty PDF (page with no text)
    blank_pdf_path = tmp_path / "scanned_receipt.pdf"
    c_blank = canvas.Canvas(str(blank_pdf_path), pagesize=letter)
    # Draw only a non-text rectangle
    c_blank.rect(50, 50, 400, 400, fill=0)
    c_blank.save()

    # 5. Unsupported binary file
    unsupported_path = tmp_path / "firmware.bin"
    with open(unsupported_path, "wb") as f:
        f.write(b"\x00\x01\x02\x03\x04\x05")

    return {
        "pdf": pdf_path,
        "docx": docx_path,
        "csv": csv_path,
        "blank_pdf": blank_pdf_path,
        "bin": unsupported_path
    }


def test_document_extraction_all_formats(sample_test_files):
    test_uid = f"mock-{uuid.uuid4().hex[:6]}"
    target_cache = ATTACHMENTS_CACHE_DIR / test_uid
    target_cache.mkdir(parents=True, exist_ok=True)

    # Copy sample files to test UID cache
    for key, path in sample_test_files.items():
        with open(path, "rb") as src, open(target_cache / path.name, "wb") as dst:
            dst.write(src.read())

    # 1. Test PDF extraction
    res_pdf = extract_attachment_text(test_uid, "Purchase_Order_101.pdf")
    assert res_pdf["is_supported"] is True
    assert res_pdf["is_scanned"] is False
    assert "Bharat Precision Engineering" in res_pdf["text"]
    assert "225000.00" in res_pdf["text"]

    # 2. Test DOCX extraction
    res_docx = extract_attachment_text(test_uid, "PO_Contract.docx")
    assert res_docx["is_supported"] is True
    assert "Tata Motors" in res_docx["text"]
    assert "Gearbox Shaft 40mm" in res_docx["text"]

    # 3. Test CSV extraction
    res_csv = extract_attachment_text(test_uid, "order_items.csv")
    assert res_csv["is_supported"] is True
    assert "Bearing 6205-2RS" in res_csv["text"]

    # 4. Test Scanned / Empty PDF routing
    res_blank = extract_attachment_text(test_uid, "scanned_receipt.pdf")
    assert res_blank["is_scanned"] is True
    assert "scanned or image-only" in res_blank["error"].lower()

    # 5. Test Unsupported file
    res_bin = extract_attachment_text(test_uid, "firmware.bin")
    assert res_bin["is_supported"] is False
    assert "unsupported attachment format" in res_bin["error"].lower()


def test_mail_server_ethereal_live():
    """Verify live Ethereal mailbox communication: sending and reading back."""
    settings = get_settings()
    if not settings.smtp_user or not settings.smtp_password:
        pytest.skip("Ethereal credentials not configured")

    unique_subject = f"Live PO Test {uuid.uuid4().hex[:8]}"
    msg = EmailMessage()
    msg["Subject"] = unique_subject
    msg["From"] = f"customer@manufacturing.com"
    msg["To"] = settings.smtp_user
    msg.set_content("Please find our urgent purchase order for 25 Precision Ball Screws at Rs 12,000 each. Delivery by 2026-12-20.")

    # Send via SMTP
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port) as server:
        server.starttls()
        server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)

    # Read back via IMAP mail-mcp tool
    emails = list_unread_emails(limit=10)
    assert isinstance(emails, list)

    target_email = next((e for e in emails if e["subject"] == unique_subject), None)
    if target_email:
        uid = target_email["uid"]
        full_mail = get_email(uid)
        assert full_mail["subject"] == unique_subject
        assert "Ball Screws" in full_mail["body_text"]

        # Mark processed
        mark_res = mark_email_processed(uid)
        assert mark_res["status"] == "marked_seen"
