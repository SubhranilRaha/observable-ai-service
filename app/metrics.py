from prometheus_client import Counter, Histogram

# Buckets (seconds) chosen for this service: fast API calls up to slow LLM calls
LATENCY_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30)

# --- HTTP layer (recorded in the middleware) ---
HTTP_REQUESTS_TOTAL = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "path", "status"],
)
HTTP_REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "path"],
    buckets=LATENCY_BUCKETS,
)

# --- Errors, by type (validation_error, llm_timeout, llm_connection_error, ...) ---
ERRORS_TOTAL = Counter(
    "app_errors_total",
    "Application errors by type",
    ["type"],
)

# --- LLM layer (recorded in llm.py) ---
LLM_REQUEST_DURATION = Histogram(
    "llm_request_duration_seconds",
    "LLM call latency in seconds",
    ["outcome"],  # success, timeout, connection_error, http_error, bad_response
    buckets=LATENCY_BUCKETS,
)
LLM_TOKENS_TOTAL = Counter(
    "llm_tokens_total",
    "Tokens used by the LLM",
    ["kind"],  # prompt or completion
)

# --- Business layer ---
ASK_ANSWERS_TOTAL = Counter(
    "ask_answers_total",
    "Answers returned by /ask, by source",
    ["source"],  # ollama or mock
)
TICKETS_CREATED_TOTAL = Counter(
    "tickets_created_total",
    "Mock tickets created",
)