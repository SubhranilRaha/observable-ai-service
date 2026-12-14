from opentelemetry import trace
import json
import logging
import sys
from contextvars import ContextVar
from datetime import datetime, timezone

# The current request's ID. Each request (even concurrent async ones) sees its own value.
request_id_var: ContextVar[str] = ContextVar("request_id", default="-")


class JsonFormatter(logging.Formatter):
    """Formats every log record as one JSON line."""

    def format(self, record: logging.LogRecord) -> str:
        log = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id_var.get(),
        }

        span_context = trace.get_current_span().get_span_context()
        if span_context.is_valid:
            log["trace_id"] = format(span_context.trace_id, "032x")
            log["span_id"] = format(span_context.span_id, "016x")

        # Extra structured fields: logger.info("msg", extra={"fields": {...}})
        fields = getattr(record, "fields", None)
        if fields:
            log.update(fields)

        if record.exc_info:
            log["exception"] = self.formatException(record.exc_info)

        return json.dumps(log, default=str)


def setup_logging(level: str = "INFO") -> None:
    """Send all logs to stdout as JSON lines."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)

    # Make uvicorn's own startup/error logs JSON too
    for name in ("uvicorn", "uvicorn.error"):
        uv_logger = logging.getLogger(name)
        uv_logger.handlers = [handler]
        uv_logger.propagate = False

    # Our middleware writes one access line per request, so turn off uvicorn's plain-text one
    logging.getLogger("uvicorn.access").disabled = True