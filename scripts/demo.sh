#!/usr/bin/env bash
# Demo: one successful request and two failing ones, each with a fixed request ID
# so you can search for it in the logs and in Jaeger.
#
# Before running:
#   Terminal 1: healthy app on :8000
#   Terminal 2: "broken" app on :8001 (Ollama down, fallback off)
#   Jaeger:     docker compose up -d
set -euo pipefail

OK_URL="${OK_URL:-http://localhost:8000}"
BROKEN_URL="${BROKEN_URL:-http://localhost:8001}"

section() {
  echo
  echo "=================================================="
  echo "  $1"
  echo "=================================================="
}

# POST a question; print status line and our two IDs, then the pretty JSON body
ask() {
  local url="$1" request_id="$2" question="$3"
  curl -s -D /tmp/demo_headers -X POST "$url/ask" \
    -H "Content-Type: application/json" \
    -H "X-Request-ID: $request_id" \
    -d "{\"question\": \"$question\"}" \
    | python3 -m json.tool
  grep -iE "^(HTTP|x-request-id|x-trace-id|retry-after)" /tmp/demo_headers
}

section "1. Health check"
curl -s "$OK_URL/health" | python3 -m json.tool

section "2. SUCCESS: incident question -> LLM answer + ticket  [demo-ok]"
ask "$OK_URL" "demo-ok" "Checkout API is down with 500 errors, what should I check first?"

section "3. INVALID INPUT: empty question -> 422  [demo-invalid]"
ask "$OK_URL" "demo-invalid" ""

section "4. LLM OUTAGE: Ollama unreachable, no fallback -> 503  [demo-outage]"
ask "$BROKEN_URL" "demo-outage" "Why are my pods stuck in Pending?"

section "5. Metrics - healthy instance (:8000)"
curl -s "$OK_URL/metrics" | grep -E '^(http_requests_total|app_errors_total|ask_answers_total|tickets_created_total|llm_tokens_total)'

section "6. Metrics - broken instance (:8001)"
curl -s "$BROKEN_URL/metrics" | grep -E '^(http_requests_total|app_errors_total)'

section "Next: follow the IDs"
echo "Logs:   grep demo-ok app.log    |   grep demo-invalid app.log   |   grep demo-outage app-broken.log"
echo "Jaeger: http://localhost:16686  ->  Tags: request.id=demo-outage"