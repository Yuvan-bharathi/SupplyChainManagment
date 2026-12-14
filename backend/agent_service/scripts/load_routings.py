"""Load the product routing master (CSV or XLSX) into scm.product_routings.

    python scripts/load_routings.py routings.xlsx                 # validate only, print a report (default)
    ADMIN_DATABASE_URL=... python scripts/load_routings.py routings.xlsx --apply --by "Your Name"

One row per operation. Columns (header names are case/space-insensitive; aliases in COLUMN_ALIASES):

    product_id      required  must exist in scm.products
    plant_id        required  e.g. P01
    seq             required  1, 2, 3 ... operation order within the product
    work_center_id  required  must exist in scm.work_centers for that plant
    load_factor     optional  capacity units used per product unit on that work center (default 1)
    units_per_day   optional  alternative to load_factor: product units the work center makes per day;
                              load_factor = work center daily_capacity / units_per_day
    lag_days        optional  working days before the next operation may use this output (default 0)
    operation_name  optional  e.g. "SMT", "Assembly", "Test & Pack"

--apply replaces the routing of every (product, plant) present in the file in one transaction;
products not in the file are untouched. Template: docs/templates/routing_template.csv
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

COLUMN_ALIASES = {
    "product_id": {"product_id", "product", "productid", "item", "item_id", "sku_id"},
    "plant_id": {"plant_id", "plant", "plantid", "site"},
    "seq": {"seq", "sequence", "step", "operation_no", "op_no", "op_seq", "operation_sequence"},
    "work_center_id": {"work_center_id", "work_center", "workcenter", "wc", "wc_id", "workcentre", "work_centre"},
    "load_factor": {"load_factor", "capacity_per_unit", "load"},
    "units_per_day": {"units_per_day", "rate_per_day", "output_per_day", "daily_rate", "run_rate_per_day"},
    "lag_days": {"lag_days", "lag", "transfer_days", "queue_days", "wait_days"},
    "operation_name": {"operation_name", "operation", "op_name", "description"},
}
REQUIRED = ("product_id", "plant_id", "seq", "work_center_id")


@dataclass
class RoutingRow:
    line: int
    product_id: str
    plant_id: str
    seq: int
    work_center_id: str
    load_factor: float | None
    units_per_day: float | None
    lag_days: int
    operation_name: str | None


def _norm(h: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(h or "").strip().lower()).strip("_")


def map_headers(headers: list[Any]) -> tuple[dict[str, int], list[str]]:
    mapping: dict[str, int] = {}
    for i, h in enumerate(headers):
        n = _norm(h)
        for canon, aliases in COLUMN_ALIASES.items():
            if n in aliases and canon not in mapping:
                mapping[canon] = i
    missing = [c for c in REQUIRED if c not in mapping]
    return mapping, missing


def read_table(path: Path) -> list[list[Any]]:
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            return [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
        finally:
            wb.close()
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [row for row in csv.reader(f)]


def _num(v: Any) -> float | None:
    if v in (None, ""):
        return None
    return float(str(v).replace(",", "").strip())


def parse_rows(table: list[list[Any]]) -> tuple[list[RoutingRow], list[str]]:
    """Parse + structurally validate. Returns rows and human-readable errors (with file line numbers)."""
    if not table:
        return [], ["File is empty."]
    mapping, missing = map_headers(table[0])
    if missing:
        return [], [f"Missing required column(s): {', '.join(missing)} (found headers: {table[0]})"]
    rows: list[RoutingRow] = []
    errors: list[str] = []

    def cell(r: list[Any], key: str) -> Any:
        i = mapping.get(key)
        return r[i] if i is not None and i < len(r) else None

    for ln, r in enumerate(table[1:], start=2):
        if not any(str(c or "").strip() for c in r):
            continue
        try:
            pid, plant, wc = (str(cell(r, k) or "").strip() for k in ("product_id", "plant_id", "work_center_id"))
            if not (pid and plant and wc):
                raise ValueError("product_id, plant_id and work_center_id are required")
            seq = int(float(str(cell(r, "seq")).strip()))
            if seq <= 0:
                raise ValueError("seq must be >= 1")
            lf, upd = _num(cell(r, "load_factor")), _num(cell(r, "units_per_day"))
            if lf is not None and lf <= 0:
                raise ValueError("load_factor must be > 0")
            if upd is not None and upd <= 0:
                raise ValueError("units_per_day must be > 0")
            lag = int(_num(cell(r, "lag_days")) or 0)
            if not 0 <= lag <= 60:
                raise ValueError("lag_days must be 0..60")
            op = str(cell(r, "operation_name") or "").strip() or None
            rows.append(RoutingRow(ln, pid.upper(), plant.upper(), seq, wc.upper(), lf, upd, lag, op))
        except (ValueError, TypeError) as exc:
            errors.append(f"line {ln}: {exc}")
    seen: dict[tuple[str, str, int], int] = {}
    for row in rows:
        key = (row.product_id, row.plant_id, row.seq)
        if key in seen:
            errors.append(f"line {row.line}: duplicate seq {row.seq} for {row.product_id}/{row.plant_id} (also line {seen[key]})")
        seen[key] = row.line
    return rows, errors


def resolve_load_factors(rows: list[RoutingRow], wc_capacity: dict[tuple[str, str], float]) -> list[str]:
    """Fill load_factor from units_per_day; validate work centers exist for the plant."""
    errors = []
    for row in rows:
        cap = wc_capacity.get((row.plant_id, row.work_center_id))
        if cap is None:
            errors.append(f"line {row.line}: work center {row.work_center_id} not found in plant {row.plant_id}")
            continue
        if row.load_factor is None:
            if row.units_per_day is not None:
                if cap <= 0:
                    errors.append(f"line {row.line}: {row.work_center_id} has no daily_capacity to convert units_per_day")
                    continue
                row.load_factor = round(cap / row.units_per_day, 4)
            else:
                row.load_factor = 1.0
    return errors


def _load_dotenv() -> None:
    """Let ADMIN_DATABASE_URL live in the git-ignored .env instead of the shell history."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("file", type=Path)
    ap.add_argument("--apply", action="store_true", help="Write to scm.product_routings (needs ADMIN_DATABASE_URL)")
    ap.add_argument("--by", default="routing_loader", help="Name recorded as loaded_by")
    args = ap.parse_args()

    import psycopg

    _load_dotenv()
    rows, errors = parse_rows(read_table(args.file))
    from src.config import get_settings

    url = (os.getenv("ADMIN_DATABASE_URL") or "").strip() if args.apply else (
        (os.getenv("ADMIN_DATABASE_URL") or get_settings().inventory_database_url or "").strip())
    if not url:
        print("ADMIN_DATABASE_URL is required with --apply.")
        return 1
    with psycopg.connect(url, connect_timeout=15) as conn, conn.cursor() as cur:
        cur.execute("SELECT plant_id, work_center_id, COALESCE(daily_capacity,0)::float FROM scm.work_centers;")
        wc_capacity = {(str(p).upper(), str(w).upper()): c for p, w, c in cur.fetchall()}
        cur.execute("SELECT UPPER(product_id) FROM scm.products;")
        products = {r[0] for r in cur.fetchall()}
        errors += [f"line {r.line}: product {r.product_id} not found in scm.products" for r in rows if r.product_id not in products]
        errors += resolve_load_factors(rows, wc_capacity)
        groups = sorted({(r.product_id, r.plant_id) for r in rows})
        print(f"Parsed {len(rows)} operation(s) for {len(groups)} product/plant routing(s).")
        if errors:
            print(f"{len(errors)} error(s); nothing written:")
            for e in errors[:200]:
                print("  -", e)
            return 1
        for pid, plant in groups[:10]:
            ops = sorted((r for r in rows if (r.product_id, r.plant_id) == (pid, plant)), key=lambda r: r.seq)
            print(f"  {pid}/{plant}: " + " -> ".join(f"{r.seq}:{r.work_center_id} x{r.load_factor:g} lag{r.lag_days}" for r in ops))
        if not args.apply:
            print("Validation passed. Re-run with --apply to load.")
            return 0
        with conn.transaction():
            for pid, plant in groups:
                cur.execute("DELETE FROM scm.product_routings WHERE product_id = %s AND plant_id = %s;", (pid, plant))
            cur.executemany(
                "INSERT INTO scm.product_routings (product_id, plant_id, seq, work_center_id, load_factor, lag_days, "
                "operation_name, source, loaded_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s);",
                [(r.product_id, r.plant_id, r.seq, r.work_center_id, r.load_factor, r.lag_days, r.operation_name,
                  args.file.name, args.by) for r in rows],
            )
        print(f"Loaded {len(rows)} operation(s) for {len(groups)} routing(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
