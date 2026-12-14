from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class AskRequest(BaseModel):
    """Body of POST /ask."""

    # Strip spaces first, so "   " counts as empty and fails min_length
    model_config = ConfigDict(str_strip_whitespace=True)

    question: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="The user's question",
        examples=["Payments API is down with 500 errors, what should I check?"],
    )


class Ticket(BaseModel):
    """A mock support ticket, created when a question reports an issue."""

    id: str
    title: str
    status: str
    created_at: str


class AskResponse(BaseModel):
    """What POST /ask returns."""

    request_id: str
    answer: str
    answer_source: Literal["ollama", "mock"]
    llm_latency_ms: float
    ticket: Optional[Ticket] = None

class ErrorResponse(BaseModel):
    """Same JSON shape for every error the API returns."""

    error: str                      # machine-readable type, e.g. "validation_error"
    message: str                    # human-readable explanation
    request_id: str                 # find the logs and trace for this request
    details: Optional[list] = None  # per-field problems, for validation errors