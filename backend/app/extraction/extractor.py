"""Cloud-neutral DocumentExtractor interface and adapter over existing PDF/XLSX extraction."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
import io
import json
import re
from typing import Any, Callable, Dict, List, Optional, Protocol, runtime_checkable


REQUIRED_PO_FIELDS = (
    "header.po_number",
    "header.customer_name",
    "items[0].product",
    "items[0].quantity",
)

MAX_CHARS = 20_000
MAX_ROWS_PER_SHEET = 2_000
MAX_SHEETS = 10


class TransientExtractionError(RuntimeError):
    """Retryable extraction failure (provider timeout, 429/503, temporary network error)."""


class DocumentQualityError(ValueError):
    """Non-retryable document quality failure (corrupt, encrypted, unsupported format)."""


@dataclass(frozen=True)
class ExtractedField:
    field_path: str
    value: Any
    confidence: float
    page_number: int = 1
    source_snippet: str = ""


@dataclass(frozen=True)
class ExtractionResult:
    provider: str
    provider_version: str
    status: str  # EXTRACTED | NEEDS_INFORMATION | PENDING_REVIEW
    overall_confidence: float
    fields: List[ExtractedField] = field(default_factory=list)
    missing_fields: List[str] = field(default_factory=list)
    low_confidence_fields: List[str] = field(default_factory=list)
    raw_text: str = ""
    page_count: int = 1


@runtime_checkable
class DocumentExtractor(Protocol):
    def extract(
        self,
        data: bytes,
        *,
        filename: str,
        content_type: str,
        tenant_id: str,
    ) -> ExtractionResult: ...


def _evaluate_fields(
    extracted: Dict[str, ExtractedField],
    *,
    confidence_threshold: float,
    raw_text: str,
    page_count: int,
    provider: str,
    provider_version: str,
    force_review: bool = False,
) -> ExtractionResult:
    missing: List[str] = []
    low_conf: List[str] = []
    fields_list = list(extracted.values())

    for req in REQUIRED_PO_FIELDS:
        f = extracted.get(req)
        if f is None or f.value in (None, "", 0):
            missing.append(req)
        elif f.confidence < confidence_threshold:
            low_conf.append(req)

    for f in fields_list:
        if f.field_path not in low_conf and f.confidence < confidence_threshold:
            low_conf.append(f.field_path)

    overall = (
        round(sum(f.confidence for f in fields_list) / len(fields_list), 3)
        if fields_list
        else 0.0
    )

    if force_review:
        status = "PENDING_REVIEW"
    elif missing:
        status = "NEEDS_INFORMATION"
    elif low_conf:
        status = "PENDING_REVIEW"
    else:
        status = "EXTRACTED"

    return ExtractionResult(
        provider=provider,
        provider_version=provider_version,
        status=status,
        overall_confidence=overall,
        fields=fields_list,
        missing_fields=missing,
        low_confidence_fields=low_conf,
        raw_text=raw_text[:MAX_CHARS],
        page_count=max(1, page_count),
    )


def _cell_to_str(v: Any) -> str:
    if v is None:
        return ""
    if hasattr(v, "isoformat"):
        return v.isoformat()[:10] if getattr(v, "hour", 0) == 0 and getattr(v, "minute", 0) == 0 else v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


class LocalDocumentExtractor:
    """Thin adapter supporting JSON, CSV, text, XLSX (openpyxl), and PDF (pdfplumber + optional OCR)."""

    def __init__(
        self,
        *,
        confidence_threshold: float = 0.8,
        ocr_fn: Optional[Callable[[bytes], Dict[str, Any]]] = None,
    ) -> None:
        self.confidence_threshold = confidence_threshold
        self.ocr_fn = ocr_fn

    def extract(
        self,
        data: bytes,
        *,
        filename: str,
        content_type: str,
        tenant_id: str,
    ) -> ExtractionResult:
        if not data:
            raise DocumentQualityError("Empty document payload.")

        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext in ("exe", "zip", "bin"):
            raise DocumentQualityError(f"Unsupported binary document extension '.{ext}'.")

        if ext in ("xlsx", "xlsm") or "spreadsheetml" in (content_type or "").lower():
            return self._extract_xlsx(data)

        if ext == "pdf" or (content_type or "").lower() == "application/pdf" or data.startswith(b"%PDF-"):
            return self._extract_pdf(data)

        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1", errors="replace")

        if ext == "json" or content_type == "application/json":
            return self._extract_json(text)
        if ext == "csv" or content_type == "text/csv":
            return self._extract_csv(text)
        return self._extract_key_value_text(text)

    def _extract_xlsx(self, data: bytes) -> ExtractionResult:
        from openpyxl import load_workbook

        try:
            wb = load_workbook(filename=io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:
            raise DocumentQualityError(f"Corrupted or unreadable XLSX workbook: {exc}") from exc

        parts: List[str] = []
        fields: Dict[str, ExtractedField] = {}
        try:
            for sheet_idx, ws in enumerate(wb.worksheets[:MAX_SHEETS], start=1):
                sheet_lines: List[str] = []
                header_cols: Optional[List[str]] = None
                for row_idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if row_idx >= MAX_ROWS_PER_SHEET:
                        break
                    cells = [_cell_to_str(c) for c in row]
                    while cells and cells[-1] == "":
                        cells.pop()
                    if not any(cells):
                        continue
                    line = " | ".join(cells)
                    sheet_lines.append(line)

                    # Support tabular PO line headers (>=2 known header columns) before 2-column key-value fallback
                    lower_cells = [c.strip().lower().replace(" ", "_") for c in cells]
                    header_hits = sum(
                        1 for c in lower_cells if c in ("po_number", "customer_name", "customer", "product", "sku", "quantity", "qty")
                    )
                    if header_cols is None and header_hits >= 2:
                        header_cols = lower_cells
                        continue

                    # Support 2-column key-value cells (e.g. "PO Number" | "PO-100")
                    if header_cols is None and len(cells) >= 2 and cells[0] and cells[1]:
                        k = cells[0].strip().lower().replace(" ", "_")
                        if k in ("po_number", "po", "po_no") and "header.po_number" not in fields:
                            fields["header.po_number"] = ExtractedField(
                                "header.po_number", cells[1], 0.96, page_number=sheet_idx, source_snippet=line
                            )
                        elif k in ("customer", "customer_name", "client_name") and "header.customer_name" not in fields:
                            fields["header.customer_name"] = ExtractedField(
                                "header.customer_name", cells[1], 0.95, page_number=sheet_idx, source_snippet=line
                            )

                    if header_cols is not None:
                        row_map = {header_cols[i]: cells[i] for i in range(min(len(header_cols), len(cells))) if header_cols[i]}
                        if row_map.get("po_number") and "header.po_number" not in fields:
                            fields["header.po_number"] = ExtractedField(
                                "header.po_number", row_map["po_number"], 0.96, page_number=sheet_idx, source_snippet=line
                            )
                        if (row_map.get("customer_name") or row_map.get("customer")) and "header.customer_name" not in fields:
                            fields["header.customer_name"] = ExtractedField(
                                "header.customer_name",
                                row_map.get("customer_name") or row_map.get("customer"),
                                0.95,
                                page_number=sheet_idx,
                                source_snippet=line,
                            )
                        if (row_map.get("product") or row_map.get("sku")) and "items[0].product" not in fields:
                            fields["items[0].product"] = ExtractedField(
                                "items[0].product",
                                row_map.get("product") or row_map.get("sku"),
                                0.95,
                                page_number=sheet_idx,
                                source_snippet=line,
                            )
                        qty_raw = row_map.get("quantity") or row_map.get("qty")
                        if qty_raw and "items[0].quantity" not in fields:
                            try:
                                fields["items[0].quantity"] = ExtractedField(
                                    "items[0].quantity", float(qty_raw), 0.96, page_number=sheet_idx, source_snippet=line
                                )
                            except ValueError:
                                pass
                if sheet_lines:
                    parts.append(f"### Sheet: {ws.title}\n" + "\n".join(sheet_lines))
        finally:
            wb.close()

        raw_text = "\n\n".join(parts)
        return _evaluate_fields(
            fields,
            confidence_threshold=self.confidence_threshold,
            raw_text=raw_text,
            page_count=max(1, len(parts)),
            provider="local_xlsx_extractor",
            provider_version="1.0",
        )

    def _extract_pdf(self, data: bytes) -> ExtractionResult:
        import pdfplumber

        if b"/Encrypt" in data:
            raise DocumentQualityError("Password-protected PDF cannot be extracted automatically.")

        page_texts: List[tuple[int, str]] = []
        try:
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                page_count = len(pdf.pages)
                for idx, page in enumerate(pdf.pages, start=1):
                    txt = (page.extract_text() or "").strip()
                    if not txt:
                        table_chunks: List[str] = []
                        for table in page.extract_tables() or []:
                            tlines = [" | ".join(c if c else "" for c in row) for row in table if any(row)]
                            if tlines:
                                table_chunks.append("\n".join(tlines))
                        txt = "\n".join(table_chunks).strip()
                    if txt:
                        page_texts.append((idx, txt))
        except Exception as exc:
            raise DocumentQualityError(f"Corrupted or unreadable PDF document: {exc}") from exc

        if not page_texts:
            if self.ocr_fn is not None:
                ocr = self.ocr_fn(data)
                ocr_text = (ocr.get("text") or "").strip()
                if ocr_text:
                    conf = float(ocr.get("mean_confidence") or 0.75)
                    return self._extract_key_value_text(
                        ocr_text,
                        provider="local_pdf_ocr_extractor",
                        base_confidence=conf,
                        page_count=int(ocr.get("pages") or page_count or 1),
                    )
            # Image-only / scanned PDF with no OCR text -> human review without OCR retry loop
            return _evaluate_fields(
                {},
                confidence_threshold=self.confidence_threshold,
                raw_text="",
                page_count=max(1, page_count),
                provider="local_pdf_extractor",
                provider_version="1.0",
                force_review=True,
            )

        combined = "\n\n--- Page Break ---\n\n".join(t for _, t in page_texts)
        fields: Dict[str, ExtractedField] = {}
        for pno, ptxt in page_texts:
            page_fields = self._parse_key_value_lines(ptxt, page_number=pno, confidence=0.92)
            for k, v in page_fields.items():
                if k not in fields:
                    fields[k] = v

        return _evaluate_fields(
            fields,
            confidence_threshold=self.confidence_threshold,
            raw_text=combined,
            page_count=max(1, page_count),
            provider="local_pdf_extractor",
            provider_version="1.0",
        )

    def _extract_json(self, text: str) -> ExtractionResult:
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            raise DocumentQualityError(f"Corrupted JSON PO document: {exc}") from exc
        if not isinstance(obj, dict):
            raise DocumentQualityError("PO JSON payload must be an object.")

        fields: Dict[str, ExtractedField] = {}
        if obj.get("po_number"):
            fields["header.po_number"] = ExtractedField("header.po_number", str(obj["po_number"]), 0.98)
        if obj.get("customer_name"):
            fields["header.customer_name"] = ExtractedField("header.customer_name", str(obj["customer_name"]), 0.96)
        if obj.get("currency"):
            fields["header.currency"] = ExtractedField("header.currency", str(obj["currency"]), 0.95)
        items = obj.get("items") or []
        if isinstance(items, list) and items and isinstance(items[0], dict):
            it0 = items[0]
            if it0.get("product"):
                fields["items[0].product"] = ExtractedField("items[0].product", str(it0["product"]), 0.96)
            if it0.get("quantity") is not None:
                fields["items[0].quantity"] = ExtractedField("items[0].quantity", float(it0["quantity"]), 0.96)
            if it0.get("requested_date"):
                fields["items[0].requested_date"] = ExtractedField(
                    "items[0].requested_date", str(it0["requested_date"]), 0.92
                )

        return _evaluate_fields(
            fields,
            confidence_threshold=self.confidence_threshold,
            raw_text=text,
            page_count=1,
            provider="local_extractor",
            provider_version="1.0",
        )

    def _extract_csv(self, text: str) -> ExtractionResult:
        reader = csv.DictReader(io.StringIO(text))
        rows = list(reader)
        if not rows:
            raise DocumentQualityError("CSV PO document has no rows.")
        row = {str(k).strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in rows[0].items() if k}
        fields: Dict[str, ExtractedField] = {}
        if row.get("po_number"):
            fields["header.po_number"] = ExtractedField("header.po_number", row["po_number"], 0.95)
        if row.get("customer_name"):
            fields["header.customer_name"] = ExtractedField("header.customer_name", row["customer_name"], 0.93)
        if row.get("product") or row.get("sku"):
            fields["items[0].product"] = ExtractedField("items[0].product", row.get("product") or row.get("sku"), 0.94)
        if row.get("quantity"):
            try:
                fields["items[0].quantity"] = ExtractedField("items[0].quantity", float(row["quantity"]), 0.95)
            except ValueError:
                pass
        return _evaluate_fields(
            fields,
            confidence_threshold=self.confidence_threshold,
            raw_text=text,
            page_count=1,
            provider="local_extractor",
            provider_version="1.0",
        )

    @staticmethod
    def _parse_key_value_lines(
        text: str,
        *,
        page_number: int = 1,
        confidence: float = 0.9,
    ) -> Dict[str, ExtractedField]:
        fields: Dict[str, ExtractedField] = {}
        patterns = {
            "header.po_number": r"(?im)^po[_\s-]*number\s*:\s*(.+)$",
            "header.customer_name": r"(?im)^customer(?:_name)?\s*:\s*(.+)$",
            "items[0].product": r"(?im)^(?:product|sku)\s*:\s*(.+)$",
            "items[0].quantity": r"(?im)^(?:qty|quantity)\s*:\s*([0-9]+(?:\.[0-9]+)?)$",
        }
        for path, pat in patterns.items():
            m = re.search(pat, text)
            if m and m.group(1):
                val: Any = m.group(1).strip()
                if path == "items[0].quantity":
                    val = float(val)
                fields[path] = ExtractedField(
                    path, val, confidence, page_number=page_number, source_snippet=m.group(0).strip()
                )
        return fields

    def _extract_key_value_text(
        self,
        text: str,
        *,
        provider: str = "local_extractor",
        base_confidence: float = 0.9,
        page_count: Optional[int] = None,
    ) -> ExtractionResult:
        fields = self._parse_key_value_lines(text, page_number=1, confidence=base_confidence)
        return _evaluate_fields(
            fields,
            confidence_threshold=self.confidence_threshold,
            raw_text=text,
            page_count=page_count or max(1, text.count("--- Page Break ---") + 1),
            provider=provider,
            provider_version="1.0",
        )
