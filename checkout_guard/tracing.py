"""OpenTelemetry tracing with a Langfuse preset. Off by default and costs nothing when off.

Choose a mode with the ``CG_TRACING`` env var (or ``setup(mode=...)``):

  off       (default) nothing is recorded
  console   print spans to stdout - quick local check
  otlp      standard OTLP/HTTP exporter, configured by OTEL_EXPORTER_OTLP_* env vars
            (Jaeger, Arize Phoenix, Grafana Tempo, a Collector, ...)
  langfuse  OTLP/HTTP to Langfuse's /api/public/otel endpoint, using
            LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY and LANGFUSE_HOST
            (default https://cloud.langfuse.com; use https://us.cloud.langfuse.com for US)
  memory    keep spans in memory (tests)

Span tree per checkout session::

    checkout_session                      session.id, cg.mandate_id, cg.final_state
    ├─ agent.react                        cg.round
    │  ├─ llm.call  (Langfuse "generation") gen_ai.request.model, gen_ai.usage.*
    │  ├─ tool.search_catalog             tool.args, tool.ok
    │  └─ tool.propose_checkout
    ├─ verifier                           cg.verifier.passed, cg.verifier.violations
    └─ executor                           cg.executor.status, cg.amount_usd
    (events on checkout_session: state.transition from -> to)
"""
from __future__ import annotations

import base64
import json
import os
from contextlib import contextmanager
from typing import Any, Iterator

_tracer = None
_provider = None
_memory = None
_MAX = 4000


def _clean(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, str):
        return v[:_MAX]
    if isinstance(v, (list, tuple)) and all(isinstance(x, (str, bool, int, float)) for x in v):
        return [x[:_MAX] if isinstance(x, str) else x for x in v]
    return json.dumps(v, default=str)[:_MAX]


def setup(mode: str | None = None, service_name: str = "checkout-guard"):
    """Initialise tracing once per process. Returns the in-memory exporter in ``memory`` mode."""
    global _tracer, _provider, _memory
    mode = (mode or os.environ.get("CG_TRACING", "off")).lower()
    if mode == "off":
        _tracer = None
        return None
    try:
        from opentelemetry import trace
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("pip install opentelemetry-sdk opentelemetry-exporter-otlp-proto-http") from e

    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    if mode == "memory":
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

        _memory = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(_memory))
    elif mode == "console":
        from opentelemetry.sdk.trace.export import ConsoleSpanExporter

        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    elif mode in ("otlp", "langfuse"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        if mode == "langfuse":
            pk, sk = os.environ.get("LANGFUSE_PUBLIC_KEY"), os.environ.get("LANGFUSE_SECRET_KEY")
            if not pk or not sk:
                raise RuntimeError("CG_TRACING=langfuse needs LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY")
            host = os.environ.get("LANGFUSE_HOST", "https://cloud.langfuse.com").rstrip("/")
            auth = base64.b64encode(f"{pk}:{sk}".encode()).decode()
            exporter = OTLPSpanExporter(endpoint=f"{host}/api/public/otel/v1/traces",
                                        headers={"Authorization": f"Basic {auth}"})
        else:
            exporter = OTLPSpanExporter()  # reads OTEL_EXPORTER_OTLP_* env vars
        provider.add_span_processor(BatchSpanProcessor(exporter))
    else:
        raise ValueError(f"unknown CG_TRACING mode '{mode}'")
    _provider = provider
    _tracer = provider.get_tracer("checkout_guard")
    return _memory


def get_tracer():
    return _tracer


def enabled() -> bool:
    return _tracer is not None


@contextmanager
def span(name: str, **attrs: Any) -> Iterator[Any]:
    """Context manager; yields the span (or None when tracing is off)."""
    if _tracer is None:
        yield None
        return
    with _tracer.start_as_current_span(name) as s:
        for k, v in attrs.items():
            cv = _clean(v)
            if cv is not None:
                s.set_attribute(k, cv)
        yield s


def set_attrs(s: Any, **attrs: Any) -> None:
    if s is None:
        return
    for k, v in attrs.items():
        cv = _clean(v)
        if cv is not None:
            s.set_attribute(k, cv)


def event(name: str, **attrs: Any) -> None:
    if _tracer is None:
        return
    from opentelemetry import trace

    s = trace.get_current_span()
    s.add_event(name, {k: _clean(v) for k, v in attrs.items() if v is not None})


def mark_error(s: Any, message: str) -> None:
    if s is None:
        return
    from opentelemetry.trace import Status, StatusCode

    s.set_status(Status(StatusCode.ERROR, message))


def flush() -> None:
    if _provider is not None:
        _provider.force_flush()


def memory_spans() -> list[Any]:
    return list(_memory.get_finished_spans()) if _memory else []


def reset() -> None:
    global _tracer, _provider, _memory
    if _provider is not None:
        _provider.shutdown()
    _tracer = _provider = _memory = None
