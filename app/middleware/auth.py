"""ASGI Bearer authentication middleware."""
from fastapi import Request
from fastapi.responses import JSONResponse
from app.services.auth import authenticate_bearer
from app.services.commerce import uid

_PUBLIC_PATHS = frozenset(
    {
        "/",
        "/health",
        "/ready",
        "/api/signup",
        "/api/login",
        "/api/eval/token",
    }
)


class BearerAuthMiddleware:
    """Enforce per-user Bearer token authentication on protected routes and /mcp."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            method = scope.get("method", "GET")
            path = scope.get("path", "")
            if (
                method != "OPTIONS"
                and path not in _PUBLIC_PATHS
                and not (method == "GET" and path.startswith("/assets/"))
            ):
                auth = Request(scope).headers.get("authorization", "")
                token = auth[7:] if auth.startswith("Bearer ") else ""
                user_id = authenticate_bearer(token)
                if user_id is None:
                    resp = JSONResponse(
                        {"error": "Unauthorized"},
                        status_code=401,
                        headers={"WWW-Authenticate": "Bearer"},
                    )
                    await resp(scope, receive, send)
                    return
                uid.set(user_id)
        await self.app(scope, receive, send)
