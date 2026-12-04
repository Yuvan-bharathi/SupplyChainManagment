"""Execute each of the 15 E2E scenarios (+ zero-residue check) as a separate pytest invocation and print timings."""

from __future__ import annotations

import json
import subprocess
import sys
import time

TESTS = [
    "test_e2e_scenario_01_s1_free_fg_only",
    "test_e2e_scenario_02_mixed_s1_and_s3_split",
    "test_e2e_scenario_03_s3_only_planning",
    "test_e2e_scenario_04_s5_rfq_provisional",
    "test_e2e_scenario_05_s5_tight_request_material_late",
    "test_e2e_scenario_06_capacity_insufficient_single_order",
    "test_e2e_scenario_07_second_order_sees_first_tentative_load",
    "test_e2e_scenario_08_rfq_no_supplier_and_overbuy_moq",
    "test_e2e_scenario_09_rfq_multi_material_latest_arrival_wins",
    "test_e2e_scenario_10_s2_approved_reallocation_and_donor_rerun",
    "test_e2e_scenario_11_missing_destination_fallback",
    "test_e2e_scenario_12_agent_failure_and_idempotent_retry",
    "test_e2e_scenario_13_proposal_rejected_supersedes_and_reruns",
    "test_e2e_scenario_14_prompt_injection_ignored",
    "test_e2e_scenario_15_thin_history_confidence_and_basis",
    "test_zz_test_zero_residue_invariant",
]


def main() -> int:
    results = []
    any_fail = False
    for idx, tname in enumerate(TESTS, 1):
        t0 = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "tests/test_downstream_e2e_15.py", "-k", tname, "-v", "--tb=short"],
            capture_output=True,
            text=True,
        )
        dur = round(time.perf_counter() - t0, 2)
        status = "PASS" if proc.returncode == 0 else "FAIL"
        if proc.returncode != 0:
            any_fail = True
        print(f"[{idx:02d}/{len(TESTS)}] {status:4s} {dur:6.2f}s | {tname}", flush=True)
        if proc.returncode != 0:
            print(proc.stdout[-1200:], flush=True)
            print(proc.stderr[-600:], flush=True)
        results.append({"index": idx, "test": tname, "status": status, "duration_s": dur, "returncode": proc.returncode})

    print("\n=== JSON SUMMARY ===")
    print(json.dumps(results, indent=2))
    return 1 if any_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
