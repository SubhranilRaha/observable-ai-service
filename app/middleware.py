import logging
import time
import uuid

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

from app.logging_config import request_id_var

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
        token = request_id_var.set(request_id)
        start = time.perf_counter()
        status_code = 500  # assume failure until we get a response

        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers[REQUEST_ID_HEADER] = request_id
            return response
        finally:
            latency_ms = round((time.perf_counter() - start) * 1000, 1)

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
                        "latency_ms": latency_ms,
                    }
                },
            )
            request_id_var.reset(token)