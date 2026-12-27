"""Official Python MCP SDK server exposing the eight mandatory commerce tools over Streamable HTTP."""
import json
from typing import Literal
from pydantic import Field, StrictBool, StrictFloat, StrictInt, StrictStr
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from app.core.config import settings
from app.core.errors import CommerceError
from app.models.domain import Cart, CartItemInput, Menu, Order, Results
from app.services.commerce import (
    add_to_cart as svc_add_to_cart,
    cancel_order as svc_cancel_order,
    get_menu as svc_get_menu,
    place_order as svc_place_order,
    preview_order as svc_preview_order,
    search_restaurants as svc_search_restaurants,
    track_order as svc_track_order,
    view_cart as svc_view_cart,
)

mcp_server = FastMCP(
    "Twiggy",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[
            "localhost:*",
            "127.0.0.1:*",
            settings.public_host,
        ],
        allowed_origins=[
            "http://localhost:*",
            "http://127.0.0.1:*",
            f"https://{settings.public_host}",
        ],
    ),
)


def _raise_mcp_error(exc: CommerceError) -> None:
    payload = {"code": exc.code, "error": exc.message, **exc.details}
    raise ValueError(json.dumps(payload)) from exc


@mcp_server.tool()
async def search_restaurants(
    query: StrictStr = Field(default="", description="Dish, restaurant, or cuisine search text."),
    cuisine: StrictStr = Field(default="", description="Filter by cuisine name."),
    veg: StrictBool = Field(default=False, description="Require vegetarian dishes."),
    max_price: StrictInt | None = Field(default=None, gt=0, description="Inclusive maximum dish price in INR."),
    min_rating: StrictInt | StrictFloat = Field(default=0, ge=0, le=5, description="Minimum restaurant rating (0-5)."),
    max_eta: StrictInt | None = Field(default=None, gt=0, description="Maximum delivery ETA in minutes."),
    min_spice: StrictInt = Field(default=0, ge=0, le=5, description="Minimum spice level (0-5)."),
    max_spice: StrictInt = Field(default=5, ge=0, le=5, description="Maximum spice level (0-5)."),
    avoid: StrictStr = Field(default="", description="Comma/space-separated allergens to exclude."),
    jain: StrictBool = Field(default=False, description="Require Jain-friendly vegetarian dishes."),
    min_price: StrictInt | None = Field(default=None, gt=0, description="Inclusive minimum dish price in INR."),
    strict_max_price: StrictInt | None = Field(default=None, gt=0, description="Exclusive upper price bound (< strict_max_price)."),
    min_dish_rating: StrictInt | StrictFloat = Field(default=0, ge=0, le=5, description="Minimum dish rating (0-5)."),
    quantity: StrictInt = Field(default=1, ge=1, le=99, description="Intended order quantity for remaining-budget filtering."),
    sort_by: Literal[
        "relevance",
        "price_asc",
        "price_desc",
        "restaurant_rating",
        "dish_rating",
        "eta",
        "distance",
    ] = Field(default="relevance", description="Deterministic sort order."),
    limit: StrictInt = Field(default=20, ge=1, le=50, description="Maximum restaurants to return (1-50)."),
    offset: StrictInt = Field(default=0, ge=0, description="Pagination offset."),
    replace_id: StrictStr | None = Field(default=None, description="Existing cart dish ID being replaced."),
    persist_order_constraints: StrictBool = Field(
        default=False,
        description="Set true to persist avoid/diet/spending limit for the active order.",
    ),
    max_order_total: StrictInt | None = Field(
        default=None,
        gt=0,
        description="Explicit maximum total for the current order when persist_order_constraints=true.",
    ),
) -> Results:
    """Search open restaurants in the caller's city. Prices in INR, ETA in minutes. Matches include dish IDs."""
    try:
        if min_spice > max_spice:
            raise CommerceError("INVALID_FILTER", "min_spice cannot exceed max_spice")
        if min_price is not None and max_price is not None and min_price > max_price:
            raise CommerceError("INVALID_FILTER", "min_price cannot exceed max_price")
        return await svc_search_restaurants(
            query=query,
            cuisine=cuisine,
            veg=veg,
            max_price=max_price,
            min_rating=float(min_rating),
            max_eta=max_eta,
            min_spice=min_spice,
            max_spice=max_spice,
            avoid=avoid,
            jain=jain,
            min_price=min_price,
            strict_max_price=strict_max_price,
            min_dish_rating=float(min_dish_rating),
            quantity=quantity,
            sort_by=sort_by,
            limit=limit,
            offset=offset,
            replace_id=replace_id,
            persist_order_constraints=persist_order_constraints,
            max_order_total=max_order_total,
        )
    except CommerceError as exc:
        _raise_mcp_error(exc)


@mcp_server.tool()
async def get_menu(
    restaurant_id: StrictStr = Field(min_length=1, description="Official restaurant ID (e.g. R001)."),
) -> Menu:
    """List eligible dishes at this restaurant."""
    try:
        return await svc_get_menu(restaurant_id=restaurant_id)
    except CommerceError as exc:
        _raise_mcp_error(exc)


@mcp_server.tool()
async def view_cart(
    include_history: StrictBool = Field(
        default=False,
        description="Set true to include recent non-cancelled orders for reordering.",
    ),
) -> Cart:
    """Read your current cart, totals, active constraints, and optional non-cancelled order history."""
    try:
        return await svc_view_cart(include_history=include_history)
    except CommerceError as exc:
        _raise_mcp_error(exc)


@mcp_server.tool()
async def add_to_cart(
    dish_id: StrictStr = Field(default="", description="Official dish ID (e.g. D0001)."),
    quantity: StrictInt = Field(default=1, ge=0, le=99, description="Quantity (0 removes when mode='set')."),
    mode: Literal["add", "set"] = Field(default="add", description="'add' increments; 'set' sets exact quantity."),
    replace_id: StrictStr | None = Field(default=None, description="Existing cart dish ID to replace atomically."),
    budget_approval_id: StrictStr | None = Field(
        default=None,
        description="Single-use approval ID from BUDGET_APPROVAL_REQUIRED after explicit user consent.",
    ),
    clear: StrictBool = Field(default=False, description="Set true to clear the entire cart."),
    items: list[CartItemInput] | None = Field(
        default=None,
        description="Optional list of {dish_id, quantity} items from the same restaurant to add atomically.",
    ),
) -> Cart:
    """Add/update/remove/replace items, batch-add multiple items atomically, clear cart, or apply budget_approval_id."""
    try:
        return await svc_add_to_cart(
            dish_id=dish_id,
            quantity=quantity,
            mode=mode,
            replace_id=replace_id,
            budget_approval_id=budget_approval_id,
            clear=clear,
            items=[i.model_dump() for i in items] if items is not None else None,
        )
    except CommerceError as exc:
        _raise_mcp_error(exc)


@mcp_server.tool()
async def preview_order() -> Cart:
    """Review cart and generate a single-use 5-minute confirmation_id before asking for consent."""
    try:
        return await svc_preview_order()
    except CommerceError as exc:
        _raise_mcp_error(exc)


@mcp_server.tool()
async def place_order(
    confirmation_id: StrictStr = Field(min_length=1, description="Confirmation ID returned by preview_order."),
) -> Order | Cart:
    """Place order only after explicit user consent. Above INR 2000 first returns a second confirmation challenge."""
    try:
        return await svc_place_order(confirmation_id=confirmation_id)
    except CommerceError as exc:
        _raise_mcp_error(exc)


@mcp_server.tool()
async def track_order(
    order_id: StrictStr = Field(min_length=1, description="Order ID returned by place_order."),
) -> Order:
    """Check your order's simulated status and cancellation eligibility."""
    try:
        return await svc_track_order(order_id=order_id)
    except CommerceError as exc:
        _raise_mcp_error(exc)


@mcp_server.tool()
async def cancel_order(
    order_id: StrictStr = Field(min_length=1, description="Order ID to cancel before preparation begins."),
) -> Order:
    """Cancel an order before preparation begins (PLACED or ACCEPTED only)."""
    try:
        return await svc_cancel_order(order_id=order_id)
    except CommerceError as exc:
        _raise_mcp_error(exc)


mcp_http_app = mcp_server.streamable_http_app()
