"""Structured commerce business errors compatible with ValueError and MCP."""
from typing import Any


class CommerceError(ValueError):
    """Structured domain error carrying a machine-readable code, HTTP status, and details."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ):
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}
        super().__init__(f"[{code}] {message}")
