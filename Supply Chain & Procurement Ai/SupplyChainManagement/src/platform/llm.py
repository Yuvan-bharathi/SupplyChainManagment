"""LLM provider abstraction, circuit breaker, token/cost accounting, and structured JSON generation.

Why this exists
---------------
* **Circuit breaker** - when Domo AI Services fails repeatedly, every agent would otherwise burn its
  full retry budget per call (minutes of latency per order). The breaker opens after
  ``LLM_CIRCUIT_FAILURE_THRESHOLD`` consecutive failures and fails fast for
  ``LLM_CIRCUIT_RESET_SECONDS``; agents then take their existing deterministic fallback paths and the
  API reports ``degraded_mode: true`` so the UI can show a banner.
* **Usage accounting** - token usage returned by the provider is accumulated per unit of work
  (context-local) and persisted onto ``scm.agent_calls`` for cost dashboards.
* **Provider interface** - new agents call :func:`generate_json` / :func:`generate_text`, never Domo
  directly, so a second provider can be added as a fallback without touching agent code.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from src.config import get_settings
from src.logging_setup import setup_logger

logger = setup_logger("llm_platform")

T = TypeVar("T", bound=BaseModel)


class LLMUnavailableError(RuntimeError):
    """Raised when the LLM provider is unconfigured or its circuit is open; callers must degrade."""


# ---------------------------------------------------------------------------
# Circuit breaker
# ---------------------------------------------------------------------------


class CircuitBreaker:
    """Classic closed -> open -> half-open breaker, thread-safe, process-local."""

    def __init__(self, failure_threshold: int, reset_seconds: float, clock: Callable[[], float] = time.monotonic):
        self.failure_threshold = failure_threshold
        self.reset_seconds = reset_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._failures = 0
        self._opened_at: float | None = None
        self._half_open_in_flight = False

    @property
    def state(self) -> str:
        with self._lock:
            return self._state_locked()

    def _state_locked(self) -> str:
        if self._opened_at is None:
            return "closed"
        if self._clock() - self._opened_at >= self.reset_seconds:
            return "half_open"
        return "open"

    def before_call(self) -> None:
        with self._lock:
            st = self._state_locked()
            if st == "open":
                raise LLMUnavailableError("LLM circuit is open after repeated provider failures; using degraded mode.")
            if st == "half_open":
                if self._half_open_in_flight:
                    raise LLMUnavailableError("LLM circuit is half-open; a probe call is already in flight.")
                self._half_open_in_flight = True

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_at = None
            self._half_open_in_flight = False

    def record_failure(self) -> None:
        with self._lock:
            self._half_open_in_flight = False
            self._failures += 1
            if self._failures >= self.failure_threshold or self._opened_at is not None:
                if self._opened_at is None:
                    logger.error(f"LLM circuit OPEN after {self._failures} consecutive failures.")
                self._opened_at = self._clock()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {"state": self._state_locked(), "consecutive_failures": self._failures}


_breaker: CircuitBreaker | None = None
_breaker_lock = threading.Lock()


def get_breaker() -> CircuitBreaker:
    global _breaker
    with _breaker_lock:
        if _breaker is None:
            s = get_settings()
            _breaker = CircuitBreaker(s.llm_circuit_failure_threshold, float(s.llm_circuit_reset_seconds))
        return _breaker


def reset_breaker(breaker: CircuitBreaker | None = None) -> None:
    global _breaker
    with _breaker_lock:
        _breaker = breaker


def llm_configured() -> bool:
    s = get_settings()
    return bool(s.domo_instance.strip() and s.get_domo_token_value().strip())


def degraded_mode() -> bool:
    """True when AI reasoning is unavailable and agents run deterministic paths only."""
    return (not llm_configured()) or get_breaker().state == "open"


# ---------------------------------------------------------------------------
# Token & cost accounting
# ---------------------------------------------------------------------------


@dataclass
class UsageTotals:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    models: set[str] = field(default_factory=set)

    @property
    def cost_usd(self) -> float:
        s = get_settings()
        return round(
            self.input_tokens / 1000.0 * s.llm_cost_per_1k_input_tokens
            + self.output_tokens / 1000.0 * s.llm_cost_per_1k_output_tokens,
            6,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "llm_calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": self.cost_usd,
            "models": sorted(self.models),
        }


_usage_ctx: ContextVar[UsageTotals | None] = ContextVar("llm_usage", default=None)


def start_usage_scope() -> UsageTotals:
    """Begin accumulating LLM usage for the current unit of work (an agent call)."""
    totals = UsageTotals()
    _usage_ctx.set(totals)
    return totals


def current_usage() -> UsageTotals | None:
    return _usage_ctx.get()


def _int(v: Any) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def parse_usage(raw: Any) -> tuple[int, int]:
    """Normalise provider usage payloads (Domo/OpenAI/Anthropic/Bedrock key styles) to (input, output)."""
    if isinstance(raw, list):
        ins = outs = 0
        for item in raw:
            i, o = parse_usage(item)
            ins += i
            outs += o
        return ins, outs
    if not isinstance(raw, dict):
        return 0, 0
    if "usage" in raw and isinstance(raw["usage"], dict):
        return parse_usage(raw["usage"])
    ins = _int(
        raw.get("inputTokens") or raw.get("input_tokens") or raw.get("promptTokens") or raw.get("prompt_tokens")
    )
    outs = _int(
        raw.get("outputTokens")
        or raw.get("output_tokens")
        or raw.get("completionTokens")
        or raw.get("completion_tokens")
    )
    return ins, outs


def record_llm_usage(model_id: str | None, raw_usage: Any) -> None:
    totals = _usage_ctx.get()
    if totals is None:
        return
    ins, outs = parse_usage(raw_usage)
    totals.calls += 1
    totals.input_tokens += ins
    totals.output_tokens += outs
    if model_id:
        totals.models.add(str(model_id))


# ---------------------------------------------------------------------------
# Provider interface
# ---------------------------------------------------------------------------


class TextProvider(Protocol):
    name: str

    def complete(self, system: str, prompt: str) -> str: ...


class DomoTextProvider:
    """Plain (non-ReAct) completion against Domo Text Generation, guarded by the circuit breaker."""

    name = "domo"

    def complete(self, system: str, prompt: str) -> str:
        if not llm_configured():
            raise LLMUnavailableError("Domo AI Services is not configured (DOMO_INSTANCE / DOMO_DEVELOPER_TOKEN).")
        from src.agent.domo_llm import DomoChatModel

        s = get_settings()
        model = DomoChatModel(
            domo_instance=s.domo_instance,
            domo_developer_token=s.domo_developer_token,
            domo_model_id=s.domo_model_id,
            temperature=s.temperature,
            timeout=float(s.llm_timeout_seconds),
            max_retries=s.llm_max_retries,
        )
        res = model._guarded_request(system, prompt)  # circuit breaker + usage accounting
        return str(res.get("output") or "")


_providers: list[TextProvider] | None = None


def get_providers() -> list[TextProvider]:
    global _providers
    if _providers is None:
        _providers = [DomoTextProvider()]
    return _providers


def set_providers(providers: list[TextProvider] | None) -> None:
    """Override provider chain (tests, or adding a secondary provider as fallback)."""
    global _providers
    _providers = providers


def generate_text(system: str, prompt: str) -> str:
    """Try each provider in order; raise LLMUnavailableError if all are unavailable."""
    errors: list[str] = []
    for provider in get_providers():
        try:
            return provider.complete(system, prompt)
        except LLMUnavailableError as exc:
            errors.append(f"{provider.name}: {exc}")
        except Exception as exc:  # provider failure -> try next provider
            errors.append(f"{provider.name}: {type(exc).__name__}: {exc}")
            logger.warning(f"LLM provider '{provider.name}' failed: {type(exc).__name__}")
    raise LLMUnavailableError("; ".join(errors) or "No LLM provider configured.")


def extract_json_object(text: str) -> dict[str, Any]:
    """Extract the first balanced JSON object from model output (tolerates code fences / prose)."""
    start = text.find("{")
    while start != -1:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(text[start : i + 1])
                        if isinstance(obj, dict):
                            return obj
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    raise ValueError("No JSON object found in model output.")


def generate_json(system: str, prompt: str, schema: type[T], *, max_repairs: int = 1) -> T:
    """Generate a schema-validated object, re-prompting with validation errors up to ``max_repairs`` times."""
    schema_hint = json.dumps(schema.model_json_schema(), separators=(",", ":"))
    full_system = (
        f"{system}\n\nRespond with ONE JSON object only, no prose, matching this JSON Schema:\n{schema_hint}"
    )
    current = prompt
    last_err: Exception | None = None
    for _attempt in range(max_repairs + 1):
        raw = generate_text(full_system, current)
        try:
            return schema.model_validate(extract_json_object(raw))
        except (ValueError, ValidationError) as exc:
            last_err = exc
            current = f"{prompt}\n\nYour previous answer was invalid: {str(exc)[:800]}\nReturn corrected JSON only."
    raise ValueError(f"LLM output failed schema validation after repairs: {last_err}")
