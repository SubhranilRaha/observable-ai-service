import httpx
import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from app import llm
from app.config import settings
from app.main import app

client = TestClient(app)


def metric_value(name: str, labels: dict) -> float:
    """Current value of a Prometheus metric (0 if it hasn't been recorded yet)."""
    return REGISTRY.get_sample_value(name, labels) or 0.0


async def fake_ollama_ok(question: str) -> dict:
    """Stands in for a healthy Ollama."""
    return {"response": "Check the readiness probe.", "prompt_eval_count": 12, "eval_count": 6}


async def fake_ollama_down(question: str) -> dict:
    """Stands in for Ollama refusing the connection."""
    raise httpx.ConnectError("connection refused")


@pytest.fixture(autouse=True)
def default_settings(monkeypatch):
    """Every test starts with: real LLM path (mocked), fallback on."""
    monkeypatch.setattr(settings, "use_mock_llm", False)
    monkeypatch.setattr(settings, "enable_mock_fallback", True)


def test_health_returns_ok_and_request_id():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.headers["X-Request-ID"]  # middleware always sets one


def test_ask_success_reuses_request_id(monkeypatch):
    monkeypatch.setattr(llm, "call_ollama", fake_ollama_ok)

    response = client.post(
        "/ask",
        json={"question": "What is a readiness probe?"},
        headers={"X-Request-ID": "test-req-1"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["answer_source"] == "ollama"
    assert body["answer"] == "Check the readiness probe."
    assert body["ticket"] is None  # not an incident
    assert body["request_id"] == "test-req-1"
    assert response.headers["X-Request-ID"] == "test-req-1"


def test_issue_question_creates_ticket(monkeypatch):
    monkeypatch.setattr(llm, "call_ollama", fake_ollama_ok)
    before = metric_value("tickets_created_total", {})

    response = client.post("/ask", json={"question": "Payments API is down with errors"})

    assert response.status_code == 200
    assert response.json()["ticket"]["id"].startswith("TCK-")
    assert metric_value("tickets_created_total", {}) == before + 1


def test_empty_question_returns_clean_422():
    before = metric_value("app_errors_total", {"type": "validation_error"})

    response = client.post("/ask", json={"question": "   "})

    assert response.status_code == 422
    body = response.json()
    assert body["error"] == "validation_error"
    assert body["details"][0]["field"] == "question"
    assert body["request_id"]
    assert metric_value("app_errors_total", {"type": "validation_error"}) == before + 1


def test_llm_down_falls_back_to_mock(monkeypatch):
    monkeypatch.setattr(llm, "call_ollama", fake_ollama_down)
    before = metric_value("app_errors_total", {"type": "llm_connection_error"})

    response = client.post("/ask", json={"question": "Why is my pod restarting?"})

    assert response.status_code == 200
    assert response.json()["answer_source"] == "mock"
    assert metric_value("app_errors_total", {"type": "llm_connection_error"}) == before + 1


def test_llm_down_without_fallback_returns_503(monkeypatch):
    monkeypatch.setattr(llm, "call_ollama", fake_ollama_down)
    monkeypatch.setattr(settings, "enable_mock_fallback", False)
    before = metric_value("app_errors_total", {"type": "llm_unavailable"})

    response = client.post("/ask", json={"question": "Is the cluster healthy?"})

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "30"
    assert response.json()["error"] == "llm_unavailable"
    assert metric_value("app_errors_total", {"type": "llm_unavailable"}) == before + 1


def test_metrics_endpoint_exposes_prometheus_format():
    client.get("/health")

    response = client.get("/metrics")

    assert response.status_code == 200
    assert "http_requests_total" in response.text
    assert "llm_request_duration_seconds" in response.text