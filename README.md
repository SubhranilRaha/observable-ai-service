# Observable AI Service

A small FastAPI service that answers questions with an LLM (Ollama, with a mock fallback),
creates a mock ticket when a question reports an issue, and is instrumented with
structured JSON logs, request IDs, Prometheus metrics and OpenTelemetry tracing (Jaeger).

Built for the Fluid AI "AI Platform Engineer – Observability" assignment.

## Status
Work in progress. Sections to come: architecture, how to run, endpoints,
observability design, engineering improvement, tradeoffs, test cases.