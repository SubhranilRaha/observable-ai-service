import uuid

from fastapi import FastAPI

from app.config import settings
from app.llm import get_answer
from app.models import AskRequest, AskResponse, Ticket
from app.tickets import list_tickets, maybe_create_ticket

app = FastAPI(
    title="Observable AI Service",
    version="0.1.0",
    description="Answers questions with an LLM and creates tickets for reported issues.",
)


@app.get("/health")
async def health() -> dict:
    """Liveness check: the process is up. Does not call the LLM on purpose."""
    return {"status": "ok", "service": settings.service_name}


@app.post("/ask", response_model=AskResponse)
async def ask(body: AskRequest) -> AskResponse:
    """Answer a question; create a ticket if it reports an issue."""
    request_id = str(uuid.uuid4())  # Step 3 moves this into middleware

    result = await get_answer(body.question)
    ticket = maybe_create_ticket(body.question)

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