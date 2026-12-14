"""Attachment extractors beyond the basics: Excel purchase orders and OCR for scanned PDFs.

Both are defensive: hard caps on rows/cells/pages, no formula evaluation or macros (openpyxl
reads cached values only, ``.xlsm`` macros are never executed), and OCR is optional - when
``pytesseract``/``pypdfium2`` or the tesseract binary are missing the caller gets a clear
``ocr_unavailable`` reason and the order goes to human review as before.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

MAX_CHARS = 20000
MAX_ROWS_PER_SHEET = 2000
MAX_SHEETS = 10
MAX_OCR_PAGES = 15


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if hasattr(v, "isoformat"):
        return v.isoformat()[:10] if getattr(v, "hour", 0) == 0 and getattr(v, "minute", 0) == 0 else v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def xlsx_to_text(path: str | Path) -> dict[str, Any]:
    """Render each non-empty sheet as pipe-delimited rows (same shape as the CSV/DOCX table output)."""
    from openpyxl import load_workbook

    wb = load_workbook(filename=str(path), read_only=True, data_only=True)
    parts: list[str] = []
    sheets = 0
    truncated = False
    try:
        for ws in wb.worksheets[:MAX_SHEETS]:
            lines: list[str] = []
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= MAX_ROWS_PER_SHEET:
                    truncated = True
                    break
                cells = [_cell(c) for c in row]
                while cells and cells[-1] == "":
                    cells.pop()
                if any(cells):
                    lines.append(" | ".join(cells))
            if lines:
                sheets += 1
                parts.append(f"### Sheet: {ws.title}\n" + "\n".join(lines))
        if len(wb.worksheets) > MAX_SHEETS:
            truncated = True
    finally:
        wb.close()
    text = "\n\n".join(parts)
    if len(text) > MAX_CHARS:
        text, truncated = text[:MAX_CHARS], True
    if truncated:
        text += "\n...[TRUNCATED]"
    return {"text": text, "sheet_count": sheets, "truncated": truncated}


def ocr_pdf(path: str | Path, lang: str = "eng") -> dict[str, Any]:
    """OCR an image-only PDF. Returns ``{"text", "pages", "mean_confidence"}`` or ``{"error": ...}``."""
    try:
        import pypdfium2 as pdfium
        import pytesseract
    except ImportError:
        return {"error": "ocr_unavailable: install pytesseract + pypdfium2 and the tesseract binary"}
    try:
        pytesseract.get_tesseract_version()
    except Exception:  # noqa: BLE001 - binary missing / not on PATH
        return {"error": "ocr_unavailable: tesseract binary not found"}

    pdf = pdfium.PdfDocument(str(path))
    texts: list[str] = []
    confs: list[float] = []
    try:
        for i in range(min(len(pdf), MAX_OCR_PAGES)):
            image = pdf[i].render(scale=300 / 72).to_pil()
            data = pytesseract.image_to_data(image, lang=lang, output_type=pytesseract.Output.DICT)
            confs += [float(c) for c in data.get("conf", []) if str(c) not in ("-1", "") and float(c) >= 0]
            texts.append(pytesseract.image_to_string(image, lang=lang).strip())
    finally:
        pdf.close()
    text = "\n\n--- Page Break ---\n\n".join(t for t in texts if t)[:MAX_CHARS]
    mean = round(sum(confs) / len(confs) / 100.0, 3) if confs else 0.0
    return {"text": text, "pages": len(texts), "mean_confidence": mean}
