from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.config import settings


def setup_tracing(app: FastAPI) -> None:
    """Send traces to Jaeger over OTLP/HTTP and auto-trace every FastAPI request."""
    # Who is sending these spans (shows as the service name in Jaeger)
    resource = Resource.create({SERVICE_NAME: settings.service_name})
    provider = TracerProvider(resource=resource)

    # Export spans in background batches, so requests never wait on Jaeger
    exporter = OTLPSpanExporter(endpoint=f"{settings.otel_endpoint}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter))

    trace.set_tracer_provider(provider)

    # One server span per request; skip probe and scrape noise
    FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")