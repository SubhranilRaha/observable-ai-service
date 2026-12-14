import os

from dotenv import load_dotenv

# Read the .env file into environment variables (does nothing if .env is missing)
load_dotenv()


class Settings:
    """All app settings in one place, read from environment variables."""

    service_name = os.getenv("SERVICE_NAME", "observable-ai-service")
    log_level = os.getenv("LOG_LEVEL", "INFO")

    # LLM
    ollama_url = os.getenv("OLLAMA_URL", "http://localhost:11434")
    ollama_model = os.getenv("OLLAMA_MODEL", "llama3.2:3b")
    llm_timeout_seconds = float(os.getenv("LLM_TIMEOUT_SECONDS", "10"))
    use_mock_llm = os.getenv("USE_MOCK_LLM", "false").lower() == "true"
    enable_mock_fallback = os.getenv("ENABLE_MOCK_FALLBACK", "true").lower() == "true"

    # Tracing
    otel_endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")


settings = Settings()