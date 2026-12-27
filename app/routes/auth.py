"""Authentication and session routes."""
from fastapi import APIRouter, Request
from app.models.domain import Login, Profile, Signup
from app.services.auth import (
    create_eval_user,
    login_user,
    logout_all_sessions,
    logout_current_session,
    signup_user,
)
from app.services.commerce import uid

router = APIRouter(tags=["auth"])


@router.post("/api/eval/token")
async def eval_token(p: Profile):
    return await create_eval_user(p)


@router.post("/api/signup")
async def signup(p: Signup):
    return await signup_user(p)


@router.post("/api/login")
async def login(p: Login, request: Request):
    client_ip = request.client.host if request.client else "unknown"
    return await login_user(p, client_ip=client_ip)


@router.post("/api/logout")
async def logout(request: Request):
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.startswith("Bearer ") else ""
    return logout_current_session(token)


@router.post("/api/logout-all")
async def logout_all():
    return logout_all_sessions(uid.get())
