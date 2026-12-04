"""Probe whether the configured Domo AI endpoint supports native tool (function) calling.

Sends ONE synthetic request (no business data) with a harmless ``get_unit_conversion`` tool and
reports what came back. Uses DOMO_INSTANCE / DOMO_DEVELOPER_TOKEN / DOMO_MODEL_ID from .env.

    python scripts/probe_domo_tool_calling.py            # text/generation endpoint
    python scripts/probe_domo_tool_calling.py --path /api/ai/v1/text/chat   # try another endpoint

Exit codes: 0 = SUPPORTED (set DOMO_NATIVE_TOOLS=true), 2 = NOT SUPPORTED (keep it false), 1 = error.
The raw response is printed (keys + a truncated body) so it can be shared with Domo support.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

TOOL = {
    "name": "get_unit_conversion",
    "description": "Convert a quantity between units of measure.",
    "parameters": {
        "type": "object",
        "properties": {"quantity": {"type": "number"}, "from_unit": {"type": "string"}, "to_unit": {"type": "string"}},
        "required": ["quantity", "from_unit", "to_unit"],
    },
}


def main() -> int:
    import httpx

    from src.agent.domo_llm import extract_native_tool_calls, to_native_tool_specs
    from src.config import get_settings

    ap = argparse.ArgumentParser()
    ap.add_argument("--path", default="/api/ai/v1/text/generation")
    args = ap.parse_args()
    s = get_settings()
    token = s.get_domo_token_value()
    if not s.domo_instance or not token:
        print("DOMO_INSTANCE / DOMO_DEVELOPER_TOKEN not configured.")
        return 1
    payload = {
        "input": "How many grams are 2.5 kilograms? Use the available tool.",
        "system": "Use the provided tool to answer.",
        "tools": to_native_tool_specs([TOOL]),
    }
    if s.domo_model_id:
        payload["model"] = s.domo_model_id
    url = s.domo_base_url + args.path
    try:
        res = httpx.post(url, headers={"X-DOMO-Developer-Token": token, "Content-Type": "application/json"},
                         json=payload, timeout=60)
    except httpx.HTTPError as exc:
        print(f"Request failed: {type(exc).__name__}: {exc}")
        return 1
    print(f"POST {args.path} -> HTTP {res.status_code}")
    try:
        body = res.json()
    except ValueError:
        print(res.text[:1000])
        return 1
    print("Response keys:", sorted(body) if isinstance(body, dict) else type(body).__name__)
    print(json.dumps(body, indent=2)[:2000])
    calls = extract_native_tool_calls(body) if isinstance(body, dict) else []
    if res.is_success and calls:
        print(f"\nSUPPORTED: native tool call(s) returned: {calls}\nSet DOMO_NATIVE_TOOLS=true.")
        return 0
    print("\nNOT SUPPORTED on this endpoint/model (no native tool calls in the response). Keep DOMO_NATIVE_TOOLS=false;"
          " the JSON-in-text protocol remains in use.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
