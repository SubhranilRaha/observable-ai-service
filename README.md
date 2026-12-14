# Observable AI Service

A small FastAPI service that answers questions with an LLM (Ollama, `llama3.2:3b`) and creates a support ticket when a question reports an incident. It is built to show how engineers **monitor, debug and troubleshoot** an AI backend in production, using structured logs, request IDs, Prometheus metrics and OpenTelemetry tracing, all joined together.

Built for the Fluid AI "AI Platform Engineer – Observability" assignment.

**Engineering improvement chosen:** distributed tracing with OpenTelemetry, exported to Jaeger ([details](#engineering-improvement-opentelemetry-tracing)).

---

## Contents
- [Architecture](#architecture)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [API](#api)
- [Observability design](#observability-design)
- [Engineering improvement: OpenTelemetry tracing](#engineering-improvement-opentelemetry-tracing)
- [Error handling](#error-handling)
- [Test cases](#test-cases)
- [Debugging walkthrough](#debugging-walkthrough)
- [Trade-offs](#trade-offs)
- [Project structure](#project-structure)
- [What I would add next](#what-i-would-add-next)

---

## Architecture

```mermaid
flowchart LR
    Client(["Client / curl"]) -->|"POST /ask + X-Request-ID"| MW

    subgraph App["FastAPI app: observable-ai-service"]
        MW["RequestContext middleware<br/>request ID, access log, HTTP metrics"]
        MW --> Ask["/ask handler"]
        Ask --> LLM["llm.py<br/>timeout + mock fallback<br/>span: llm.generate"]
        Ask --> TK["tickets.py<br/>span: ticket.create"]
        MET["/metrics"]
    end

    LLM -->|"HTTP /api/generate"| Ollama[("Ollama<br/>llama3.2:3b")]
    App -->|"JSON logs on stdout"| Logs[("app.log / Loki")]
    App -->|"OTLP/HTTP :4318"| Jaeger[("Jaeger")]
    Prom[("Prometheus")] -.->|"scrape"| MET
```

**Request flow for `POST /ask`:**
1. The middleware reads `X-Request-ID` (or creates a UUID), stores it in a `ContextVar` so every log line carries it, and tags the OpenTelemetry server span with `request.id`.
2. Pydantic validates the body. Invalid input is rejected with a clean 422 before any LLM call.
3. `llm.py` calls Ollama inside an `llm.generate` span, with a timeout. On failure it classifies the error (`timeout`, `connection_error`, `http_error`, `bad_response`), marks the span as an error, and either returns a clearly marked mock answer or raises, which becomes a 503.
4. If the question reports an issue ("down", "error", "incident"...), `tickets.py` creates a mock ticket inside a `ticket.create` span.
5. The middleware records HTTP metrics, writes one access log line, and returns `X-Request-ID` and `X-Trace-ID` headers.

---

## Quick start

**Prerequisites:** Python 3.12, Docker, [Ollama](https://ollama.com) with `llama3.2:3b` pulled (`ollama pull llama3.2:3b`).

```bash
git clone https://github.com/SubhranilRaha/observable-ai-service.git
cd observable-ai-service

python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env

docker compose up -d                      # Jaeger: UI on :16686, OTLP on :4318
uvicorn app.main:app --port 8000 2>&1 | tee app.log
```

Then:
```bash
curl -s localhost:8000/health
curl -s -X POST localhost:8000/ask -H "Content-Type: application/json" \
  -d '{"question": "Checkout API is down with 500 errors, what should I check first?"}'
```

- API docs: http://localhost:8000/docs
- Metrics: http://localhost:8000/metrics
- Traces: http://localhost:16686 (service `observable-ai-service`)

**No Ollama?** Set `USE_MOCK_LLM=true` in `.env`; everything else works the same.

**Run the tests** (no Ollama or Jaeger needed; the LLM is mocked):
```bash
pytest -v
```

**Run the full demo** (success, invalid input and an LLM outage), see [Test cases](#test-cases):
```bash
./scripts/demo.sh
```

---

## Configuration

All settings come from environment variables (or `.env`, which is git-ignored). See `.env.example`.

| Variable | Default | Purpose |
|---|---|---|
| `SERVICE_NAME` | `observable-ai-service` | Service name in traces |
| `LOG_LEVEL` | `INFO` | Log level |
| `OLLAMA_URL` | `http://localhost:11434` | Ollama API base URL |
| `OLLAMA_MODEL` | `llama3.2:3b` | Model name |
| `LLM_TIMEOUT_SECONDS` | `10` | Max wait for the LLM |
| `USE_MOCK_LLM` | `false` | Skip Ollama and always use the mock answer |
| `ENABLE_MOCK_FALLBACK` | `true` | On LLM failure: `true` = mock answer, `false` = 503 |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://localhost:4318` | Where traces are sent (OTLP/HTTP) |

---

## API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/ask` | Answer a question with the LLM; create a ticket if it reports an issue |
| `GET` | `/tickets` | List mock tickets created since startup |
| `GET` | `/health` | Liveness check (does not call the LLM) |
| `GET` | `/metrics` | Prometheus metrics |
| `GET` | `/docs` | OpenAPI docs |

**`POST /ask`** request:
```json
{"question": "Checkout API is down with 500 errors, what should I check first?"}
```
Response `200` (headers include `X-Request-ID` and `X-Trace-ID`):
```json
{
  "request_id": "demo-ok",
  "answer": "Start with the error logs for the checkout pods ...",
  "answer_source": "ollama",
  "llm_latency_ms": 1843.2,
  "ticket": {
    "id": "TCK-1A2B3C4D",
    "title": "Checkout API is down with 500 errors, what should I check first?",
    "status": "open",
    "created_at": "2026-12-14T09:30:00.000000+00:00"
  }
}
```
`answer_source` is `"mock"` when the fallback was used, so callers can tell a degraded answer from a real one.

**Error responses** share one shape. See [Error handling](#error-handling).

---

## Observability design

Three signals, each answering a different question, joined by **request ID** and **trace ID**:

| Signal | Answers | Where |
|---|---|---|
| **Logs** | What happened to *this* request? | JSON lines on stdout |
| **Metrics** | How much, how often, how fast, across *all* requests? | `GET /metrics` |
| **Traces** | Where did the time go *inside* this request, and which step failed? | Jaeger |

### Structured logs
Every log line is one JSON object with `timestamp` (UTC), `level`, `logger`, `message`, `request_id`, `trace_id`, `span_id`, plus event fields:

| Logger | Event | Key fields |
|---|---|---|
| `app.access` | One line per request; level by status (INFO 2xx, WARNING 4xx, ERROR 5xx) | `method`, `path`, `status`, `latency_ms` |
| `app.ask` | `/ask` finished | `question_chars`, `answer_source`, `llm_latency_ms`, `llm_error`, `prompt_tokens`, `completion_tokens`, `ticket_id` |
| `app.llm` | LLM call failed | `llm_error`, `error_detail`, `llm_latency_ms`, `fallback` |
| `app.tickets` | Ticket created | `ticket_id` |
| `app.ask` | Validation failed / LLM unavailable | `error_type`, `issues` / `reason` |

**Never logged:** the question or answer text. Only lengths and token counts, because prompts can contain personal data or secrets.

Example (`grep demo-ok app.log | jq .`):
```json
{"timestamp": "2026-12-14T09:30:01.512+00:00", "level": "INFO", "logger": "app.ask", "message": "ask processed",
 "request_id": "demo-ok", "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736", "span_id": "00f067aa0ba902b7",
 "question_chars": 64, "answer_source": "ollama", "llm_latency_ms": 1843.2, "llm_error": null,
 "prompt_tokens": 61, "completion_tokens": 72, "ticket_id": "TCK-1A2B3C4D"}
```

### Metrics (Prometheus format)

| Metric | Type | Labels | Use |
|---|---|---|---|
| `http_requests_total` | Counter | `method`, `path`, `status` | Traffic and error rate per endpoint |
| `http_request_duration_seconds` | Histogram | `method`, `path` | p50/p95/p99 latency per endpoint |
| `app_errors_total` | Counter | `type` | Which kind of error: `validation_error`, `llm_timeout`, `llm_connection_error`, `llm_unavailable`, ... |
| `llm_request_duration_seconds` | Histogram | `outcome` | LLM latency, success vs each failure type |
| `llm_tokens_total` | Counter | `kind` | Prompt/completion tokens (cost driver) |
| `ask_answers_total` | Counter | `source` | Real vs mock answers (fallback ratio) |
| `tickets_created_total` | Counter | none | Business action volume |

Labels are kept **low-cardinality**: the route template (`/ask`), never raw URLs, request IDs or user input.

Dashboard-ready queries:
```promql
# Error rate (5xx share)
sum(rate(http_requests_total{status=~"5.."}[5m])) / sum(rate(http_requests_total[5m]))

# p95 LLM latency
histogram_quantile(0.95, sum by (le) (rate(llm_request_duration_seconds_bucket[5m])))

# Share of users getting the degraded (mock) answer
sum(rate(ask_answers_total{source="mock"}[5m])) / sum(rate(ask_answers_total[5m]))

# Errors by type
sum by (type) (rate(app_errors_total[5m]))
```

Suggested alerts: fallback ratio > 10% for 5 min; p95 `/ask` latency > 5 s for 10 min; any `llm_unavailable` for 5 min.

### Traces
Each `POST /ask` produces:
```
POST /ask                       (auto, FastAPI instrumentation; attribute request.id)
 ├─ llm.generate                (manual; gen_ai.request.model, gen_ai.usage.input_tokens/output_tokens,
 │                               llm.source, llm.error, llm.fallback; ERROR status + exception on failure)
 └─ ticket.create               (manual; ticket.id; only for issue questions)
```
`/health` and `/metrics` are excluded from tracing (probe and scrape noise). Spans are exported in background batches, so the API never waits on Jaeger and keeps working if Jaeger is down.

### How the signals connect
- **Caller → everything:** responses carry `X-Request-ID` and `X-Trace-ID`.
- **Log → trace:** every log line has `trace_id`; paste it into Jaeger's "Lookup by Trace ID".
- **Trace → logs:** every server span has `request.id`; search Jaeger by tag `request.id=<id>`, or grep the logs for it.
- **Metric → logs:** a spike in `app_errors_total{type="llm_connection_error"}` → filter logs by `llm_error` → request and trace IDs of affected requests.

---

## Engineering improvement: OpenTelemetry tracing

**What:** OpenTelemetry SDK with FastAPI auto-instrumentation, plus manual spans for the LLM call and the ticket action, exported over OTLP/HTTP to Jaeger (Docker Compose). The trace ID is written into every log line and returned as a header; the request ID is set on every server span.

**Why this one:**
- Metrics showed *that* `/ask` was slow or failing, and logs showed *which* requests, but neither showed **where inside the request** the time went. In an LLM service, the model call usually dominates latency, and a trace makes that visible at a glance (`llm.generate` 1.8 s of a 1.85 s request).
- It is the piece that **joins the other two signals**: trace ID in logs, request ID on spans.
- OpenTelemetry is **vendor-neutral**: the same code sends to Jaeger, Grafana Tempo, Datadog or AWS X-Ray by changing one URL. LLM span attributes follow the OpenTelemetry GenAI semantic conventions (`gen_ai.*`).

**Also included** (smaller versions of other listed improvements): request correlation IDs, fallback logic with a switchable 503 path, and dashboard-ready metrics.

---

## Error handling

Every error uses one JSON shape and is counted in `app_errors_total` and logged:
```json
{"error": "validation_error", "message": "The request body is invalid.", "request_id": "demo-invalid",
 "details": [{"field": "question", "issue": "String should have at least 1 character"}]}
```

| Situation | Status | `error` | Metric label(s) |
|---|---|---|---|
| Empty, missing or too-long question | 422 | `validation_error` | `validation_error` |
| LLM fails, fallback on | 200 (`answer_source: "mock"`) | none | `llm_<type>` |
| LLM fails, fallback off | 503 + `Retry-After: 30` | `llm_unavailable` | `llm_<type>` + `llm_unavailable` |

The 422 never echoes the user's input. The 503 separates the **cause** (`llm_connection_error`) from the **user impact** (`llm_unavailable`).

---

## Test cases

Both required cases can be run with `scripts/demo.sh` or with the Postman collection in `postman/observable-ai-service.postman_collection.json` (import it into Postman; each request has tests that check the status, error type and ID headers). Both use fixed request IDs and expect a healthy instance on `:8000` and a "broken" instance on `:8001`:
```bash
docker compose up -d
uvicorn app.main:app --port 8000 2>&1 | tee app.log                       # terminal 1
OLLAMA_URL=http://localhost:9999 ENABLE_MOCK_FALLBACK=false \
  uvicorn app.main:app --port 8001 2>&1 | tee app-broken.log              # terminal 2
./scripts/demo.sh                                                          # terminal 3
```

### 1. Successful request (`demo-ok`)
`POST /ask` with "Checkout API is down with 500 errors, what should I check first?"
- **Response:** 200, `answer_source: "ollama"`, a ticket `TCK-...`, `X-Request-ID` and `X-Trace-ID` headers.
- **Logs:** `grep demo-ok app.log` shows `ticket created`, `ask processed` (tokens, ticket ID) and the access line, all with the same `request_id` and `trace_id`.
- **Metrics:** `http_requests_total{path="/ask",status="200"}`, `tickets_created_total`, `llm_tokens_total` go up.
- **Trace:** `POST /ask` → `llm.generate` (almost all of the latency) → `ticket.create` (well under 1 ms).

### 2. Failing requests
**a) Invalid input (`demo-invalid`):** empty question.
- 422 with `details: [{"field": "question", ...}]`.
- WARNING `validation failed` and a WARNING access line with about 2 ms latency.
- `app_errors_total{type="validation_error"}` goes up. No `llm.generate` span: rejected before any LLM cost.

**b) LLM outage (`demo-outage`):** Ollama unreachable, fallback off.
- 503, `Retry-After: 30`, `error: "llm_unavailable"`.
- Logs: WARNING `llm call failed` with `error_detail: "ConnectError: ..."`, ERROR `llm unavailable, no fallback`, ERROR access line.
- Metrics on `:8001`: `app_errors_total{type="llm_connection_error"}` and `{type="llm_unavailable"}`.
- Trace: `llm.generate` in **red**, `llm.error=connection_error`, exception event attached, failed in milliseconds.

### Automated tests
`pytest -v` runs 7 tests: health, success with request-ID reuse, ticket creation, clean 422, fallback on LLM failure, 503 without fallback, and the metrics endpoint. Each failure test also asserts that the matching error counter went up.

---

## Debugging walkthrough

**Symptom:** `/ask` starts returning 503.

1. **Metrics:** `app_errors_total{type="llm_unavailable"}` is rising, and alongside it `llm_connection_error`, not `llm_timeout`. So the LLM is refusing connections; it isn't slow, and it isn't a bug in our code.
2. **Logs:** for one failing request ID, `grep demo-outage app-broken.log` shows `llm call failed` with `error_detail: "ConnectError: ..."` and `llm_latency_ms` of a few milliseconds.
3. **Trace:** in Jaeger, `request.id=demo-outage` shows `llm.generate` red, with the exception event, ending almost immediately. This confirms a connection problem, not a timeout.
4. **Root cause:** the service was pointed at the wrong Ollama URL (port 9999 instead of 11434).
5. **Fix:** correct `OLLAMA_URL`, and keep `ENABLE_MOCK_FALLBACK=true` in production, so a future LLM outage gives users a degraded answer instead of a 503. The fallback ratio metric then shows how many users are affected.

---

## Trade-offs

| Decision | Benefit | Cost |
|---|---|---|
| **Observability depth vs simplicity:** three signals joined by IDs | Any failure can be traced from metric to log to span in minutes | More code paths and settings to maintain than plain logging |
| **Logging vs performance:** one access line plus a few event lines per request; no prompt text | Enough to debug, small log volume, no personal data in logs | Content-specific bugs need a separate, redacted debug path |
| **Batch span export** | Requests never wait on Jaeger; API survives a Jaeger outage | A hard crash can lose the last few seconds of spans |
| **Mock fallback** | Users get a degraded answer during an LLM outage | A fake answer can hide problems if nobody watches `ask_answers_total{source="mock"}` |
| **Low-cardinality metric labels** | Prometheus stays cheap and fast | Per-request detail lives in logs and traces, not metrics |
| **Jaeger all-in-one, in-memory** | One container, zero setup | Traces lost on restart; production needs a Collector and persistent storage |
| **In-memory ticket store, keyword trigger** | Simple, deterministic, works when the LLM is down | Lost on restart, not shared across replicas; false matches like "download" |

---

## Project structure
```
app/
  config.py          settings from environment / .env
  models.py          Pydantic request, response and error models
  llm.py             Ollama call: timeout, error classification, mock fallback, llm.generate span
  tickets.py         business action: mock ticket store, ticket.create span
  logging_config.py  JSON log formatter (request_id, trace_id, span_id)
  middleware.py      request ID, access log, HTTP metrics, X-Request-ID / X-Trace-ID headers
  metrics.py         Prometheus metric definitions
  tracing.py         OpenTelemetry setup and FastAPI instrumentation
  main.py            routes and exception handlers
tests/
  test_api.py        pytest suite (LLM mocked)
scripts/
  demo.sh            demo of the success and failure cases
postman/
  observable-ai-service.postman_collection.json   the same demo as a Postman collection
docker-compose.yml   Jaeger
```

---

## What I would add next
- **Grafana dashboard + Prometheus + Loki** in Docker Compose, with the queries above as panels and alert rules.
- **Prometheus exemplars** linking latency histogram buckets to sample trace IDs.
- **Retry with backoff** for transient LLM errors (within the timeout budget) and a **circuit breaker** to fail fast to the fallback during long outages.
- **Trace sampling** (for example 10% of normal traffic, 100% of errors) through an OpenTelemetry Collector.
- A generic 500 handler with the same error shape, and a Dockerfile and Kubernetes manifests with liveness and readiness probes.