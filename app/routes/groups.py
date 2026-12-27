"""Authenticated REST and SSE routes for Phase 8B Group Ordering."""
import asyncio
import json
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from app.models.group import (
    GroupBudgetUpdateRequest,
    GroupCartItemRequest,
    GroupCheckoutConfirmRequest,
    GroupCheckoutPreview,
    GroupCreateRequest,
    GroupInviteCreateRequest,
    GroupJoinRequest,
    GroupLockRequest,
    GroupOrderView,
    GroupPlaceOrderResponse,
)
from app.services.commerce import uid
from app.services.group_orders import (
    cancel_group,
    create_group_invitation,
    create_group_order,
    get_group_order,
    is_group_member,
    join_group_by_token,
    leave_group,
    list_user_groups,
    lock_group_cart,
    mutate_group_cart,
    place_group_order,
    preview_group_order,
    remove_group_member,
    revoke_group_invitation,
    subscribe_group,
    unsubscribe_group,
    update_group_budget,
)

router = APIRouter(tags=["groups"])


@router.post("/api/groups")
async def create_group_route(body: GroupCreateRequest):
    return create_group_order(uid.get(), body)


@router.get("/api/groups", response_model=list[GroupOrderView])
async def list_groups_route():
    return list_user_groups(uid.get())


@router.post("/api/groups/join", response_model=GroupOrderView)
async def join_group_route(body: GroupJoinRequest):
    return join_group_by_token(uid.get(), body.invite_token)


@router.get("/api/groups/{group_id}", response_model=GroupOrderView)
async def get_group_route(group_id: str):
    return get_group_order(uid.get(), group_id)


@router.post("/api/groups/{group_id}/invitations")
async def create_invite_route(group_id: str, body: GroupInviteCreateRequest):
    return create_group_invitation(uid.get(), group_id, body)


@router.delete("/api/groups/{group_id}/invitations/{invite_id}", response_model=GroupOrderView)
async def revoke_invite_route(group_id: str, invite_id: str):
    return revoke_group_invitation(uid.get(), group_id, invite_id)


@router.post("/api/groups/{group_id}/cart", response_model=GroupOrderView)
async def mutate_group_cart_route(group_id: str, body: GroupCartItemRequest):
    return mutate_group_cart(uid.get(), group_id, body)


@router.post("/api/groups/{group_id}/lock", response_model=GroupOrderView)
async def lock_group_route(group_id: str, body: GroupLockRequest):
    return lock_group_cart(uid.get(), group_id, body.locked)


@router.patch("/api/groups/{group_id}/budget", response_model=GroupOrderView)
async def update_group_budget_route(group_id: str, body: GroupBudgetUpdateRequest):
    return update_group_budget(uid.get(), group_id, body.group_budget)


@router.delete("/api/groups/{group_id}/members/{member_uid}", response_model=GroupOrderView)
async def remove_member_route(group_id: str, member_uid: int):
    return remove_group_member(uid.get(), group_id, member_uid)


@router.post("/api/groups/{group_id}/leave")
async def leave_group_route(group_id: str):
    return leave_group(uid.get(), group_id)


@router.post("/api/groups/{group_id}/cancel", response_model=GroupOrderView)
async def cancel_group_route(group_id: str):
    return cancel_group(uid.get(), group_id)


@router.post("/api/groups/{group_id}/preview", response_model=GroupCheckoutPreview)
async def preview_group_route(group_id: str):
    return preview_group_order(uid.get(), group_id)


@router.post("/api/groups/{group_id}/place_order", response_model=GroupPlaceOrderResponse)
async def place_group_order_route(group_id: str, body: GroupCheckoutConfirmRequest):
    return place_group_order(uid.get(), group_id, body.confirmation_id)


@router.get("/api/groups/{group_id}/events")
async def group_events_stream(group_id: str, request: Request):
    """Authenticated SSE stream for real-time group cart and membership synchronization."""
    user_id = uid.get()
    # Validate membership before opening stream
    get_group_order(user_id, group_id)
    q = subscribe_group(group_id)

    async def event_gen():
        try:
            yield f"data: {json.dumps({'event': 'connected', 'group_id': group_id})}\n\n"
            while True:
                if await request.is_disconnected() or not is_group_member(user_id, group_id):
                    if not is_group_member(user_id, group_id):
                        yield f"data: {json.dumps({'event': 'access_revoked', 'group_id': group_id})}\n\n"
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15.0)
                    if not is_group_member(user_id, group_id):
                        yield f"data: {json.dumps({'event': 'access_revoked', 'group_id': group_id})}\n\n"
                        break
                    yield f"data: {json.dumps(ev)}\n\n"
                except asyncio.TimeoutError:
                    if not is_group_member(user_id, group_id):
                        yield f"data: {json.dumps({'event': 'access_revoked', 'group_id': group_id})}\n\n"
                        break
                    yield ": keepalive\n\n"
        finally:
            unsubscribe_group(group_id, q)

    return StreamingResponse(event_gen(), media_type="text/event-stream")
