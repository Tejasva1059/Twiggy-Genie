"""Pydantic models for Phase 8B Secure Group Ordering and Shared Cart."""
from typing import Any, Literal
from pydantic import BaseModel, Field


GroupStatus = Literal["OPEN", "LOCKED", "ORDERED", "CANCELLED", "EXPIRED"]


class GroupCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    group_budget: int = Field(gt=0, le=100000)
    restaurant_id: str | None = None
    ttl_minutes: int = Field(default=120, ge=5, le=1440)
    max_participants: int = Field(default=10, ge=2, le=50)


class GroupInviteCreateRequest(BaseModel):
    max_participants: int = Field(default=10, ge=2, le=50)
    ttl_minutes: int = Field(default=120, ge=5, le=1440)


class GroupJoinRequest(BaseModel):
    invite_token: str = Field(min_length=8, max_length=256)


class GroupCartItemRequest(BaseModel):
    dish_id: str = Field(min_length=1, max_length=32)
    quantity: int = Field(default=1, ge=0, le=20)
    mode: Literal["add", "set"] = "add"
    item_id: int | None = None
    intended_uid: int | None = None
    is_shared: bool = False
    shared_with: list[int] | None = None
    expected_version: int | None = None


class GroupBudgetUpdateRequest(BaseModel):
    group_budget: int = Field(gt=0, le=100000)


class GroupLockRequest(BaseModel):
    locked: bool


class GroupCheckoutConfirmRequest(BaseModel):
    confirmation_id: str = Field(min_length=1, max_length=256)


class GroupMemberView(BaseModel):
    uid: int
    display_name: str
    role: Literal["owner", "member"]
    joined_at: float
    subtotal: int = 0


class GroupCartItemView(BaseModel):
    id: int
    dish_id: str
    name: str
    price: int
    diet: str
    jain_friendly: bool
    spice: int
    allergens: list[str]
    quantity: int
    line_total: int
    intended_uid: int
    intended_name: str
    is_shared: bool = False
    shared_with: list[int] = Field(default_factory=list)


class GroupInviteView(BaseModel):
    invite_id: str
    max_participants: int
    revoked: bool
    expires_at: float
    created_at: float


class GroupActivityView(BaseModel):
    id: int
    event_type: str
    summary: str
    created_at: float


class GroupOrderView(BaseModel):
    group_id: str
    name: str
    owner_uid: int
    viewer_uid: int = 0
    is_owner: bool
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    city: str
    group_budget: int
    remaining_budget: int
    status: GroupStatus
    cart_version: int
    total: int
    eta_minutes: int = 0
    order_id: str | None = None
    delivery_address: str | None = None
    created_at: float
    expires_at: float
    members: list[GroupMemberView] = Field(default_factory=list)
    items: list[GroupCartItemView] = Field(default_factory=list)
    invitations: list[GroupInviteView] = Field(default_factory=list)
    activity: list[GroupActivityView] = Field(default_factory=list)


class GroupCheckoutPreview(BaseModel):
    group_id: str
    confirmation_id: str
    requires_second_confirmation: bool = False
    restaurant_id: str
    restaurant_name: str
    participants: list[GroupMemberView]
    items: list[GroupCartItemView]
    total: int
    eta_minutes: int
    delivery_address: str | None = None
    cart_version: int
    expires_at: float


class GroupPlaceOrderResponse(BaseModel):
    group_id: str
    status: str
    order_id: str | None = None
    confirmation_id: str | None = None
    requires_second_confirmation: bool = False
    total: int
    message: str
