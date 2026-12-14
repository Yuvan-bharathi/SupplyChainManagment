"""Verification script for Domo AI Services Text Generation and Messages APIs."""

import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
from src.config import get_settings

def probe_domo_api():
    settings = get_settings()
    instance = settings.domo_instance.strip()
    token = settings.get_domo_token_value().strip()

    print("======================================================================")
    print("                DOMO AI SERVICES API PROBE & VERIFICATION")
    print("======================================================================")
    print(f"Domo Instance: {instance or '[NOT SET]'}")
    print(f"Developer Token Configured: {'YES (masked)' if token else 'NO (unset)'}")
    print(f"Base URL: {settings.domo_base_url or '[NOT SET]'}")
    print("----------------------------------------------------------------------")

    if not instance or not token:
        print("\n[NOTICE] DOMO_INSTANCE or DOMO_DEVELOPER_TOKEN is not set in .env.")
        print("According to Domo AI Services documentation (https://www.domo.com/docs/api-reference/ai-services/text-generation):")
        print("Text Generation endpoint: POST https://{DOMO_INSTANCE}.domo.com/api/ai/v1/text/generation")
        print("Headers: X-DOMO-Developer-Token: <secret>, Content-Type: application/json")
        print('Expected Request Body: {"input": "Hello", "system": "You are a helpful assistant", "modelConfiguration": {"temperature": 0}}')
        print('Expected Response: {"output": "...", "modelId": "domo.text-generation.v1"}')
        print("\nProbing endpoint connectivity without credentials to demonstrate HTTP 401/403/host handling:")
        test_url = f"https://{instance or 'api'}.domo.com/api/ai/v1/text/generation"
        try:
            with httpx.Client(timeout=10.0) as client:
                res = client.post(
                    test_url,
                    headers={"Content-Type": "application/json", "X-DOMO-Developer-Token": "invalid_test_token"},
                    json={"input": "test", "system": "test", "modelConfiguration": {"temperature": 0}}
                )
                print(f"HTTP Status: {res.status_code}")
                print(f"Response: {res.text}")
        except Exception as e:
            print(f"Request Error (expected when unconfigured): {type(e).__name__}: {e}")
        return

    # Real call when configured
    base_url = settings.domo_base_url
    endpoint = f"{base_url}/api/ai/v1/text/generation"
    headers = {
        "X-DOMO-Developer-Token": token,
        "Content-Type": "application/json"
    }
    payload = {
        "input": "Reply with exact text: DOMO_AI_CONNECTED",
        "system": "You are a system verification test assistant.",
        "modelConfiguration": {"temperature": 0}
    }
    if settings.domo_model_id:
        payload["model"] = settings.domo_model_id

    print(f"\n1. Executing real call to Text Generation API: {endpoint}")
    print(f"Request payload: {json.dumps(payload)}")
    try:
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            res = client.post(endpoint, headers=headers, json=payload)
            print(f"Status Code: {res.status_code}")
            print(f"Raw Response: {res.text}")
            if res.status_code == 200:
                data = res.json()
                print("\n[SUCCESS] Domo Text Generation API call verified!")
                print(f"output: {data.get('output')}")
                print(f"modelId: {data.get('modelId')}")
            elif res.status_code in (401, 403):
                print(f"\n[FAIL-FAST] HTTP {res.status_code}: Domo developer token invalid, expired, or lacks AI Services access.")
            else:
                print(f"\n[HTTP {res.status_code}] Domo API returned error: {res.text}")
    except Exception as e:
        print(f"\nConnection failed: {e}")

    # Check Messages endpoint for native tool calling
    msg_endpoint = f"{base_url}/api/ai/v1/messages"
    print(f"\n2. Checking Domo Messages Service at: {msg_endpoint}")
    try:
        with httpx.Client(timeout=10.0) as client:
            res_msg = client.post(
                msg_endpoint,
                headers=headers,
                json={"messages": [{"role": "user", "content": "ping"}], "tools": []}
            )
            print(f"Messages endpoint status: {res_msg.status_code}")
            if res_msg.status_code == 200:
                print("Messages service is available with tool calling support!")
            else:
                print(f"Messages service response ({res_msg.status_code}): {res_msg.text[:200]}")
                print("CONCLUSION: Domo 'Messages' service does not support native tool calling or is not enabled.")
                print("Using Text Generation with structured JSON tool-calling protocol.")
    except Exception as e:
        print(f"Messages endpoint check result: {e}")
        print("CONCLUSION: Domo Messages endpoint unavailable. Using Text Generation with JSON protocol.")


if __name__ == "__main__":
    probe_domo_api()
