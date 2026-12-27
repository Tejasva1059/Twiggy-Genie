"""Official Python MCP SDK server exposing the seven authenticated Group Ordering tools at /mcp-group."""
import json
from typing import Any
from pydantic import Field, StrictBool, StrictInt, StrictStr
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from app.core.config import settings
from app.core.errors import CommerceError
from app.models.group import (
    GroupCartItemRequest,
    GroupCheckoutPreview,
    GroupCreateRequest,
    GroupOrderView,
    GroupPlaceOrderResponse,
)
from app.services.commerce import uid
from app.services.group_orders import (
    create_group_order as svc_create_group_order,
    get_group_order as svc_get_group_order,
    list_user_groups as svc_list_user_groups,
    lock_group_cart as svc_lock_group_cart,
    mutate_group_cart as svc_mutate_group_cart,
    place_group_order as svc_place_group_order,
    preview_group_order as svc_preview_group_order,
)

group_mcp_server = FastMCP(
    "TwiggyGroup",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["localhost:*", "127.0.0.1:*", settings.public_host],
        allowed_origins=[
            "http://localhost:*",
            "http://127.0.0.1:*",
            f"https://{settings.public_host}",
            f"http://{settings.public_host}",
        ],
    ),
)
group_mcp_server.settings.streamable_http_path = "/"


def _raise_group_mcp_error(exc: CommerceError) -> None:
    payload = {"error": exc.message, "code": exc.code}
    if exc.details:
        payload["details"] = exc.details
    raise ValueError(json.dumps(payload))


@group_mcp_server.tool()
async def create_group_order(
    name: StrictStr = Field(min_length=1, max_length=80, description="Group order name."),
    group_budget: StrictInt = Field(gt=0, le=100000, description="Total group budget in INR."),
    restaurant_id: StrictStr | None = Field(default=None, description="Optional restaurant ID."),
    max_participants: StrictInt = Field(default=10, ge=2, le=50, description="Maximum participants."),
) -> dict[str, Any]:
    """Create an authenticated group order and return its shareable invite URL."""
    try:
        return svc_create_group_order(
            uid.get(),
            GroupCreateRequest(
                name=name,
                group_budget=group_budget,
                restaurant_id=restaurant_id,
                max_participants=max_participants,
            ),
        )
    except CommerceError as exc:
        _raise_group_mcp_error(exc)


@group_mcp_server.tool()
async def view_group_order(
    group_id: StrictStr | None = Field(default=None, description="Group ID (defaults to latest active group)."),
) -> GroupOrderView:
    """View a group order's participants, member-wise subtotals, items, and status."""
    try:
        user_id = uid.get()
        if group_id:
            return svc_get_group_order(user_id, group_id)
        groups = svc_list_user_groups(user_id)
        if not groups:
            raise CommerceError("GROUP_NOT_FOUND", "No active group orders found", status_code=404)
        return groups[0]
    except CommerceError as exc:
        _raise_group_mcp_error(exc)


@group_mcp_server.tool()
async def add_to_group_cart(
    group_id: StrictStr = Field(min_length=1, description="Group order ID."),
    dish_id: StrictStr = Field(min_length=1, description="Official dish ID."),
    quantity: StrictInt = Field(default=1, ge=1, le=20, description="Positive quantity to add."),
    is_shared: StrictBool = Field(default=False, description="Whether dish is shared across participants."),
    expected_version: StrictInt | None = Field(default=None, description="Optional optimistic cart version."),
) -> GroupOrderView:
    """Add an eligible dish to the authenticated user's group cart (or shared across members)."""
    try:
        return svc_mutate_group_cart(
            uid.get(),
            group_id,
            GroupCartItemRequest(
                dish_id=dish_id,
                quantity=quantity,
                mode="add",
                is_shared=is_shared,
                expected_version=expected_version,
            ),
        )
    except CommerceError as exc:
        _raise_group_mcp_error(exc)


@group_mcp_server.tool()
async def update_group_cart(
    group_id: StrictStr = Field(min_length=1, description="Group order ID."),
    dish_id: StrictStr = Field(min_length=1, description="Official dish ID."),
    quantity: StrictInt = Field(ge=0, le=20, description="Exact quantity (0 removes item)."),
    item_id: StrictInt | None = Field(default=None, description="Optional stable cart row ID."),
    expected_version: StrictInt | None = Field(default=None, description="Optional optimistic cart version."),
) -> GroupOrderView:
    """Update quantity or remove an item in the group cart with authorization & version checks."""
    try:
        return svc_mutate_group_cart(
            uid.get(),
            group_id,
            GroupCartItemRequest(
                dish_id=dish_id,
                quantity=quantity,
                mode="set",
                item_id=item_id,
                expected_version=expected_version,
            ),
        )
    except CommerceError as exc:
        _raise_group_mcp_error(exc)


@group_mcp_server.tool()
async def lock_group_order(
    group_id: StrictStr = Field(min_length=1, description="Group order ID."),
    locked: StrictBool = Field(default=True, description="True to lock, False to unlock."),
) -> GroupOrderView:
    """Lock or unlock the group cart (owner only)."""
    try:
        return svc_lock_group_cart(uid.get(), group_id, locked)
    except CommerceError as exc:
        _raise_group_mcp_error(exc)


@group_mcp_server.tool()
async def preview_group_order(
    group_id: StrictStr = Field(min_length=1, description="Group order ID."),
) -> GroupCheckoutPreview:
    """Generate an authoritative group checkout preview and confirmation ID (owner only)."""
    try:
        return svc_preview_group_order(uid.get(), group_id)
    except CommerceError as exc:
        _raise_group_mcp_error(exc)


@group_mcp_server.tool()
async def place_group_order(
    group_id: StrictStr = Field(min_length=1, description="Group order ID."),
    confirmation_id: StrictStr = Field(min_length=1, description="Confirmation ID from preview_group_order."),
) -> GroupPlaceOrderResponse:
    """Place the group order (owner only; requires two-stage confirmation above INR 2000)."""
    try:
        return svc_place_group_order(uid.get(), group_id, confirmation_id)
    except CommerceError as exc:
        _raise_group_mcp_error(exc)


group_mcp_http_app = group_mcp_server.streamable_http_app()
