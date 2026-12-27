"""Twiggy Genie application entrypoint."""
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
import httpx

from genie import vocabulary
from app.core.config import settings
from app.core.errors import CommerceError
from app.core.logging import logger
from app.database.db import db_manager
from app.database.migrations import run_migrations
from app.mcp.group_server import group_mcp_http_app
from app.mcp.server import mcp_http_app, mcp_server as m
from app.middleware.auth import BearerAuthMiddleware
from app.models.domain import Cart, Order, Profile
from app.routes.auth import router as auth_router
from app.routes.chat import router as chat_router
from app.routes.commerce import router as commerce_router
from app.routes.conversations import router as conversations_router
from app.routes.groups import router as groups_router
from app.routes.health import router as health_router
from app.routes.preferences import router as preferences_router
from app.routes.profile import router as profile_router
from app.services.auth import create_user_sync as create
from app.services.catalog import catalog, restaurants
from app.services.commerce import (
    add_to_cart,
    cancel_order,
    get_menu,
    place_order,
    preview_order,
    search_restaurants,
    track_order,
    uid,
    view_cart,
)

# Run non-destructive schema migrations on startup
run_migrations(db_manager)
db = db_manager.conn

# Populate Genie rule-based vocabulary with official dish names
vocabulary.update(d.name.lower() for d in catalog.values())


@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    app_instance.state.mcp_transport = httpx.AsyncHTTPTransport(retries=1)
    async with mcp_http_app.router.lifespan_context(app_instance):
        async with group_mcp_http_app.router.lifespan_context(app_instance):
            logger.info("Twiggy Genie started (restaurants=%d, dishes=%d)", len(restaurants), len(catalog))
            yield
    await app_instance.state.mcp_transport.aclose()


api = FastAPI(title="Twiggy Genie", lifespan=lifespan)

if settings.cors_origins:
    api.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


_FRONTEND_DIST = Path("frontend/dist")
_FRONTEND_ASSETS = _FRONTEND_DIST / "assets"
if _FRONTEND_ASSETS.is_dir():
    api.mount("/assets", StaticFiles(directory=str(_FRONTEND_ASSETS)), name="frontend-assets")


@api.get("/")
async def home():
    built_index = _FRONTEND_DIST / "index.html"
    if built_index.is_file():
        return FileResponse(str(built_index))
    return FileResponse("index.html")


api.include_router(health_router)
api.include_router(auth_router)
api.include_router(profile_router)
api.include_router(commerce_router)
api.include_router(conversations_router)
api.include_router(groups_router)
api.include_router(preferences_router)
api.include_router(chat_router)


@api.exception_handler(CommerceError)
async def commerce_error_handler(request: Request, exc: CommerceError):
    body = {"error": exc.message, "message": exc.message, "code": exc.code, "details": exc.details}
    if isinstance(exc.details, dict) and "conflicting_dish_ids" in exc.details:
        body["conflicting_dish_ids"] = exc.details["conflicting_dish_ids"]
    return JSONResponse(body, status_code=exc.status_code)


@api.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError):
    msg = str(exc)
    status = 404 if msg.startswith("Unknown ") else 400
    return JSONResponse({"error": msg}, status_code=status)


@api.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        {"error": "Validation error", "detail": jsonable_encoder(exc.errors())},
        status_code=422,
    )


@api.exception_handler(HTTPException)
async def http_error_handler(request: Request, exc: HTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


@api.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    logger.error("Unhandled error on %s: %s", request.url.path, type(exc).__name__)
    return JSONResponse({"error": "Internal server error"}, status_code=500)


_grp_route = group_mcp_http_app.routes[0]
api.add_route("/mcp-group", _grp_route.endpoint, methods=list(_grp_route.methods or ["GET", "POST", "DELETE"]))
api.mount("/", mcp_http_app)

app = BearerAuthMiddleware(api)
