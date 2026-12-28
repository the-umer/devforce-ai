"""OpenTelemetry spans for projects, tasks, model calls and tool calls."""

from __future__ import annotations

from opentelemetry import trace

tracer = trace.get_tracer("devforce")


def configure_tracing(service: str, endpoint: str) -> None:
    """Exports only when an OTLP endpoint is configured; otherwise spans cost nothing."""
    if not endpoint:
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces"))
    )
    trace.set_tracer_provider(provider)
