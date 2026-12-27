"""REST commerce routes, cart helpers, order constraints, two-step budget approval, and order history."""
import asyncio
import json
import os
import time
from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from app.models.domain import (
    BudgetApprovalRequest,
    BudgetOverrideResponse,
    BudgetProposalRequest,
    BudgetProposalResponse,
    Cart,
    Order,
    OrderConstraintsRequest,
    OrderConstraintsResponse,
    OrderHistoryResponse,
    ReviseSpendingLimitRequest,
)
from app.services.commerce import (
    add_to_cart,
    approve_budget_proposal,
    cancel_order,
    clear_cart,
    get_menu,
    get_order_for_viewer,
    list_orders,
    place_order,
    preview_order,
    propose_budget,
    revise_order_spending_limit,
    search_restaurants,
    set_order_constraints,
    track_order,
    uid,
    view_cart,
)

router = APIRouter(tags=["commerce"])


class PlaceOrderRequest(BaseModel):
    confirmation_id: str = Field(min_length=1, max_length=256)


@router.post("/api/place_order")
async def place_order_route(body: PlaceOrderRequest):
    """Place an order using a JSON body so confirmation IDs never appear in URL query strings."""
    return await place_order(body.confirmation_id)


@router.post("/api/cart/clear", response_model=Cart)
async def clear_cart_route():
    return await clear_cart()


@router.post("/api/cart/revalidate", response_model=Cart)
async def revalidate_cart_route():
    return await view_cart()


@router.post("/api/budget/propose", response_model=BudgetProposalResponse)
async def budget_propose_route(body: BudgetProposalRequest):
    return await propose_budget(body.dish_id, body.quantity, body.mode, body.replace_id)


@router.post("/api/budget/approve", response_model=BudgetOverrideResponse)
async def budget_approve_route(body: BudgetApprovalRequest):
    return await approve_budget_proposal(body.budget_approval_id)


@router.post("/api/budget/override", response_model=BudgetOverrideResponse)
async def budget_override_route(body: BudgetApprovalRequest):
    """Requires a verified budget_approval_id from Step A; unverified max_amount overrides are rejected."""
    return await approve_budget_proposal(body.budget_approval_id)


@router.post("/api/order-context/constraints", response_model=OrderConstraintsResponse)
async def set_order_constraints_route(body: OrderConstraintsRequest):
    return await set_order_constraints(
        avoid=body.avoid, diet=body.diet, max_total=body.max_total
    )


@router.post("/api/order-context/revise-limit", response_model=OrderConstraintsResponse)
async def revise_limit_route(body: ReviseSpendingLimitRequest):
    """Deliberate authenticated workflow to revise an explicit current-order spending limit."""
    return await revise_order_spending_limit(body.max_total)


@router.post("/api/order-context/abandon", response_model=Cart)
async def abandon_order_context_route():
    return await clear_cart()


@router.get("/api/orders", response_model=OrderHistoryResponse)
async def list_orders_route(
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
):
    return await list_orders(limit=limit, offset=offset)


@router.get("/api/orders/{order_id}", response_model=Order)
async def get_order_route(order_id: str):
    return await track_order(order_id)


_READABLE_STATUS = {
    "PLACED": "Your order has been placed.",
    "ACCEPTED": "Your order has been accepted.",
    "PREPARING": "The restaurant is preparing your food.",
    "OUT_FOR_DELIVERY": "Your order is out for delivery.",
    "DELIVERED": "Your order has been delivered.",
    "CANCELLED": "Your order has been cancelled.",
}


@router.get("/api/orders/{order_id}/events")
async def order_events_stream(order_id: str, request: Request):
    """Authenticated SSE stream for real-time order lifecycle tracking."""
    user_id = uid.get()
    initial = get_order_for_viewer(user_id, order_id)

    try:
        stage_sec = max(0.2, float(os.getenv("ORDER_STAGE_SECONDS", "15")))
    except ValueError:
        stage_sec = 15.0
    try:
        hb_sec = max(1.0, float(os.getenv("ORDER_SSE_HEARTBEAT_SECONDS", "15")))
    except ValueError:
        hb_sec = 15.0
    poll_interval = min(1.0, max(0.15, stage_sec / 2.0))

    def _event_payload(o: Order) -> str:
        payload = {
            "event": "order_status",
            "order_id": o.order_id,
            "status": o.status,
            "eta_minutes": o.estimated_delivery_time,
            "timestamp": time.time(),
            "readable_message": _READABLE_STATUS.get(o.status, o.status),
            "cancellable": o.cancellable,
            "is_group_order": o.is_group_order,
            "is_owner": o.is_owner,
            "delivery_address": o.delivery_address,
        }
        return f"data: {json.dumps(payload)}\n\n"

    async def event_gen():
        last_status = initial.status
        last_hb = time.time()
        yield _event_payload(initial)
        if last_status in ("DELIVERED", "CANCELLED"):
            return

        while True:
            await asyncio.sleep(poll_interval)
            if await request.is_disconnected():
                break
            try:
                cur = get_order_for_viewer(user_id, order_id)
            except Exception:
                break
            if cur.status != last_status:
                last_status = cur.status
                yield _event_payload(cur)
                if cur.status in ("DELIVERED", "CANCELLED"):
                    break
            now = time.time()
            if now - last_hb >= hb_sec:
                last_hb = now
                yield ": keepalive\n\n"

    return StreamingResponse(event_gen(), media_type="text/event-stream")


for _fn in (
    search_restaurants,
    get_menu,
    view_cart,
    add_to_cart,
    preview_order,
    track_order,
    cancel_order,
):
    router.post("/api/" + _fn.__name__)(_fn)
