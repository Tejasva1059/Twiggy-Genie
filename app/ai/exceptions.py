"""Sanitized AI provider exceptions."""


class AIProviderError(Exception):
    """Base error for AI provider failures (never contains credentials)."""


class AIAuthError(AIProviderError):
    """Missing or invalid provider API key."""


class AIQuotaError(AIProviderError):
    """Provider rate limit or free-tier quota exhausted."""

    def __init__(self, message: str, retry_after_seconds: float | None = None):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class AITimeoutError(AIProviderError):
    """Provider request timed out."""


class AIUnavailableError(AIProviderError):
    """Provider or model is unavailable."""
