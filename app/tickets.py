import uuid
import logging
from datetime import datetime, timezone
from typing import Optional
from opentelemetry import trace
from app.models import Ticket
from app.metrics import TICKETS_CREATED_TOTAL

logger = logging.getLogger("app.tickets")
tracer = trace.get_tracer("app.tickets")

# Words that suggest the user is reporting a problem
ISSUE_KEYWORDS = ("error", "down", "incident", "outage", "failing", "crash")

# In-memory "database": ticket_id -> Ticket. Resets when the app restarts.
_tickets: dict[str, Ticket] = {}


def is_issue(question: str) -> bool:
    """True if the question looks like an incident report."""
    text = question.lower()
    return any(word in text for word in ISSUE_KEYWORDS)


def create_ticket(question: str) -> Ticket:
    """Create and store a mock ticket for this question (traced as its own span)."""
    with tracer.start_as_current_span("ticket.create") as span:
        ticket = Ticket(
            id=f"TCK-{uuid.uuid4().hex[:8].upper()}",
            title=question[:80],
            status="open",
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        _tickets[ticket.id] = ticket
        span.set_attribute("ticket.id", ticket.id)

        logger.info("ticket created", extra={"fields": {"ticket_id": ticket.id}})
        TICKETS_CREATED_TOTAL.inc()
        return ticket


def maybe_create_ticket(question: str) -> Optional[Ticket]:
    """The business action: create a ticket only when the question reports an issue."""
    if is_issue(question):
        return create_ticket(question)
    return None


def list_tickets() -> list[Ticket]:
    """All tickets created since startup (for GET /tickets)."""
    return list(_tickets.values())