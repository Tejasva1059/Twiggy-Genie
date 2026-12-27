"""Health and readiness probe endpoints."""
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from app.database.db import db_manager
from app.services.catalog import catalog, restaurants

router = APIRouter(tags=["health"])


@router.get("/health")
async def health():
    return {"status": "ok"}


@router.get("/ready")
async def ready():
    try:
        db_manager.fetchone("SELECT 1")
    except Exception:
        return JSONResponse(
            {"status": "not_ready", "reason": "database_unavailable"}, status_code=503
        )
    if len(restaurants) != 120 or len(catalog) != 3000:
        return JSONResponse(
            {"status": "not_ready", "reason": "catalog_incomplete"}, status_code=503
        )
    return {
        "status": "ready",
        "restaurants": len(restaurants),
        "dishes": len(catalog),
    }
