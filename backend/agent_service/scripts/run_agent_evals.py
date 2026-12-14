"""Agent eval gate: scores deterministic agent components against golden datasets in ``evals/golden``.

Usage:
    python scripts/run_agent_evals.py                 # print report, exit 1 if any suite is below threshold
    python scripts/run_agent_evals.py --json out.json # also write a machine-readable report (CI artifact)

Add a case: append a JSON line to the matching ``evals/golden/*.jsonl`` file (each production
incident should become a golden case). Thresholds live in ``THRESHOLDS``; raising them is the
intended direction - lowering one needs a reviewer's sign-off in the PR.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

GOLDEN = ROOT / "evals" / "golden"

THRESHOLDS = {
    "change_detection": 1.0,  # false positives steal real orders: no regressions tolerated
    "supplier_parsing": 1.0,
    "customer_matching": 1.0,
    "grounding": 1.0,
}

GROUNDING_FACTS = {
    "order_id": "SO-E00042", "po_number": "PO-2026-0842", "client_name": "Acme Ltd", "company_name": "Our Co",
    "complete_delivery_date": date(2026, 12, 18), "first_delivery_date": date(2026, 12, 10),
    "requested_date": "2026-12-15", "items": [{"product": "Widget", "quantity": 500}],
}


def _load(name: str) -> list[dict[str, Any]]:
    path = GOLDEN / f"{name}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _subset_match(actual: dict[str, Any], expect: dict[str, Any]) -> list[str]:
    return [f"{k}: expected {v!r}, got {actual.get(k)!r}" for k, v in expect.items() if actual.get(k) != v]


def eval_change_detection(case: dict[str, Any]) -> list[str]:
    from src.agents.order_changes.detector import detect_change_intent

    i = detect_change_intent(case["subject"], case["body"])
    actual = {"is_change": i.is_change, "change_type": i.change_type}
    expect = dict(case["expect"])
    if not expect.get("is_change"):
        expect.pop("change_type", None)
    return _subset_match(actual, expect)


def eval_supplier_parsing(case: dict[str, Any]) -> list[str]:
    from src.agents.suppliers.agent import _fallback

    u = _fallback(case["subject"], case["body"])
    return _subset_match(u.model_dump(), case["expect"])


_MASTER: list[dict[str, Any]] | None = None


def eval_customer_matching(case: dict[str, Any]) -> list[str]:
    global _MASTER
    from src.config import get_settings
    from src.services.customer_intake import match_customer

    if _MASTER is None:
        _MASTER = json.loads((GOLDEN / "customers_master.json").read_text(encoding="utf-8"))
    m = match_customer(case["client_name"], _MASTER, get_settings().customer_match_threshold)
    return _subset_match(m, case["expect"])


def eval_grounding(case: dict[str, Any]) -> list[str]:
    from src.agents.communications.grounding import check_grounding

    problems = check_grounding(case["text"], GROUNDING_FACTS)
    grounded = not problems
    return [] if grounded == case["expect"]["grounded"] else [f"grounded={grounded} problems={problems}"]


SUITES: dict[str, Callable[[dict[str, Any]], list[str]]] = {
    "change_detection": eval_change_detection,
    "supplier_parsing": eval_supplier_parsing,
    "customer_matching": eval_customer_matching,
    "grounding": eval_grounding,
}


def run(suites: list[str] | None = None) -> dict[str, Any]:
    report: dict[str, Any] = {"suites": {}, "passed": True}
    for name, fn in SUITES.items():
        if suites and name not in suites:
            continue
        cases = _load(name)
        failures = []
        for c in cases:
            try:
                errs = fn(c)
            except Exception as exc:  # noqa: BLE001 - an exception is a failed case, not a crashed gate
                errs = [f"exception: {type(exc).__name__}: {exc}"]
            if errs:
                failures.append({"id": c["id"], "errors": errs})
        score = (len(cases) - len(failures)) / len(cases) if cases else 1.0
        ok = score >= THRESHOLDS[name]
        report["suites"][name] = {"cases": len(cases), "score": round(score, 4), "threshold": THRESHOLDS[name],
                                  "passed": ok, "failures": failures}
        report["passed"] &= ok
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--suite", action="append", choices=sorted(SUITES), help="Run only these suites")
    ap.add_argument("--json", type=Path, help="Write the full report to this path")
    args = ap.parse_args()
    report = run(args.suite)
    for name, r in report["suites"].items():
        mark = "PASS" if r["passed"] else "FAIL"
        print(f"[{mark}] {name:<18} {r['score']:.0%} of {r['cases']} (threshold {r['threshold']:.0%})")
        for f in r["failures"]:
            print(f"        - {f['id']}: {'; '.join(f['errors'])}")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
