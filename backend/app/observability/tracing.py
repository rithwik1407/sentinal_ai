"""OpenTelemetry tracing. Spans are always created through the OTel API (a no-op unless a tracer
provider is configured). Set OTEL_EXPORTER_OTLP_ENDPOINT to export traces, e.g. to Jaeger or Tempo."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace

log = logging.getLogger("sentinel.tracing")
_tracer = trace.get_tracer("sentinel")


@contextmanager
def span(name: str, **attributes: Any):
    with _tracer.start_as_current_span(name) as s:
        for k, v in attributes.items():
            if v is not None:
                s.set_attribute(k, str(v))
        yield s


def setup_tracing(app, endpoint: str | None, service_name: str) -> bool:
    if not endpoint:
        return False
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:  # pragma: no cover
        log.warning("OpenTelemetry SDK not installed; tracing disabled")
        return False
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces")))
    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(app)
    log.info("OpenTelemetry tracing enabled -> %s", endpoint)
    return True
