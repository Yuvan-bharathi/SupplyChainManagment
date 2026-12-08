from __future__ import annotations

import io
from openpyxl import Workbook
import pytest

from app.extraction import (
    DocumentQualityError,
    ExtractionJobMessage,
    InMemoryExtractionStateStore,
    LocalDocumentExtractor,
    PoExtractionWorker,
)
from app.storage import InMemoryDocumentStorage


def _make_xlsx_bytes(rows: list[list[object]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "PO"
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _make_minimal_text_pdf(lines: list[str]) -> bytes:
    """Builds a valid single-page text PDF parseable by pdfplumber without external binaries."""
    escaped = []
    for i, line in enumerate(lines):
        safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        dy = "0" if i == 0 else "-16"
        escaped.append(f"0 {dy} Td ({safe}) Tj")
    stream = ("BT /F1 12 Tf 50 750 Td " + " ".join(escaped) + " ET").encode("latin-1")

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin-1") + stream + b"\nendstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    return bytes(out)


def test_xlsx_po_extraction_full_partial_and_corrupt() -> None:
    ext = LocalDocumentExtractor(confidence_threshold=0.8)

    full_xlsx = _make_xlsx_bytes([
        ["po_number", "customer_name", "product", "quantity"],
        ["PO-XLSX-101", "Apex Manufacturing", "PRD-001", 40],
    ])
    res = ext.extract(
        full_xlsx,
        filename="po_101.xlsx",
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        tenant_id="T001",
    )
    assert res.status == "EXTRACTED"
    assert res.missing_fields == []
    assert any(f.field_path == "header.po_number" and f.value == "PO-XLSX-101" for f in res.fields)
    assert any(f.field_path == "items[0].quantity" and f.value == 40.0 for f in res.fields)

    # Partial XLSX preserves extracted fields and marks missing fields
    partial_xlsx = _make_xlsx_bytes([
        ["PO Number", "PO-XLSX-102"],
        ["Customer", "Apex Manufacturing"],
    ])
    res_part = ext.extract(partial_xlsx, filename="partial.xlsx", content_type="application/octet-stream", tenant_id="T001")
    assert res_part.status == "NEEDS_INFORMATION"
    assert set(res_part.missing_fields) == {"items[0].product", "items[0].quantity"}

    with pytest.raises(DocumentQualityError):
        ext.extract(b"not-a-valid-xlsx", filename="corrupt.xlsx", content_type="application/octet-stream", tenant_id="T001")


def test_pdf_po_extraction_text_encrypted_scanned_and_worker_integration() -> None:
    ext = LocalDocumentExtractor(confidence_threshold=0.8)

    pdf_bytes = _make_minimal_text_pdf([
        "PO_NUMBER: PO-PDF-900",
        "CUSTOMER: Global Motors",
        "PRODUCT: Steel Shaft",
        "QUANTITY: 15",
    ])
    res_pdf = ext.extract(pdf_bytes, filename="po_900.pdf", content_type="application/pdf", tenant_id="T001")
    assert res_pdf.status == "EXTRACTED"
    assert res_pdf.page_count == 1
    assert any(f.field_path == "header.po_number" and f.value == "PO-PDF-900" and f.page_number == 1 for f in res_pdf.fields)

    # Encrypted PDF raises non-retryable DocumentQualityError
    with pytest.raises(DocumentQualityError):
        ext.extract(b"%PDF-1.4\n/Encrypt\n%%EOF", filename="locked.pdf", content_type="application/pdf", tenant_id="T001")

    # Empty / scanned PDF without OCR text routes cleanly to PENDING_REVIEW
    empty_pdf = _make_minimal_text_pdf([])
    res_scan = ext.extract(empty_pdf, filename="scan.pdf", content_type="application/pdf", tenant_id="T001")
    assert res_scan.status == "PENDING_REVIEW"

    # End-to-end with PoExtractionWorker + InMemoryDocumentStorage
    storage = InMemoryDocumentStorage()
    worker = PoExtractionWorker(
        storage=storage,
        extractor=ext,
        state_store=InMemoryExtractionStateStore(),
    )
    meta = storage.put("T001", "DOC-PDF-900", "po_900.pdf", pdf_bytes, "application/pdf")
    outcome = worker.process_message(
        ExtractionJobMessage(
            document_id="DOC-PDF-900",
            tenant_id="T001",
            plant_id="P01",
            object_key=meta.object_key,
            sha256=meta.sha256,
        )
    )
    assert outcome.status == "EXTRACTED"
    assert outcome.ack is True
