"""Pydantic domain models and request/response schemas."""
import math
import re
from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator, model_validator

SUPPORTED_CITIES = (
    "Bengaluru",
    "Mumbai",
    "Delhi",
    "Hyderabad",
    "Chennai",
    "Pune",
)
_CITY_MAP = {c.casefold(): c for c in SUPPORTED_CITIES}

OFFICIAL_ALLERGENS = (
    "peanut",
    "tree_nut",
    "dairy",
    "gluten",
    "soy",
    "egg",
    "shellfish",
)

_ALLERGEN_ALIASES = {
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "moongphali": "peanut",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "tree-nut": "tree_nut",
    "tree-nuts": "tree_nut",
    "tree_nuts": "tree_nut",
    "almond": "tree_nut",
    "almonds": "tree_nut",
    "cashew": "tree_nut",
    "cashews": "tree_nut",
    "walnut": "tree_nut",
    "walnuts": "tree_nut",
    "pistachio": "tree_nut",
    "pistachios": "tree_nut",
    "hazelnut": "tree_nut",
    "hazelnuts": "tree_nut",
    "milk": "dairy",
    "lactose": "dairy",
    "paneer": "dairy",
    "cheese": "dairy",
    "butter": "dairy",
    "curd": "dairy",
    "ghee": "dairy",
    "cream": "dairy",
    "yogurt": "dairy",
    "wheat": "gluten",
    "maida": "gluten",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "tofu": "soy",
    "eggs": "egg",
    "anda": "egg",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_city(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("City must be a string")
    canonical = _CITY_MAP.get(value.strip().casefold())
    if not canonical:
        raise ValueError(
            f"Unsupported city. Choose one of: {', '.join(SUPPORTED_CITIES)}"
        )
    return canonical


def normalize_allergens(values: list[str]) -> list[str]:
    if not isinstance(values, list):
        raise ValueError("Allergens must be a list of strings")
    seen: set[str] = set()
    normalized: list[str] = []
    for item in values:
        if not isinstance(item, str):
            raise ValueError("Each allergen must be a string")
        cleaned = re.sub(r"\s+", " ", item.strip().lower())
        if not cleaned:
            continue
        mapped = _ALLERGEN_ALIASES.get(cleaned, cleaned)
        if mapped not in seen:
            seen.add(mapped)
            normalized.append(mapped)
    return normalized


def _validate_strict_positive_int(v) -> int:
    if isinstance(v, (bool, float)) or not isinstance(v, int):
        raise ValueError("Value must be an integer")
    if v <= 0:
        raise ValueError("Value must be greater than 0")
    return v


def _validate_coord(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError("Coordinate must be numeric")
    f = float(v)
    if not math.isfinite(f):
        raise ValueError("Coordinate must be finite")
    return f


class Profile(BaseModel):
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(min_length=1)
    budget: int = Field(gt=0)
    address: str = "City centre"
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("city")
    @classmethod
    def _v_city(cls, v: str) -> str:
        return normalize_city(v)

    @field_validator("allergens")
    @classmethod
    def _v_allergens(cls, v: list[str]) -> list[str]:
        return normalize_allergens(v)

    @field_validator("budget", mode="before")
    @classmethod
    def _v_budget(cls, v):
        return _validate_strict_positive_int(v)

    @field_validator("latitude", "longitude", mode="before")
    @classmethod
    def _v_coord(cls, v):
        return _validate_coord(v)

    @model_validator(mode="after")
    def _v_coord_pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Provide both latitude and longitude together")
        return self


class ProfileUpdate(BaseModel):
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] | None = None
    allergens: list[str] | None = None
    city: str | None = None
    budget: int | None = Field(default=None, gt=0)
    address: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("city")
    @classmethod
    def _v_city(cls, v: str | None) -> str | None:
        return None if v is None else normalize_city(v)

    @field_validator("allergens")
    @classmethod
    def _v_allergens(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else normalize_allergens(v)

    @field_validator("budget", mode="before")
    @classmethod
    def _v_budget(cls, v):
        return None if v is None else _validate_strict_positive_int(v)

    @field_validator("latitude", "longitude", mode="before")
    @classmethod
    def _v_coord(cls, v):
        return _validate_coord(v)


class Signup(Profile):
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=10, max_length=128)

    @field_validator("email")
    @classmethod
    def _v_email(cls, v: str) -> str:
        norm = v.strip().lower()
        if not _EMAIL_RE.match(norm):
            raise ValueError("Invalid email format")
        return norm


class Login(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _v_email(cls, v: str) -> str:
        return v.strip().lower()


class Dish(BaseModel):
    dish_id: str
    restaurant_id: str
    restaurant: str
    city: str
    cuisine: str
    name: str
    price: int = Field(gt=0)
    diet: Literal["veg", "jain", "egg", "nonveg"]
    veg_type: Literal["veg", "egg", "nonveg"] = "veg"
    spice: int
    spice_level: int = 0
    allergens: list[str]
    rating: float
    restaurant_rating: float
    jain_friendly: bool
    lat: float
    lng: float
    prep: int
    prep_minutes: int = 0
    km: float
    distance_km: float = 0.0
    travel_minutes: int = 0
    opened: bool
    eta: int = 0
    delivery_eta_minutes: int = 0
    location_source: str = "city_centre_fallback"
    recommendation_reason: str | None = None


class Cart(BaseModel):
    items: list[Dish]
    quantities: dict[str, int]
    total: int
    confirmation_id: str | None = None
    requires_second_confirmation: bool = False
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    line_totals: dict[str, int] = Field(default_factory=dict)
    subtotal: int = 0
    remaining_budget: int = 0
    estimated_delivery_time: int = 0
    distance_km: float = 0.0
    prep_minutes: int = 0
    travel_minutes: int = 0
    location_source: str = "city_centre_fallback"
    dietary_valid: bool = True
    budget_valid: bool = True
    warnings: list[str] = Field(default_factory=list)
    active_constraints: dict[str, Any] = Field(default_factory=dict)
    default_budget: int = 0
    active_order_spending_limit: int = 0
    budget_approval_required: bool = False
    will_require_second_confirmation: bool = False
    requires_confirmation: bool = False
    expires_at: float | None = None
    next_action: str | None = None
    recent_orders: list[dict[str, Any]] = Field(default_factory=list)


class Order(BaseModel):
    order_id: str
    status: str
    cart: Cart
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    delivery_address: str | None = None
    estimated_delivery_time: int | None = None
    created_at: float | None = None
    cancellable: bool = False
    is_group_order: bool = False
    group_id: str | None = None
    is_owner: bool = True
    next_action: str | None = None


class OrderHistoryResponse(BaseModel):
    orders: list[Order]
    total_count: int
    limit: int
    offset: int


class RestaurantInfo(BaseModel):
    restaurant_id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    open_hours: str
    price_band: int
    distance_km: float
    travel_minutes: int
    delivery_eta_minutes: int | None = None
    location_source: str = "city_centre_fallback"


class Menu(BaseModel):
    dishes: list[Dish]
    restaurant: RestaurantInfo | None = None
    warnings: list[str] = Field(default_factory=list)
    message: str | None = None


class Restaurant(BaseModel):
    restaurant_id: str
    name: str
    city: str = ""
    cuisine: str = ""
    rating: float
    is_open: bool = True
    open_hours: str = ""
    price_band: int = 1
    distance_km: float = 0.0
    travel_minutes: int = 0
    location_source: str = "city_centre_fallback"
    matches: list[Dish]


class Results(BaseModel):
    restaurants: list[Restaurant]
    total_restaurants: int = 0
    total_dishes: int = 0
    limit: int = 20
    offset: int = 0
    warnings: list[str] = Field(default_factory=list)
    message: str | None = None


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    prompt_id: str | None = Field(default=None, max_length=128)
    conversation_id: str | None = Field(default=None, max_length=128)


class AckPromptRequest(BaseModel):
    prompt_id: str = Field(min_length=1, max_length=128)
    conversation_id: str | None = Field(default=None, max_length=128)


class AckPromptResponse(BaseModel):
    acknowledged: bool
    prompt_id: str
    action_type: str
    expires_at: float


class CartItemInput(BaseModel):
    dish_id: str = Field(min_length=1)
    quantity: int = Field(default=1, ge=1, le=99)

    @field_validator("quantity", mode="before")
    @classmethod
    def _v_qty(cls, v):
        return _validate_strict_positive_int(v)


class ConversationCreate(BaseModel):
    title: str = Field(default="New conversation", min_length=1, max_length=120)


class ConversationUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    status: Literal["active", "archived"] | None = None


class ConversationInfo(BaseModel):
    conversation_id: str
    title: str
    status: str
    created_at: float
    updated_at: float
    last_activity_at: float
    context: dict[str, Any] = Field(default_factory=dict)


class ConversationListResponse(BaseModel):
    conversations: list[ConversationInfo]
    total_count: int
    limit: int
    offset: int


class ChatMessageItem(BaseModel):
    id: int
    role: str
    content: str
    created_at: float
    metadata: dict[str, Any] = Field(default_factory=dict)


class ConversationMessagesResponse(BaseModel):
    conversation_id: str
    messages: list[ChatMessageItem]
    total_count: int
    limit: int
    offset: int


class Preferences(BaseModel):
    favourite_cuisines: list[str] = Field(default_factory=list)
    favourite_dishes: list[str] = Field(default_factory=list)
    favourite_restaurants: list[str] = Field(default_factory=list)
    preferred_spice: int | None = Field(default=None, ge=0, le=5)
    min_budget: int | None = Field(default=None, gt=0)
    max_budget: int | None = Field(default=None, gt=0)
    preferred_max_eta: int | None = Field(default=None, gt=0)
    preferred_language: Literal["en", "hinglish", "hi"] = "en"
    personalization_enabled: bool = True
    derived_from_history: dict[str, Any] = Field(default_factory=dict)


class PreferencesUpdate(BaseModel):
    favourite_cuisines: list[str] | None = None
    favourite_dishes: list[str] | None = None
    favourite_restaurants: list[str] | None = None
    preferred_spice: int | None = Field(default=None, ge=0, le=5)
    min_budget: int | None = Field(default=None, gt=0)
    max_budget: int | None = Field(default=None, gt=0)
    preferred_max_eta: int | None = Field(default=None, gt=0)
    preferred_language: Literal["en", "hinglish", "hi"] | None = None
    personalization_enabled: bool | None = None


class ProfileUpdateResponse(Profile):
    cart_valid: bool
    incompatible_items: list[dict[str, Any]] = Field(default_factory=list)
    message: str | None = None


class BudgetProposalRequest(BaseModel):
    dish_id: str = Field(min_length=1)
    quantity: int = Field(default=1, ge=1, le=99)
    mode: Literal["add", "set"] = "add"
    replace_id: str | None = None

    @field_validator("quantity", mode="before")
    @classmethod
    def _v_qty(cls, v):
        return _validate_strict_positive_int(v)


class BudgetProposalResponse(BaseModel):
    budget_approval_id: str
    current_budget: int
    existing_cart_total: int
    requested_additional_total: int
    proposed_final_total: int
    excess_amount: int
    expires_at: float
    proposed_items: dict[str, int]
    requires_budget_approval: bool = True


class BudgetApprovalRequest(BaseModel):
    budget_approval_id: str = Field(min_length=1, max_length=256)


class BudgetOverrideResponse(BaseModel):
    approved_limit: int
    expires_at: float
    scope: str = "current_order"
    permanent_profile_budget: int


class OrderConstraintsRequest(BaseModel):
    avoid: list[str] = Field(default_factory=list)
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] | None = None
    max_total: int | None = Field(default=None, gt=0)

    @field_validator("avoid")
    @classmethod
    def _v_avoid(cls, v: list[str]) -> list[str]:
        return normalize_allergens(v)

    @field_validator("max_total", mode="before")
    @classmethod
    def _v_max_total(cls, v):
        return None if v is None else _validate_strict_positive_int(v)


class OrderConstraintsResponse(BaseModel):
    effective_diet: str
    temp_diet: str | None = None
    temp_allergens: list[str] = Field(default_factory=list)
    temp_max_total: int | None = None
    conflicting_dish_ids: list[str] = Field(default_factory=list)
    conflicting_dishes: list[str] = Field(default_factory=list)


class ReviseSpendingLimitRequest(BaseModel):
    max_total: int = Field(gt=0)

    @field_validator("max_total", mode="before")
    @classmethod
    def _v_max_total(cls, v):
        return _validate_strict_positive_int(v)
