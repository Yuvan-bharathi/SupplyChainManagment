"""Domo AI Services Chat Model implementing the LangChain BaseChatModel interface.

Uses Domo's Text Generation API (POST https://{DOMO_INSTANCE}.domo.com/api/ai/v1/text/generation)
authenticated strictly via X-DOMO-Developer-Token, converting message sequences and MCP tool
definitions into a strict JSON-RPC ReAct protocol with Pydantic validation, exponential backoff,
fail-fast 401/403 authorization checking, and corrective re-prompts on malformed output.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence, Type, Union

import httpx
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    ChatMessage,
    FunctionMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field, SecretStr
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from src.logging_setup import mask_secrets, setup_logger

logger = setup_logger("domo_llm")


class DomoActionPayload(BaseModel):
    """Schema for model action reply."""
    thought: str = Field(default="", description="Chain-of-thought reasoning")
    action: str = Field(description="Name of the MCP tool to invoke")
    action_input: dict[str, Any] = Field(default_factory=dict, description="Arguments for the tool")


class DomoFinalAnswerPayload(BaseModel):
    """Schema for model final completion reply."""
    thought: str = Field(default="", description="Summary of reasoning")
    final_answer: str = Field(description="Final outcome message")

    @classmethod
    def model_validate(cls, obj: Any, **kwargs: Any) -> "DomoFinalAnswerPayload":
        if isinstance(obj, dict) and "final_answer" in obj and isinstance(obj["final_answer"], (dict, list)):
            obj = dict(obj)
            obj["final_answer"] = json.dumps(obj["final_answer"])
        return super().model_validate(obj, **kwargs)


def _is_retryable_http_exception(exc: BaseException) -> bool:
    """Determine whether an HTTP exception warrants exponential backoff retry.
    
    429 (Rate Limit) and 5xx (Server Errors) and network timeouts are retried.
    401/403 (Unauthorized/Forbidden) are NEVER retried and fail fast.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code in (401, 403):
            return False
        if code == 429 or 500 <= code <= 599:
            return True
        return False
    if isinstance(exc, (httpx.TransportError, httpx.NetworkError, httpx.TimeoutException)):
        return True
    return False


def extract_first_json_object(text: str) -> str:
    """Robustly extract the first balanced JSON object from raw LLM text, stripping fences."""
    cleaned = text.strip()
    
    # Strip markdown code fences if present
    if "```" in cleaned:
        fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned)
        if fence_match:
            cleaned = fence_match.group(1).strip()

    # Find the first '{'
    start_idx = cleaned.find("{")
    if start_idx == -1:
        raise ValueError(f"No JSON object delimiter '{{' found in text: {cleaned[:100]}")

    # Track nested curly braces to find the balanced closing '}'
    depth = 0
    in_string = False
    escape = False

    for i in range(start_idx, len(cleaned)):
        char = cleaned[i]

        if escape:
            escape = False
            continue

        if char == "\\":
            escape = True
            continue

        if char == '"':
            in_string = not in_string
            continue

        if not in_string:
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return cleaned[start_idx : i + 1]

    raise ValueError(f"Unbalanced JSON object in LLM text: {cleaned[start_idx:start_idx+150]}")


def native_tools_enabled() -> bool:
    """DOMO_NATIVE_TOOLS switch (off by default until the Domo admin confirms support via the probe script)."""
    try:
        from src.config import get_settings

        return bool(get_settings().domo_native_tools)
    except Exception:  # noqa: BLE001 - settings unavailable -> stay on the proven JSON protocol
        return False


def to_native_tool_specs(bound_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """OpenAI-style function specs, the de-facto format accepted by tool-calling model gateways."""
    return [
        {"type": "function",
         "function": {"name": t.get("name", ""), "description": t.get("description", ""),
                      "parameters": t.get("parameters") or {"type": "object", "properties": {}}}}
        for t in bound_tools
    ]


def extract_native_tool_calls(res: dict[str, Any]) -> list[dict[str, Any]]:
    """Return ``[{name, args}]`` from a gateway response if it carries native tool calls, else ``[]``.

    Accepts the shapes model gateways commonly return (``toolCalls`` / ``tool_calls`` at top level,
    inside ``output`` when it is an object, or OpenAI ``choices[0].message.tool_calls``). Unknown
    shapes yield ``[]`` so the caller falls back to the JSON-in-text protocol.
    """
    candidates: list[Any] = [res.get("toolCalls"), res.get("tool_calls")]
    out_obj = res.get("output")
    if isinstance(out_obj, dict):
        candidates += [out_obj.get("toolCalls"), out_obj.get("tool_calls")]
    choices = res.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        msg = choices[0].get("message") or {}
        if isinstance(msg, dict):
            candidates.append(msg.get("tool_calls"))
    for cand in candidates:
        if not isinstance(cand, list) or not cand:
            continue
        calls = []
        for c in cand:
            if not isinstance(c, dict):
                continue
            fn = c.get("function") if isinstance(c.get("function"), dict) else c
            name = fn.get("name") or c.get("toolName")
            args = fn.get("arguments", fn.get("args", fn.get("input", c.get("parameters", {}))))
            if isinstance(args, str):
                try:
                    args = json.loads(args) if args.strip() else {}
                except json.JSONDecodeError:
                    continue
            if name and isinstance(args, dict):
                calls.append({"name": str(name), "args": args})
        if calls:
            return calls
    return []


class DomoChatModel(BaseChatModel):
    """LangChain ChatModel wrapper for Domo AI Services Text Generation API."""

    domo_instance: str = Field(default="", description="Domo instance domain prefix")
    domo_developer_token: SecretStr = Field(default=SecretStr(""), description="Domo developer token")
    domo_model_id: Optional[str] = Field(default=None, description="Optional Domo model ID")
    temperature: float = Field(default=0.0)
    timeout: float = Field(default=60.0)
    max_retries: int = Field(default=2)
    bound_tools: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "domo-chat-model"

    @property
    def base_url(self) -> str:
        inst = self.domo_instance.strip()
        if not inst:
            return ""
        if inst.startswith("http://") or inst.startswith("https://"):
            inst = inst.split("://")[1]
        inst = inst.rstrip("/")
        if inst.endswith(".domo.com"):
            inst = inst[:-len(".domo.com")]
        return f"https://{inst}.domo.com"

    def bind_tools(
        self,
        tools: Sequence[Union[Dict[str, Any], Type[BaseModel], Callable, BaseTool]],
        **kwargs: Any,
    ) -> "DomoChatModel":
        """Bind available tools for ReAct reasoning loop."""
        formatted_tools: list[dict[str, Any]] = []
        for t in tools:
            if isinstance(t, BaseTool):
                formatted_tools.append({
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.args if hasattr(t, "args") else {}
                })
            elif isinstance(t, dict):
                formatted_tools.append(t)
            elif hasattr(t, "schema"):
                formatted_tools.append({
                    "name": getattr(t, "__name__", "Tool"),
                    "description": getattr(t, "__doc__", ""),
                    "parameters": t.schema()  # type: ignore
                })

        return self.copy(update={"bound_tools": formatted_tools})

    def _build_system_prompt_with_tools(self, base_system: str) -> str:
        """Inject tool definitions and strict single-JSON protocol instructions into system prompt."""
        if not self.bound_tools:
            return base_system

        tools_listing: list[str] = []
        for t in self.bound_tools:
            t_name = t.get("name", "")
            t_desc = t.get("description", "")
            t_params = json.dumps(t.get("parameters", {}))
            tools_listing.append(f"- Tool: `{t_name}`\n  Description: {t_desc}\n  Arguments schema: {t_params}")

        tools_block = "\n".join(tools_listing)

        json_instructions = (
            "\n\n### ALLOWED MCP TOOLS:\n"
            f"{tools_block}\n\n"
            "### REQUIRED RESPONSE FORMAT:\n"
            "You MUST respond with EXACTLY ONE valid JSON object and NO other text, markdown explanations, or commentary.\n"
            "Choose between:\n"
            "1. To invoke a tool:\n"
            '{"thought": "reasoning...", "action": "<tool_name>", "action_input": {<tool_args>}}\n\n'
            "2. When extraction and processing is fully finished:\n"
            '{"thought": "reasoning...", "final_answer": "<one line summary>"}\n\n'
            "Strict Rules:\n"
            "- Only call allow-listed tools listed above.\n"
            "- action_input must match the tool argument schema.\n"
            "- Do NOT wrap response in markdown fences.\n"
            "- Output only the JSON object."
        )
        return (base_system.strip() + json_instructions).strip()

    def _convert_messages_to_prompt(self, messages: list[BaseMessage]) -> tuple[str, str]:
        """Convert a sequence of LangChain messages into (system_prompt, input_transcript)."""
        system_parts: list[str] = []
        transcript_parts: list[str] = []

        for msg in messages:
            if isinstance(msg, SystemMessage):
                system_parts.append(str(msg.content))
            elif isinstance(msg, HumanMessage):
                transcript_parts.append(f"User: {msg.content}")
            elif isinstance(msg, AIMessage):
                if msg.tool_calls:
                    for tc in msg.tool_calls:
                        transcript_parts.append(f"Assistant Action: {tc.get('name')} with input {json.dumps(tc.get('args', {}))}")
                elif msg.content:
                    transcript_parts.append(f"Assistant: {msg.content}")
            elif isinstance(msg, ToolMessage):
                transcript_parts.append(f"Tool Output ({msg.name or 'tool'}): {msg.content}")
            elif isinstance(msg, FunctionMessage):
                transcript_parts.append(f"Tool Output ({msg.name}): {msg.content}")
            elif isinstance(msg, ChatMessage):
                transcript_parts.append(f"{msg.role.capitalize()}: {msg.content}")
            else:
                transcript_parts.append(f"Message: {msg.content}")

        base_system = "\n\n".join(system_parts) if system_parts else "You are an AI order processing assistant."
        full_system = self._build_system_prompt_with_tools(base_system)
        input_transcript = "\n\n".join(transcript_parts) if transcript_parts else "Begin."

        return full_system, input_transcript

    @retry(
        retry=retry_if_exception(_is_retryable_http_exception),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=10),
        reraise=True
    )
    def _execute_domo_request(self, system: str, input_text: str) -> dict[str, Any]:
        """Execute HTTP POST call to Domo Text Generation API with fail-fast authorization check."""
        token = self.domo_developer_token.get_secret_value()
        if not self.domo_instance or not token:
            raise ValueError(
                "Domo AI Services configuration incomplete: DOMO_INSTANCE or DOMO_DEVELOPER_TOKEN is unset."
            )

        url = f"{self.base_url}/api/ai/v1/text/generation"
        headers = {
            "X-DOMO-Developer-Token": token,
            "Content-Type": "application/json"
        }
        payload: dict[str, Any] = {
            "input": input_text,
            "system": system,
            "modelConfiguration": {"temperature": self.temperature}
        }
        if self.domo_model_id:
            payload["model"] = self.domo_model_id
        if self.bound_tools and native_tools_enabled():
            payload["tools"] = to_native_tool_specs(self.bound_tools)

        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.post(url, headers=headers, json=payload)
                if res.status_code in (401, 403):
                    raise ValueError(
                        f"Domo developer token invalid, expired, or lacks AI Services access (HTTP {res.status_code})"
                    )
                res.raise_for_status()
                return res.json()
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (401, 403):
                raise ValueError(
                    f"Domo developer token invalid, expired, or lacks AI Services access (HTTP {e.response.status_code})"
                ) from e
            logger.warning(f"Domo HTTP status error {e.response.status_code}; retrying if transient.")
            raise
        except (httpx.TransportError, httpx.NetworkError, httpx.TimeoutException) as e:
            logger.warning(f"Domo network/timeout error ({type(e).__name__}) with input_len={len(input_text)}; retrying.")
            raise

    @retry(
        retry=retry_if_exception(_is_retryable_http_exception),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=10),
        reraise=True
    )
    async def _aexecute_domo_request(self, system: str, input_text: str) -> dict[str, Any]:
        """Execute asynchronous HTTP POST call to Domo Text Generation API with fail-fast authorization check."""
        token = self.domo_developer_token.get_secret_value()
        if not self.domo_instance or not token:
            raise ValueError(
                "Domo AI Services configuration incomplete: DOMO_INSTANCE or DOMO_DEVELOPER_TOKEN is unset."
            )

        url = f"{self.base_url}/api/ai/v1/text/generation"
        headers = {
            "X-DOMO-Developer-Token": token,
            "Content-Type": "application/json"
        }
        payload: dict[str, Any] = {
            "input": input_text,
            "system": system,
            "modelConfiguration": {"temperature": self.temperature}
        }
        if self.domo_model_id:
            payload["model"] = self.domo_model_id
        if self.bound_tools and native_tools_enabled():
            payload["tools"] = to_native_tool_specs(self.bound_tools)

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                res = await client.post(url, headers=headers, json=payload)
                if res.status_code in (401, 403):
                    raise ValueError(
                        f"Domo developer token invalid, expired, or lacks AI Services access (HTTP {res.status_code})"
                    )
                res.raise_for_status()
                return res.json()
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (401, 403):
                raise ValueError(
                    f"Domo developer token invalid, expired, or lacks AI Services access (HTTP {e.response.status_code})"
                ) from e
            logger.warning(f"Domo HTTP status error {e.response.status_code}; retrying if transient.")
            raise
        except (httpx.TransportError, httpx.NetworkError, httpx.TimeoutException) as e:
            logger.warning(f"Domo network/timeout error ({type(e).__name__}) with input_len={len(input_text)}; retrying.")
            raise

    def _parse_and_validate_output(self, raw_output: str) -> AIMessage:
        """Parse, validate against Pydantic schema, and convert into AIMessage with tool_calls.

        With no tools bound the JSON protocol is never requested (see _build_system_prompt_with_tools), so the
        reply is plain text: return it as is. Demanding JSON there made every plain call (delivery-date
        explanation, orchestration summary) fail three paid retries and fall back silently.
        """
        if not self.bound_tools:
            text = (raw_output or "").strip()
            if not text:
                raise ValueError("Empty response from Domo LLM.")
            try:  # a {"final_answer": ...} object is still unwrapped for backward compatibility
                data = json.loads(extract_first_json_object(text))
                if isinstance(data, dict) and "final_answer" in data:
                    return AIMessage(content=DomoFinalAnswerPayload.model_validate(data).final_answer)
            except (ValueError, TypeError):
                pass
            return AIMessage(content=text)
        json_str = extract_first_json_object(raw_output)
        data = json.loads(json_str)

        if not isinstance(data, dict):
            raise ValueError(f"Parsed JSON must be an object, got {type(data).__name__}")

        # Check if action tool call
        if "action" in data:
            action_obj = DomoActionPayload.model_validate(data)
            action_name = action_obj.action.strip()

            # Verify action is in allowed tools if tools were bound
            if self.bound_tools:
                allowed_names = [t.get("name") for t in self.bound_tools]
                if action_name not in allowed_names:
                    raise ValueError(
                        f"Disallowed tool '{action_name}'. Must be one of: {allowed_names}"
                    )

            tool_call_id = f"call_{uuid.uuid4().hex[:8]}"
            return AIMessage(
                content=action_obj.thought or "",
                tool_calls=[{
                    "name": action_name,
                    "args": action_obj.action_input,
                    "id": tool_call_id,
                    "type": "tool_call"
                }]
            )

        # Check if final answer
        if "final_answer" in data:
            final_obj = DomoFinalAnswerPayload.model_validate(data)
            return AIMessage(content=final_obj.final_answer)

        raise ValueError(
            "JSON response must contain either 'action' with 'action_input' OR 'final_answer'."
        )

    def _native_tool_message(self, res_data: dict[str, Any]) -> AIMessage | None:
        """AIMessage from native tool calls when enabled and present (allow-list enforced), else None."""
        if not (self.bound_tools and native_tools_enabled()):
            return None
        calls = extract_native_tool_calls(res_data)
        if not calls:
            return None
        allowed = {t.get("name") for t in self.bound_tools}
        bad = [c["name"] for c in calls if c["name"] not in allowed]
        if bad:
            raise ValueError(f"Disallowed tool(s) {bad}. Must be one of: {sorted(allowed)}")
        return AIMessage(
            content="",
            tool_calls=[{"name": c["name"], "args": c["args"], "id": f"call_{uuid.uuid4().hex[:8]}", "type": "tool_call"}
                        for c in calls],
        )

    def _guarded_request(self, system: str, input_text: str) -> dict[str, Any]:
        """Circuit-breaker + usage-accounting wrapper around the retried Domo HTTP call."""
        from src.platform.llm import get_breaker, record_llm_usage

        breaker = get_breaker()
        breaker.before_call()
        try:
            res = self._execute_domo_request(system, input_text)
        except Exception:
            breaker.record_failure()
            raise
        breaker.record_success()
        record_llm_usage(res.get("modelId") or self.domo_model_id, res.get("modelProviderUsage"))
        return res

    async def _aguarded_request(self, system: str, input_text: str) -> dict[str, Any]:
        """Async variant of :meth:`_guarded_request`."""
        from src.platform.llm import get_breaker, record_llm_usage

        breaker = get_breaker()
        breaker.before_call()
        try:
            res = await self._aexecute_domo_request(system, input_text)
        except Exception:
            breaker.record_failure()
            raise
        breaker.record_success()
        record_llm_usage(res.get("modelId") or self.domo_model_id, res.get("modelProviderUsage"))
        return res

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Synchronous chat generation with corrective re-prompting on malformed output."""
        system_prompt, input_transcript = self._convert_messages_to_prompt(messages)

        attempts = 0
        last_error = None
        current_input = input_transcript

        while attempts <= self.max_retries:
            try:
                res_data = self._guarded_request(system_prompt, current_input)
                ai_message = self._native_tool_message(res_data)
                if ai_message is None:
                    raw_output = res_data.get("output", "")
                    ai_message = self._parse_and_validate_output(raw_output)
                ai_message.response_metadata = {
                    "modelId": res_data.get("modelId"),
                    "requestId": res_data.get("requestId"),
                    "sessionId": res_data.get("sessionId"),
                    "modelProviderUsage": res_data.get("modelProviderUsage"),
                }
                return ChatResult(generations=[ChatGeneration(message=ai_message)])
            except ValueError as e:
                # If auth failure, fail immediately
                if "Domo developer token invalid" in str(e):
                    raise
                last_error = e
                attempts += 1
                if attempts > self.max_retries:
                    break
                logger.warning(
                    f"Invalid output format from Domo LLM (attempt {attempts}/{self.max_retries}): {e}. Retrying with corrective prompt."
                )
                current_input += f"\n\nSystem Error: {str(e)}. Please output ONLY valid JSON matching the required format."

        raise ValueError(
            f"Domo LLM failed to produce valid JSON tool response after {self.max_retries} retries: {last_error}"
        )

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Asynchronous chat generation with corrective re-prompting on malformed output."""
        system_prompt, input_transcript = self._convert_messages_to_prompt(messages)

        attempts = 0
        last_error = None
        current_input = input_transcript

        while attempts <= self.max_retries:
            try:
                res_data = await self._aguarded_request(system_prompt, current_input)
                ai_message = self._native_tool_message(res_data)
                if ai_message is None:
                    raw_output = res_data.get("output", "")
                    ai_message = self._parse_and_validate_output(raw_output)
                ai_message.response_metadata = {
                    "modelId": res_data.get("modelId"),
                    "requestId": res_data.get("requestId"),
                    "sessionId": res_data.get("sessionId"),
                    "modelProviderUsage": res_data.get("modelProviderUsage"),
                }
                return ChatResult(generations=[ChatGeneration(message=ai_message)])
            except ValueError as e:
                # If auth failure, fail immediately
                if "Domo developer token invalid" in str(e):
                    raise
                last_error = e
                attempts += 1
                if attempts > self.max_retries:
                    break
                logger.warning(
                    f"Invalid output format from Domo LLM (attempt {attempts}/{self.max_retries}): {e}. Retrying with corrective prompt."
                )
                current_input += f"\n\nSystem Error: {str(e)}. Please output ONLY valid JSON matching the required format."

        raise ValueError(
            f"Domo LLM failed to produce valid JSON tool response after {self.max_retries} retries: {last_error}"
        )
