import logging
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from app.config import settings
from app.llm import LLMUnavailableError, get_answer
from app.logging_config import request_id_var, setup_logging
from app.middleware import RequestContextMiddleware
from app.models import AskRequest, AskResponse, ErrorResponse, Ticket
from app.tickets import list_tickets, maybe_create_ticket
from app.metrics import ASK_ANSWERS_TOTAL, ERRORS_TOTAL
from app.tracing import setup_tracing

logger = logging.getLogger("app.ask")

# Configure JSON logging before anything else logs
setup_logging(settings.log_level)

app = FastAPI(
    title="Observable AI Service",
    version="0.1.0",
    description="Answers questions with an LLM and creates tickets for reported issues.",
)
app.add_middleware(RequestContextMiddleware)
setup_tracing(app)

@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """422: the client sent an invalid body. Count it, log it, return clean JSON."""
    ERRORS_TOTAL.labels(type="validation_error").inc()

    # Field name and problem only; never echo the user's input back or into logs
    details = [
        {"field": ".".join(str(part) for part in err["loc"] if part != "body"), "issue": err["msg"]}
        for err in exc.errors()
    ]
    logger.warning("validation failed", extra={"fields": {"error_type": "validation_error", "issues": details}})

    body = ErrorResponse(
        error="validation_error",
        message="The request body is invalid.",
        request_id=request_id_var.get(),
        details=details,
    )
    return JSONResponse(status_code=422, content=body.model_dump())


@app.exception_handler(LLMUnavailableError)
async def llm_unavailable_handler(request: Request, exc: LLMUnavailableError) -> JSONResponse:
    """503: the LLM failed and fallback is off. Temporary, so tell the client to retry."""
    ERRORS_TOTAL.labels(type="llm_unavailable").inc()
    logger.error("llm unavailable, no fallback", extra={"fields": {"error_type": "llm_unavailable", "reason": exc.reason}})

    body = ErrorResponse(
        error="llm_unavailable",
        message=f"The AI model is temporarily unavailable ({exc.reason}). Please retry shortly.",
        request_id=request_id_var.get(),
    )
    return JSONResponse(status_code=503, content=body.model_dump(), headers={"Retry-After": "30"})

@app.get("/health")
async def health() -> dict:
    """Liveness check: the process is up. Does not call the LLM on purpose."""
    return {"status": "ok", "service": settings.service_name}


@app.post(
    "/ask",
    response_model=AskResponse,
    responses={422: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
async def ask(body: AskRequest) -> AskResponse:
    """Answer a question; create a ticket if it reports an issue."""
    request_id = request_id_var.get()  # set by RequestContextMiddleware

    result = await get_answer(body.question)
    ticket = maybe_create_ticket(body.question)

    ASK_ANSWERS_TOTAL.labels(source=result.source).inc()

    # Log sizes and outcomes only, never the question or answer text
    logger.info(
        "ask processed",
        extra={
            "fields": {
                "question_chars": len(body.question),
                "answer_source": result.source,
                "llm_latency_ms": round(result.latency_ms, 1),
                "llm_error": result.error,
                "prompt_tokens": result.prompt_tokens,
                "completion_tokens": result.completion_tokens,
                "ticket_id": ticket.id if ticket else None,
            }
        },
    )

    return AskResponse(
        request_id=request_id,
        answer=result.answer,
        answer_source=result.source,
        llm_latency_ms=round(result.latency_ms, 1),
        ticket=ticket,
    )


@app.get("/tickets", response_model=list[Ticket])
async def get_tickets() -> list[Ticket]:
    """List all mock tickets created since startup."""
    return list_tickets()

@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    """Prometheus scrape endpoint (text exposition format)."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)