"""Profile management routes."""
from fastapi import APIRouter
from app.models.domain import Profile, ProfileUpdate, ProfileUpdateResponse
from app.services.commerce import uid
from app.services.profile import load_profile, update_profile

router = APIRouter(tags=["profile"])


@router.get("/api/profile", response_model=Profile)
async def get_profile():
    return load_profile(uid.get())


@router.patch("/api/profile", response_model=ProfileUpdateResponse)
async def patch_profile(patch: ProfileUpdate):
    return update_profile(uid.get(), patch)
