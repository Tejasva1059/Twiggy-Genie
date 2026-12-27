"""User preference memory REST endpoints."""
from fastapi import APIRouter
from app.models.domain import Preferences, PreferencesUpdate
from app.services.commerce import uid
from app.services.preferences import (
    delete_preferences,
    get_preferences,
    update_preferences,
)

router = APIRouter(tags=["preferences"])


@router.get("/api/preferences", response_model=Preferences)
async def get_user_preferences():
    return get_preferences(uid.get())


@router.patch("/api/preferences", response_model=Preferences)
async def patch_user_preferences(patch: PreferencesUpdate):
    return update_preferences(uid.get(), patch)


@router.delete("/api/preferences")
async def clear_user_preferences():
    return delete_preferences(uid.get())
