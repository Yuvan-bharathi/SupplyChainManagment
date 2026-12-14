"""Unit and integration tests for DomoChatModel with mocked and live HTTP layers."""

import json
import os
from unittest.mock import MagicMock, patch
import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from pydantic import SecretStr

from src.agent.domo_llm import DomoChatModel, extract_first_json_object


def test_extract_first_json_object():
    # Direct JSON
    assert extract_first_json_object('{"key": "value"}') == '{"key": "value"}'

    # Fenced JSON
    fenced = '```json\n{"action": "test_tool", "action_input": {"a": 1}}\n```'
    assert json.loads(extract_first_json_object(fenced)) == {"action": "test_tool", "action_input": {"a": 1}}

    # Surrounding commentary
    commentary = 'Here is the JSON:\n{"thought": "ok", "final_answer": "done"}\nHope this helps!'
    assert json.loads(extract_first_json_object(commentary)) == {"thought": "ok", "final_answer": "done"}


def test_domo_chat_model_valid_action():
    model = DomoChatModel(
        domo_instance="testinstance",
        domo_developer_token=SecretStr("mock_secret_token"),
        bound_tools=[{"name": "find_existing_order", "description": "find orders", "parameters": {}}]
    )

    mock_resp = httpx.Response(
        status_code=200,
        json={"output": json.dumps({
            "thought": "Searching for prior orders",
            "action": "find_existing_order",
            "action_input": {"client_name": "Bharat Precision", "po_number": "PO-001"}
        }), "modelId": "domo-v1"},
        request=httpx.Request("POST", "https://testinstance.domo.com/api/ai/v1/text/generation")
    )

    with patch("httpx.Client.post", return_value=mock_resp):
        res = model.invoke([HumanMessage(content="Check if PO exists")])
        assert isinstance(res, AIMessage)
        assert len(res.tool_calls) == 1
        tc = res.tool_calls[0]
        assert tc["name"] == "find_existing_order"
        assert tc["args"]["client_name"] == "Bharat Precision"
        assert tc["args"]["po_number"] == "PO-001"


def test_domo_chat_model_final_answer():
    model = DomoChatModel(
        domo_instance="testinstance",
        domo_developer_token=SecretStr("mock_secret_token")
    )

    mock_resp = httpx.Response(
        status_code=200,
        json={"output": json.dumps({
            "thought": "Order extracted and stored atomically",
            "final_answer": "Order PO-2026-001 processed successfully with ID 10."
        }), "modelId": "domo-v1"},
        request=httpx.Request("POST", "https://testinstance.domo.com/api/ai/v1/text/generation")
    )

    with patch("httpx.Client.post", return_value=mock_resp):
        res = model.invoke([HumanMessage(content="Summarize order state")])
        assert isinstance(res, AIMessage)
        assert res.tool_calls == []
        assert "Order PO-2026-001 processed successfully with ID 10." in res.content


def test_domo_chat_model_json_inside_fences():
    model = DomoChatModel(
        domo_instance="testinstance",
        domo_developer_token=SecretStr("mock_secret_token")
    )

    fenced_output = "```json\n{\n  \"thought\": \"Done processing\",\n  \"final_answer\": \"Extracted clean line items\"\n}\n```"
    mock_resp = httpx.Response(
        status_code=200,
        json={"output": fenced_output, "modelId": "domo-v1"},
        request=httpx.Request("POST", "https://testinstance.domo.com/api/ai/v1/text/generation")
    )

    with patch("httpx.Client.post", return_value=mock_resp):
        res = model.invoke([HumanMessage(content="Wrap in fences")])
        assert isinstance(res, AIMessage)
        assert res.content == "Extracted clean line items"


def test_domo_chat_model_garbage_output_retry_then_error():
    # An agent with tools bound must get the JSON protocol; prose is retried, then fails.
    model = DomoChatModel(
        domo_instance="testinstance",
        domo_developer_token=SecretStr("mock_secret_token"),
        max_retries=2,
        bound_tools=[{"name": "save_order", "description": "save order", "parameters": {}}],
    )

    mock_resp = httpx.Response(
        status_code=200,
        json={"output": "I am unable to answer in JSON format.", "modelId": "domo-v1"},
        request=httpx.Request("POST", "https://testinstance.domo.com/api/ai/v1/text/generation")
    )

    with patch("httpx.Client.post", return_value=mock_resp) as mock_post:
        with pytest.raises(ValueError, match="Domo LLM failed to produce valid JSON tool response"):
            model.invoke([HumanMessage(content="Hello")])
        # Verify it retried 2 times (total 3 attempts)
        assert mock_post.call_count == 3


def test_domo_chat_model_plain_text_without_tools_is_returned_in_one_call():
    """Regression: plain calls (delivery-date explanation, orchestration summary) bind no tools and were forced
    through the JSON protocol, wasting three paid requests and always falling back."""
    model = DomoChatModel(domo_instance="testinstance", domo_developer_token=SecretStr("mock_secret_token"), max_retries=2)
    mock_resp = httpx.Response(
        status_code=200,
        json={"output": "The order ships on 2026-12-18 because material arrives on 2026-12-12.", "modelId": "domo-v1"},
        request=httpx.Request("POST", "https://testinstance.domo.com/api/ai/v1/text/generation"),
    )
    with patch("httpx.Client.post", return_value=mock_resp) as mock_post:
        res = model.invoke([HumanMessage(content="Explain the date")])
    assert res.content == "The order ships on 2026-12-18 because material arrives on 2026-12-12."
    assert res.tool_calls == [] and mock_post.call_count == 1


def test_domo_chat_model_empty_output_without_tools_retries_then_errors():
    model = DomoChatModel(domo_instance="testinstance", domo_developer_token=SecretStr("mock_secret_token"), max_retries=1)
    mock_resp = httpx.Response(
        status_code=200, json={"output": "  ", "modelId": "domo-v1"},
        request=httpx.Request("POST", "https://testinstance.domo.com/api/ai/v1/text/generation"),
    )
    with patch("httpx.Client.post", return_value=mock_resp) as mock_post:
        with pytest.raises(ValueError, match="Empty response"):
            model.invoke([HumanMessage(content="Explain")])
    assert mock_post.call_count == 2


def test_domo_chat_model_disallowed_tool_name():
    model = DomoChatModel(
        domo_instance="testinstance",
        domo_developer_token=SecretStr("mock_secret_token"),
        max_retries=0,
        bound_tools=[{"name": "save_order", "description": "save order", "parameters": {}}]
    )

    mock_resp = httpx.Response(
        status_code=200,
        json={"output": json.dumps({
            "thought": "Attempting drop",
            "action": "drop_database_tables",
            "action_input": {}
        }), "modelId": "domo-v1"},
        request=httpx.Request("POST", "https://testinstance.domo.com/api/ai/v1/text/generation")
    )

    with patch("httpx.Client.post", return_value=mock_resp):
        with pytest.raises(ValueError, match="Disallowed tool 'drop_database_tables'"):
            model.invoke([HumanMessage(content="Run forbidden action")])


def test_domo_chat_model_bad_arguments():
    model = DomoChatModel(
        domo_instance="testinstance",
        domo_developer_token=SecretStr("mock_secret_token"),
        max_retries=0,
        bound_tools=[{"name": "save_order", "description": "save order", "parameters": {}}]
    )

    # action_input is a string instead of dict
    mock_resp = httpx.Response(
        status_code=200,
        json={"output": json.dumps({
            "thought": "Saving",
            "action": "save_order",
            "action_input": "invalid_string_not_dict"
        }), "modelId": "domo-v1"},
        request=httpx.Request("POST", "https://testinstance.domo.com/api/ai/v1/text/generation")
    )

    with patch("httpx.Client.post", return_value=mock_resp):
        with pytest.raises(ValueError):
            model.invoke([HumanMessage(content="Save")])


def test_domo_chat_model_401_no_retry():
    model = DomoChatModel(
        domo_instance="testinstance",
        domo_developer_token=SecretStr("expired_or_invalid_token")
    )

    mock_resp = httpx.Response(
        status_code=401,
        text="Unauthorized",
        request=httpx.Request("POST", "https://testinstance.domo.com/api/ai/v1/text/generation")
    )

    with patch("httpx.Client.post", return_value=mock_resp) as mock_post:
        with pytest.raises(ValueError, match="Domo developer token invalid, expired, or lacks AI Services access"):
            model.invoke([HumanMessage(content="Authenticate")])
        # Fail fast: strictly 1 call made, no retries on 401
        assert mock_post.call_count == 1


def test_domo_chat_model_429_500_retry():
    model = DomoChatModel(
        domo_instance="testinstance",
        domo_developer_token=SecretStr("valid_token")
    )

    req = httpx.Request("POST", "https://testinstance.domo.com/api/ai/v1/text/generation")
    mock_429 = httpx.Response(status_code=429, text="Too Many Requests", request=req)
    mock_200 = httpx.Response(
        status_code=200,
        json={"output": json.dumps({"thought": "recovered", "final_answer": "success"}), "modelId": "domo-v1"},
        request=req
    )

    with patch("httpx.Client.post", side_effect=[mock_429, mock_200]) as mock_post:
        res = model.invoke([HumanMessage(content="Retry me")])
        assert isinstance(res, AIMessage)
        assert res.content == "success"
        assert mock_post.call_count == 2


@pytest.mark.skipif(
    not os.getenv("DOMO_DEVELOPER_TOKEN"),
    reason="DOMO_DEVELOPER_TOKEN is unset in environment; skipping live Domo API test"
)
def test_domo_chat_model_live():
    model = DomoChatModel(
        domo_instance=os.getenv("DOMO_INSTANCE", ""),
        domo_developer_token=SecretStr(os.getenv("DOMO_DEVELOPER_TOKEN", ""))
    )
    res = model.invoke([HumanMessage(content="Respond with 'DOMO_LIVE_OK'")])
    assert isinstance(res, AIMessage)
    assert len(res.content) > 0


def test_date_explanation_list_reply_is_flattened_before_grounding_checks():
    """Regression: an accurate numbered reply counted '1.' markers as sentences and was always discarded."""
    from src.orchestrator.date_proposal import _as_paragraph

    reply = "Here is a plain factual explanation:\n\n1. Ships 2026-12-18.\n2. Material ready 2026-12-12.\n- Transit 3 days."
    assert _as_paragraph(reply) == "Ships 2026-12-18. Material ready 2026-12-12. Transit 3 days."
    assert _as_paragraph("One paragraph already. Second sentence.") == "One paragraph already. Second sentence."
    assert _as_paragraph("   ") == ""
