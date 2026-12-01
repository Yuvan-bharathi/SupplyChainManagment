from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import Dict, List


CsvRow = Dict[str, str]


@dataclass(frozen=True)
class ParsedCsv:
    """Parsed CSV table columns and normalized string-valued rows."""

    columns: List[str]
    rows: List[CsvRow]


def parse_csv_text(raw: str) -> ParsedCsv:
    """Parse RFC 4180 CSV text using Python's csv.DictReader, preserving string values."""
    cleaned = raw.lstrip("\ufeff")
    if not cleaned.strip():
        return ParsedCsv(columns=[], rows=[])

    reader = csv.DictReader(io.StringIO(cleaned))
    if not reader.fieldnames:
        return ParsedCsv(columns=[], rows=[])

    columns = [col.strip() for col in reader.fieldnames]
    rows: List[CsvRow] = []
    for raw_row in reader:
        # Skip completely empty trailing lines if any
        if not any(v is not None and v != "" for v in raw_row.values()):
            continue
        row: CsvRow = {}
        for idx, field in enumerate(reader.fieldnames):
            col_name = columns[idx]
            val = raw_row.get(field)
            row[col_name] = "" if val is None else str(val)
        rows.append(row)

    return ParsedCsv(columns=columns, rows=rows)
