"""Request correlation, access logging, and optional OpenTelemetry tracing.

* Every request gets an ``X-Request-ID`` (accepted from the caller or generated) that is set as the
  logging correlation id, echoed in the response header and in ``meta.request_id``.
* OpenTelemetry is enabled only when ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set **and** the
  ``opentelemetry`` packages are installed; otherwise :func:`span` is a zero-cost no-op, so agents can be
  instrumented unconditionally.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from src.config import get_settings
from src.logging_setup import correlation_id_ctx, setup_logger

logger = setup_logger("api_access")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:\-]{8,128}$")
_tracer: Any = None
_otel_ready = False


def init_tracing() -> bool:
    """Configure the global OTel tracer provider once. Returns True when tracing is active."""
    global _tracer, _otel_ready
    if _otel_ready:
        return _tracer is not None
    _otel_ready = True
    s = get_settings()
    if not s.otel_exporter_otlp_endpoint:
        return False
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        logger.warning("OTEL_EXPORTER_OTLP_ENDPOINT set but opentelemetry packages are not installed; tracing off.")
        return False
    provider = TracerProvider(resource=Resource.create({"service.name": s.otel_service_name}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=s.otel_exporter_otlp_endpoint)))
    trace.set_tracer_provider(provider)
    _tracer = trace.get_tracer("scm.agents")
    logger.info("OpenTelemetry tracing enabled.")
    return True


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[Any]:
    """Trace a unit of agent work. No-op when tracing is disabled."""
    if _tracer is None:
        yield None
        return
    with _tracer.start_as_current_span(name) as sp:
        for k, v in attributes.items():
            if v is not None:
                sp.set_attribute(k, v if isinstance(v, str | int | float | bool) else str(v))
        yield sp


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assigns request ids, binds them to logs, and emits one structured access log per request."""

    async def dispatch(self, request: Request, call_next) -> Response:  # type: ignore[override]
        incoming = request.headers.get("x-request-id", "")
        request_id = incoming if _REQUEST_ID_RE.match(incoming) else f"req_{uuid.uuid4().hex}"
        token = correlation_id_ctx.set(request_id)
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            principal = getattr(request.state, "principal", None)
            logger.info(
                f"{request.method} {request.url.path} -> {status_code} in {duration_ms}ms",
                extra={
                    "status": status_code,
                    "tool_args_summary": {
                        "method": request.method,
                        "path": request.url.path,
                        "duration_ms": duration_ms,
                        "subject": getattr(principal, "subject", None),
                    },
                },
            )
            correlation_id_ctx.reset(token)
