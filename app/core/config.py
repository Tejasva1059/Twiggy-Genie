"""Application configuration loaded from environment variables and local .env."""
import os
from dotenv import load_dotenv

# Load local .env without overwriting existing system environment variables
load_dotenv(override=False)


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return int(raw)


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return float(raw)


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


class Settings:
    """Runtime configuration for Twiggy Genie."""

    @property
    def db_path(self) -> str:
        return os.getenv("DB", "twiggy.db")

    @property
    def mcp_url(self) -> str:
        return os.getenv("MCP_URL", "http://127.0.0.1:8000/mcp")

    @property
    def public_host(self) -> str:
        return os.getenv("PUBLIC_HOST", "localhost")

    @property
    def sqlite_busy_timeout_ms(self) -> int:
        return _int_env("SQLITE_BUSY_TIMEOUT_MS", 5000)

    @property
    def session_ttl_seconds(self) -> int:
        return _int_env("SESSION_TTL_SECONDS", 86400)

    @property
    def confirmation_ttl_seconds(self) -> int:
        return _int_env("CONFIRMATION_TTL_SECONDS", 300)

    @property
    def budget_override_ttl_seconds(self) -> int:
        return _int_env("BUDGET_OVERRIDE_TTL_SECONDS", 900)

    @property
    def delivery_speed_kmph(self) -> float:
        return _float_env("DELIVERY_SPEED_KMPH", 20.0)

    @property
    def conversation_ttl_seconds(self) -> int:
        return _int_env("CONVERSATION_TTL_SECONDS", 3600)

    @property
    def max_conversation_cache(self) -> int:
        return _int_env("MAX_CONVERSATION_CACHE", 1000)

    @property
    def login_rate_limit_max(self) -> int:
        return _int_env("LOGIN_RATE_LIMIT_MAX", 10)

    @property
    def login_rate_limit_window_seconds(self) -> int:
        return _int_env("LOGIN_RATE_LIMIT_WINDOW_SECONDS", 60)

    @property
    def cors_origins(self) -> list[str]:
        raw = os.getenv("CORS_ORIGINS", "")
        if not raw.strip():
            return []
        return [o.strip() for o in raw.split(",") if o.strip()]

    @property
    def log_level(self) -> str:
        return os.getenv("LOG_LEVEL", "INFO").upper()

    # LLM / Gemini configuration
    @property
    def llm_enabled(self) -> bool:
        return _bool_env("LLM_ENABLED", True)

    @property
    def llm_provider(self) -> str:
        return os.getenv("LLM_PROVIDER", "gemini").strip().lower()

    @property
    def gemini_api_key(self) -> str:
        return os.getenv("GEMINI_API_KEY", "").strip()

    @property
    def gemini_model(self) -> str:
        return os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").strip()

    @property
    def llm_temperature(self) -> float:
        return _float_env("LLM_TEMPERATURE", 0.2)

    @property
    def llm_max_output_tokens(self) -> int:
        return _int_env("LLM_MAX_OUTPUT_TOKENS", 2048)

    @property
    def llm_request_timeout_seconds(self) -> int:
        return _int_env("LLM_REQUEST_TIMEOUT_SECONDS", 30)

    @property
    def llm_turn_timeout_seconds(self) -> float:
        return _float_env("LLM_TURN_TIMEOUT_SECONDS", 45.0)

    @property
    def llm_max_tool_rounds(self) -> int:
        return _int_env("LLM_MAX_TOOL_ROUNDS", 8)

    @property
    def llm_max_retries(self) -> int:
        return _int_env("LLM_MAX_RETRIES", 2)

    @property
    def llm_fallback_enabled(self) -> bool:
        return _bool_env("LLM_FALLBACK_ENABLED", True)


settings = Settings()
