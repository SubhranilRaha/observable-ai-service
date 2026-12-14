import time
import logging
from dataclasses import dataclass
from typing import Optional

import httpx

from app.config import settings
from app.metrics import ERRORS_TOTAL, LLM_REQUEST_DURATION, LLM_TOKENS_TOTAL

logger = logging.getLogger("app.llm")

SYSTEM_PROMPT = (
    "You are a helpful site reliability assistant. "
    "Answer in at most 3 short sentences."
)


class LLMUnavailableError(Exception):
    """Raised when the LLM call fails and mock fallback is turned off."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f"LLM unavailable: {reason}")


@dataclass
class LLMResult:
    answer: str
    source: str                      # "ollama" or "mock"
    latency_ms: float
    error: Optional[str] = None      # why Ollama failed, if it did
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None


def mock_answer(question: str) -> str:
    """Fixed answer used when the real model is skipped or fails."""
    return (
        "[mock] The AI model is unavailable right now. "
        "Check recent deployments, error-rate dashboards and service logs."
    )


def classify_error(exc: Exception) -> str:
    """Turn an exception into a short, stable error type for logs and metrics."""
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.ConnectError):
        return "connection_error"
    if isinstance(exc, httpx.HTTPStatusError):
        return "http_error"
    return "bad_response"


async def call_ollama(question: str) -> dict:
    """Send one non-streaming request to Ollama and return its JSON."""
    payload = {
        "model": settings.ollama_model,
        "system": SYSTEM_PROMPT,
        "prompt": question,
        "stream": False,
        "options": {"num_predict": 150},  # cap answer length = cap latency
    }
    async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
        response = await client.post(f"{settings.ollama_url}/api/generate", json=payload)
        response.raise_for_status()
        return response.json()


async def get_answer(question: str) -> LLMResult:
    """Ask the LLM. On failure, use the mock answer or raise, depending on settings."""
    start = time.perf_counter()

    # Mock mode: skip Ollama completely (useful for demos and tests)
    if settings.use_mock_llm:
        elapsed_ms = (time.perf_counter() - start) * 1000
        return LLMResult(answer=mock_answer(question), source="mock", latency_ms=elapsed_ms)

    try:
        data = await call_ollama(question)
        elapsed_ms = (time.perf_counter() - start) * 1000

        LLM_REQUEST_DURATION.labels(outcome="success").observe(elapsed_ms / 1000)
        prompt_tokens = data.get("prompt_eval_count")
        completion_tokens = data.get("eval_count")
        if prompt_tokens:
            LLM_TOKENS_TOTAL.labels(kind="prompt").inc(prompt_tokens)
        if completion_tokens:
            LLM_TOKENS_TOTAL.labels(kind="completion").inc(completion_tokens)

        return LLMResult(
            answer=data["response"].strip(),
            source="ollama",
            latency_ms=elapsed_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        elapsed_ms = (time.perf_counter() - start) * 1000
        error_type = classify_error(exc)

        LLM_REQUEST_DURATION.labels(outcome=error_type).observe(elapsed_ms / 1000)
        ERRORS_TOTAL.labels(type=f"llm_{error_type}").inc()

        logger.warning(
            "llm call failed",
            extra={
                "fields": {
                    "llm_error": error_type,
                    "error_detail": f"{type(exc).__name__}: {exc}"[:200],
                    "llm_latency_ms": round(elapsed_ms, 1),
                    "fallback": settings.enable_mock_fallback,
                }
            },
        )

        if not settings.enable_mock_fallback:
            raise LLMUnavailableError(error_type) from exc

        return LLMResult(
            answer=mock_answer(question),
            source="mock",
            latency_ms=elapsed_ms,
            error=error_type,
        )