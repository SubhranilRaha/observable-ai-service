import logging
import time
import uuid
from opentelemetry import trace
from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

from app.logging_config import request_id_var
from app.metrics import ERRORS_TOTAL, HTTP_REQUEST_DURATION, HTTP_REQUESTS_TOTAL

logger = logging.getLogger("app.access")

REQUEST_ID_HEADER = "X-Request-ID"


def get_or_create_request_id(request: Request) -> str:
    """Reuse the caller's request ID if it looks sane, otherwise make a new one."""
    incoming = request.headers.get(REQUEST_ID_HEADER)
    if incoming and len(incoming) <= 64:
        return incoming
    return str(uuid.uuid4())


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Adds a request ID to every request, logs one access line, returns the ID as a header."""

    async def dispatch(self, request: Request, call_next):
        request_id = get_or_create_request_id(request)
        # Tag the request's server span with our request ID (trace -> logs)
        current_span = trace.get_current_span()
        current_span.set_attribute("request.id", request_id)
        token = request_id_var.set(request_id)
        start = time.perf_counter()
        status_code = 500  # assume failure until we get a response

        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers[REQUEST_ID_HEADER] = request_id
            span_context = current_span.get_span_context()
            if span_context.is_valid:
                response.headers["X-Trace-ID"] = format(span_context.trace_id, "032x")
            return response
        except Exception:
            ERRORS_TOTAL.labels(type="unhandled_exception").inc()
            raise
        finally:
            latency_s = time.perf_counter() - start

            # Route template (e.g. "/ask"), not the raw URL, to keep label cardinality low
            route = request.scope.get("route")
            path = route.path if route else "unmatched"

            HTTP_REQUESTS_TOTAL.labels(method=request.method, path=path, status=str(status_code)).inc()
            HTTP_REQUEST_DURATION.labels(method=request.method, path=path).observe(latency_s)

            if status_code >= 500:
                level = logging.ERROR
            elif status_code >= 400:
                level = logging.WARNING
            else:
                level = logging.INFO

            logger.log(
                level,
                "request completed",
                extra={
                    "fields": {
                        "method": request.method,
                        "path": request.url.path,
                        "status": status_code,
                        "latency_ms": round(latency_s * 1000, 1),
                    }
                },
            )
            request_id_var.reset(token)