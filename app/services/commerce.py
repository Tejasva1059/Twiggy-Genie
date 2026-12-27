"""Atomic commerce operations: search, menu, cart, order-level constraints, scoped two-step budget approval, order placement, history."""
import hmac
import json
import os
import re
import secrets
import time
from contextvars import ContextVar
from typing import Literal
from app.core.config import settings
from app.core.errors import CommerceError
from app.core.security import digest
from app.database.db import db_manager
from app.models.domain import (
    BudgetOverrideResponse,
    BudgetProposalResponse,
    Cart,
    Menu,
    Order,
    OrderConstraintsResponse,
    OrderHistoryResponse,
    Profile,
    Restaurant,
    Results,
)
from app.services.preferences import get_preferences
from app.services.recommendations import explain_recommendation, get_ist_meal_period, rank_eligible_dishes
from app.services.catalog import (
    catalog,
    compute_distance_and_travel,
    dish_name_tokens,
    dishes_by_restaurant,
    is_dish_safe,
    open_dishes_by_city,
    restaurant_info_with_eta,
    restaurants,
    with_eta,
)
from app.services.guardrails import (
    combine_diet_restrictions,
    enforce_dish_guardrails,
    parse_exclusions,
)

uid: ContextVar[int] = ContextVar("uid")

_USER_COLS = (
    "id, profile, cart, ticket, expiry, stage, "
    "temp_budget_limit, temp_budget_expiry, approved_cart_snapshot, temp_allergens, "
    "temp_diet, temp_max_total, cart_had_items, "
    "budget_proposal_hash, budget_proposal_state, budget_proposal_expiry, budget_proposal_amount"
)


def _load_user_row(conn, user_id: int):
    row = conn.execute(
        f"SELECT {_USER_COLS} FROM users WHERE id=?", (user_id,)
    ).fetchone()
    if not row:
        raise CommerceError("UNAUTHORIZED", "Unknown user", status_code=401)
    return row


def _is_within_approved_snapshot(
    target_q: dict[str, int], approved_snap_json: str | None
) -> bool:
    if not approved_snap_json:
        return True
    try:
        approved = json.loads(approved_snap_json)
    except json.JSONDecodeError:
        return False
    return all(
        did in approved and qty <= approved[did] for did, qty in target_q.items()
    )


def _effective_budget_info(
    row, p: Profile, target_q: dict[str, int] | None = None
) -> tuple[int, bool]:
    """Return (effective_budget, budget_override_expired), enforcing item-specific approved_cart_snapshot."""
    limit = row["temp_budget_limit"]
    expiry = row["temp_budget_expiry"]
    expired = False
    eff = p.budget
    if limit is not None and expiry is not None:
        if expiry > time.time():
            if target_q is None or _is_within_approved_snapshot(
                target_q, row["approved_cart_snapshot"]
            ):
                eff = int(limit)
        else:
            expired = True
    if row["temp_max_total"] is not None:
        eff = min(eff, int(row["temp_max_total"]))
    return eff, expired


def _temp_allergens_list(row) -> list[str]:
    raw = row["temp_allergens"]
    if not raw:
        return []
    try:
        return [str(x) for x in json.loads(raw) if x]
    except json.JSONDecodeError:
        return []


def _temp_allergens_str(row) -> str:
    return " ".join(_temp_allergens_list(row))


def _clear_order_context(conn, user_id: int) -> None:
    """Atomically clear all order-specific state while preserving permanent profile."""
    conn.execute(
        """UPDATE users SET
            cart='{}', cart_had_items=0,
            ticket=NULL, expiry=NULL, stage=NULL,
            temp_budget_limit=NULL, temp_budget_expiry=NULL,
            approved_cart_snapshot=NULL,
            temp_allergens='[]', temp_diet=NULL, temp_max_total=NULL,
            budget_proposal_hash=NULL, budget_proposal_state=NULL,
            budget_proposal_expiry=NULL, budget_proposal_amount=NULL
           WHERE id=?""",
        (user_id,),
    )


def _invalidate_tickets_and_proposals(conn, user_id: int) -> None:
    conn.execute(
        """UPDATE users SET
            ticket=NULL, expiry=NULL, stage=NULL,
            budget_proposal_hash=NULL, budget_proposal_state=NULL,
            budget_proposal_expiry=NULL, budget_proposal_amount=NULL
           WHERE id=?""",
        (user_id,),
    )


def _normalize_search_tokens(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", text.strip().lower())
    if not cleaned:
        return []
    cleaned = cleaned.replace("chili", "chilli").replace("vegetarian", "veg")
    tokens = []
    for tok in re.findall(r"[a-z0-9]+", cleaned):
        if len(tok) > 3 and tok.endswith("ies"):
            tokens.append(tok[:-3] + "y")
        elif len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
            tokens.append(tok[:-1])
        else:
            tokens.append(tok)
    return tokens


def _matches_text(query_tokens: list[str], target: str) -> bool:
    if not query_tokens:
        return True
    target_l = target.lower().replace("chili", "chilli")
    target_tokens = set(_normalize_search_tokens(target_l))
    return all(qt in target_l or qt in target_tokens for qt in query_tokens)


def check_cart(
    q: dict[str, int],
    p: Profile,
    budget_limit: int | None = None,
    extra_avoid: str = "",
    temp_diet: str | None = None,
    allow_recovery_view: bool = False,
    budget_expired: bool = False,
    explicit_limit: int | None = None,
    raise_conflict_summary: bool = False,
) -> Cart:
    """Validate cart contents, safety guardrails, single-restaurant rule, and budget."""
    effective_budget = p.budget if budget_limit is None else budget_limit
    items = []
    warnings: list[str] = []
    dietary_valid = True
    budget_valid = True

    conflicting_ids: list[str] = []
    conflict_msgs: list[str] = []
    for dish_id in q:
        d = catalog.get(dish_id)
        if not d:
            if allow_recovery_view:
                dietary_valid = False
                warnings.append(f"Dish '{dish_id}' no longer exists; please remove it.")
                continue
            raise CommerceError("DISH_NOT_FOUND", f"Unknown dish '{dish_id}'", status_code=404)
        try:
            enforce_dish_guardrails(
                d,
                p,
                extra_avoid=extra_avoid,
                dish_name_tokens=dish_name_tokens.get(d.dish_id),
                temp_diet=temp_diet,
            )
        except CommerceError as exc:
            if not allow_recovery_view:
                if not raise_conflict_summary:
                    raise
                conflicting_ids.append(dish_id)
                conflict_msgs.append(exc.message)
                continue
            dietary_valid = False
            warnings.append(exc.message)
        items.append(with_eta(d, p))

    if conflicting_ids:
        raise CommerceError(
            "CART_CONSTRAINT_CONFLICT",
            f"Your cart contains conflicting dish(es): {'; '.join(conflict_msgs)}. Please remove or replace them before checkout.",
            status_code=400,
            details={"conflicting_dish_ids": conflicting_ids},
        )

    if len({d.restaurant_id for d in items}) > 1:
        raise CommerceError(
            "CART_RESTAURANT_CONFLICT",
            "Cart can only contain dishes from one restaurant at a time",
        )

    line_totals = {d.dish_id: d.price * q[d.dish_id] for d in items}
    total = sum(line_totals.values())
    if explicit_limit is not None and total > explicit_limit:
        excess = total - explicit_limit
        if allow_recovery_view:
            budget_valid = False
            warnings.append(
                f"Cart total ₹{total} exceeds your explicit order limit ₹{explicit_limit} by ₹{excess}."
            )
        else:
            raise CommerceError(
                "EXPLICIT_SPENDING_LIMIT_EXCEEDED",
                f"Estimated total ₹{total} exceeds your explicit current-order limit of ₹{explicit_limit} by ₹{excess}. "
                "Choose an eligible dish within your limit or explicitly revise the order spending limit.",
                details={
                    "explicit_limit": explicit_limit,
                    "estimated_total": total,
                    "excess_amount": excess,
                    "requires_limit_revision": True,
                },
            )
    if total > effective_budget:
        excess = total - effective_budget
        if allow_recovery_view:
            budget_valid = False
            if budget_expired:
                warnings.append(
                    f"Temporary budget approval expired. Cart total ₹{total} exceeds budget ₹{effective_budget} by ₹{excess}. "
                    "Remove items, reduce quantity, clear cart, or request renewed budget approval."
                )
            else:
                warnings.append(
                    f"Cart total ₹{total} exceeds budget ₹{effective_budget} by ₹{excess}."
                )
        else:
            raise CommerceError(
                "BUDGET_APPROVAL_REQUIRED",
                f"Estimated total ₹{total} exceeds your budget ₹{effective_budget} by ₹{excess}. "
                "Explicitly approve a temporary budget proposal to proceed.",
                details={
                    "current_budget": effective_budget,
                    "estimated_total": total,
                    "excess_amount": excess,
                    "requires_budget_approval": True,
                },
            )

    prep_minutes = max((d.prep for d in items), default=0)
    travel_minutes = items[0].travel_minutes if items else 0
    eta = (prep_minutes + travel_minutes) if items else 0
    distance_km = items[0].distance_km if items else 0.0
    location_source = items[0].location_source if items else (
        "user_coordinates" if p.latitude is not None else "city_centre_fallback"
    )

    return Cart(
        items=items,
        quantities=q,
        total=total,
        restaurant_id=items[0].restaurant_id if items else None,
        restaurant_name=items[0].restaurant if items else None,
        line_totals=line_totals,
        subtotal=total,
        remaining_budget=max(0, effective_budget - total),
        estimated_delivery_time=eta,
        distance_km=distance_km,
        prep_minutes=prep_minutes,
        travel_minutes=travel_minutes,
        location_source=location_source,
        dietary_valid=dietary_valid,
        budget_valid=budget_valid,
        warnings=warnings,
        active_constraints={
            "effective_diet": combine_diet_restrictions(p.diet, temp_diet),
            "temp_allergens": extra_avoid.split() if extra_avoid else [],
            "effective_budget": effective_budget,
        },
        default_budget=p.budget,
        active_order_spending_limit=effective_budget,
        budget_approval_required=not budget_valid,
        will_require_second_confirmation=total > 2000,
    )


def _confirmation_hash(
    confirmation_id: str,
    cart: Cart,
    profile: Profile,
    effective_budget: int,
    temp_diet: str | None,
    temp_allergens: list[str],
) -> str:
    return digest(
        confirmation_id
        + cart.model_dump_json()
        + profile.model_dump_json()
        + str(effective_budget)
        + str(temp_diet or "")
        + json.dumps(sorted(temp_allergens))
    )


def _proposal_hash(
    approval_id: str,
    user_id: int,
    cart_json: str,
    proposed_items_json: str,
    proposed_max_amount: int,
    profile_json: str,
    temp_diet: str | None,
    temp_allergens: list[str],
) -> str:
    return digest(
        f"{approval_id}|{user_id}|{cart_json}|{proposed_items_json}|{proposed_max_amount}|{profile_json}|{temp_diet or ''}|{json.dumps(sorted(temp_allergens))}"
    )


def _order_status(row, viewer_uid: int | None = None) -> Order:
    cart_obj = Cart.model_validate_json(row["cart"])
    try:
        stage_sec = max(0.2, float(os.getenv("ORDER_STAGE_SECONDS", "15")))
    except ValueError:
        stage_sec = 15.0
    st = (
        "CANCELLED"
        if row["cancelled"]
        else ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"][
            min(4, int((time.time() - row["created"]) // stage_sec))
        ]
    )
    is_group = str(row["id"]).startswith("GRP")
    group_id = None
    is_owner = True if viewer_uid is None else (int(row["uid"]) == int(viewer_uid))
    if is_group:
        grp = db_manager.fetchone("SELECT id, owner_uid FROM group_orders WHERE order_id=?", row["id"])
        if grp:
            group_id = grp["id"]
            if viewer_uid is not None:
                is_owner = int(grp["owner_uid"]) == int(viewer_uid)

    addr = (row["address"] if "address" in row.keys() else None) if is_owner else None
    return Order(
        order_id=row["id"],
        cart=cart_obj,
        status=st,
        restaurant_id=cart_obj.restaurant_id,
        restaurant_name=cart_obj.restaurant_name,
        delivery_address=addr,
        estimated_delivery_time=(
            row["eta"]
            if ("eta" in row.keys() and row["eta"] is not None)
            else cart_obj.estimated_delivery_time
        ),
        created_at=row["created"],
        cancellable=(st in ("PLACED", "ACCEPTED")) and is_owner,
        is_group_order=is_group,
        group_id=group_id,
        is_owner=is_owner,
        next_action=(
            "Order complete"
            if st in ("DELIVERED", "CANCELLED")
            else "Track live status or cancel before preparation begins."
        ),
    )


async def search_restaurants(
    query: str = "",
    cuisine: str = "",
    veg: bool = False,
    max_price: int | None = None,
    min_rating: float = 0,
    max_eta: int | None = None,
    min_spice: int = 0,
    max_spice: int = 5,
    avoid: str = "",
    jain: bool = False,
    min_price: int | None = None,
    strict_max_price: int | None = None,
    min_dish_rating: float = 0,
    quantity: int = 1,
    sort_by: Literal[
        "relevance",
        "price_asc",
        "price_desc",
        "restaurant_rating",
        "dish_rating",
        "eta",
        "distance",
    ] = "relevance",
    limit: int = 20,
    offset: int = 0,
    replace_id: str | None = None,
    persist_order_constraints: bool = False,
    max_order_total: int | None = None,
) -> Results:
    """Search open restaurants in the caller's city. Set persist_order_constraints=True to bind avoid/diet/max_order_total to the current order."""
    user_id = uid.get()
    with db_manager.transaction() as conn:
        row = _load_user_row(conn, user_id)
        p = Profile.model_validate_json(row["profile"])
        temp_allergens = _temp_allergens_list(row)
        temp_diet = row["temp_diet"]
        temp_max_total = row["temp_max_total"]

        if persist_order_constraints:
            changed = False
            if avoid:
                official_new, unknown_new = parse_exclusions([], avoid)
                merged = list(dict.fromkeys(temp_allergens + sorted(official_new) + list(unknown_new)))
                if merged != temp_allergens:
                    temp_allergens = merged
                    changed = True
            req_diet = "jain" if jain else ("veg" if veg else None)
            if req_diet:
                new_temp_diet = combine_diet_restrictions(temp_diet or p.diet, req_diet)
                if new_temp_diet != p.diet and new_temp_diet != temp_diet:
                    temp_diet = new_temp_diet
                    changed = True
            req_cap = max_order_total
            if req_cap is None and strict_max_price is not None:
                req_cap = max(1, strict_max_price - 1)
            if req_cap is not None:
                new_cap = min(temp_max_total, req_cap) if temp_max_total is not None else req_cap
                if new_cap != temp_max_total:
                    temp_max_total = new_cap
                    changed = True
            if changed:
                conn.execute(
                    "UPDATE users SET temp_allergens=?, temp_diet=?, temp_max_total=? WHERE id=?",
                    (json.dumps(temp_allergens), temp_diet, temp_max_total, user_id),
                )
                _invalidate_tickets_and_proposals(conn, user_id)

        cart_q = json.loads(row["cart"] or "{}")
        # Compute effective budget from updated row values
        limit_val = row["temp_budget_limit"]
        exp_val = row["temp_budget_expiry"]
        eff_budget = p.budget
        if limit_val is not None and exp_val is not None and exp_val > time.time():
            if _is_within_approved_snapshot(cart_q, row["approved_cart_snapshot"]):
                eff_budget = int(limit_val)
        if temp_max_total is not None:
            eff_budget = min(eff_budget, int(temp_max_total))

    cart_total = sum(catalog[did].price * qty for did, qty in cart_q.items() if did in catalog)
    remaining_budget = max(0, eff_budget - cart_total)
    replaced_line_total = (
        catalog[replace_id].price * cart_q[replace_id]
        if replace_id and replace_id in cart_q and replace_id in catalog
        else 0
    )
    available_budget = remaining_budget + replaced_line_total

    combined_avoid = (avoid + " " + " ".join(temp_allergens)).strip()
    official, unknown = parse_exclusions(p.allergens, combined_avoid)
    warnings: list[str] = []
    if unknown:
        warnings.append(
            f"Unverified allergen(s) {', '.join(unknown)}: dataset only labels official allergens; automatic ordering is blocked until resolved."
        )

    q_tokens = _normalize_search_tokens(query)
    c_tokens = _normalize_search_tokens(cuisine)
    groups: dict[str, Restaurant] = {}
    dist_cache: dict[str, tuple[float, int, str]] = {}
    total_dishes = 0

    for d in open_dishes_by_city.get(p.city.strip().casefold(), ()):
        if not is_dish_safe(
            d,
            p,
            official,
            unknown,
            budget_limit=eff_budget,
            require_veg=veg,
            require_jain=jain,
            temp_diet=temp_diet,
        ):
            continue
        if (d.price * quantity) > available_budget:
            continue
        if q_tokens and not _matches_text(q_tokens, f"{d.restaurant} {d.name} {d.cuisine}"):
            continue
        if c_tokens and not _matches_text(c_tokens, d.cuisine):
            continue
        if (
            d.restaurant_rating < min_rating
            or d.rating < min_dish_rating
            or (min_price is not None and d.price < min_price)
            or (max_price is not None and d.price > max_price)
            or (strict_max_price is not None and d.price >= strict_max_price)
            or not (min_spice <= d.spice <= max_spice)
        ):
            continue

        cached = dist_cache.get(d.restaurant_id)
        if cached is None:
            cached = compute_distance_and_travel(d.lat, d.lng, p)
            dist_cache[d.restaurant_id] = cached
        km, travel, source = cached
        eta = d.prep + travel
        if max_eta is not None and eta > max_eta:
            continue

        d_eta = d.model_copy(
            update={
                "km": km,
                "distance_km": km,
                "travel_minutes": travel,
                "eta": eta,
                "delivery_eta_minutes": eta,
                "location_source": source,
            }
        )

        if d.restaurant_id not in groups:
            r_meta = restaurants[d.restaurant_id]
            groups[d.restaurant_id] = Restaurant(
                restaurant_id=d.restaurant_id,
                name=d.restaurant,
                city=r_meta["city"],
                cuisine=r_meta["cuisine"],
                rating=d.restaurant_rating,
                is_open=r_meta["is_open"],
                open_hours=r_meta["open_hours"],
                price_band=r_meta["price_band"],
                distance_km=km,
                travel_minutes=travel,
                location_source=source,
                matches=[],
            )
        groups[d.restaurant_id].matches.append(d_eta)
        total_dishes += 1

    user_prefs = get_preferences(user_id)
    meal_period = get_ist_meal_period()
    rest_list = list(groups.values())
    for r in rest_list:
        if sort_by == "price_asc":
            r.matches.sort(key=lambda x: (x.price, x.dish_id))
        elif sort_by == "price_desc":
            r.matches.sort(key=lambda x: (-x.price, x.dish_id))
        elif sort_by == "dish_rating":
            r.matches.sort(key=lambda x: (-x.rating, x.dish_id))
        elif sort_by == "eta":
            r.matches.sort(key=lambda x: (x.eta, x.dish_id))
        elif sort_by == "distance":
            r.matches.sort(key=lambda x: (x.distance_km, x.dish_id))
        else:
            ranked = rank_eligible_dishes(r.matches, p, user_prefs)
            r.matches = [d.model_copy(update={"recommendation_reason": reason}) for d, reason in ranked]
            continue
        r.matches = [
            d.model_copy(update={"recommendation_reason": explain_recommendation(d, meal_period, user_prefs)})
            for d in r.matches
        ]

    if sort_by == "price_asc":
        rest_list.sort(key=lambda r: (min(m.price for m in r.matches), r.restaurant_id))
    elif sort_by == "price_desc":
        rest_list.sort(key=lambda r: (-max(m.price for m in r.matches), r.restaurant_id))
    elif sort_by == "restaurant_rating":
        rest_list.sort(key=lambda r: (-r.rating, r.restaurant_id))
    elif sort_by == "dish_rating":
        rest_list.sort(key=lambda r: (-max(m.rating for m in r.matches), r.restaurant_id))
    elif sort_by == "eta":
        rest_list.sort(key=lambda r: (min(m.eta for m in r.matches), r.restaurant_id))
    elif sort_by == "distance":
        rest_list.sort(key=lambda r: (r.distance_km, r.restaurant_id))
    else:
        rest_list.sort(key=lambda r: r.restaurant_id)

    total_restaurants = len(rest_list)
    bounded_limit = max(1, min(limit, 50))
    bounded_offset = max(0, offset)
    paged = rest_list[bounded_offset : bounded_offset + bounded_limit]
    msg = None if paged else "No matching restaurants or dishes found within your constraints."
    return Results(
        restaurants=paged,
        total_restaurants=total_restaurants,
        total_dishes=total_dishes,
        limit=bounded_limit,
        offset=bounded_offset,
        warnings=warnings,
        message=msg,
    )


async def get_menu(restaurant_id: str) -> Menu:
    """List eligible dishes at this restaurant."""
    if restaurant_id not in restaurants:
        raise CommerceError(
            "RESTAURANT_NOT_FOUND",
            f"Restaurant '{restaurant_id}' does not exist",
            status_code=404,
        )
    r_meta = restaurants[restaurant_id]
    row = db_manager.fetchone(
        f"SELECT {_USER_COLS} FROM users WHERE id=?", uid.get()
    )
    if not row:
        raise CommerceError("UNAUTHORIZED", "Unknown user", status_code=401)
    p = Profile.model_validate_json(row["profile"])
    if not r_meta["is_open"]:
        raise CommerceError(
            "RESTAURANT_CLOSED",
            f"Restaurant '{r_meta['name']}' ({restaurant_id}) is currently closed",
        )
    if r_meta["city"].casefold() != p.city.strip().casefold():
        raise CommerceError(
            "RESTAURANT_OUTSIDE_CITY",
            f"Restaurant '{r_meta['name']}' is in {r_meta['city']}, outside your city ({p.city})",
        )

    cart_q = json.loads(row["cart"] or "{}")
    effective_budget, _ = _effective_budget_info(row, p, cart_q)
    official, unknown = parse_exclusions(p.allergens, _temp_allergens_str(row))
    warnings: list[str] = []
    if unknown:
        warnings.append(
            f"Unverified allergen(s) {', '.join(unknown)}: dataset only labels official allergens."
        )

    dishes = [
        with_eta(d, p)
        for d in dishes_by_restaurant.get(restaurant_id, ())
        if is_dish_safe(
            d,
            p,
            official,
            unknown,
            budget_limit=effective_budget,
            temp_diet=row["temp_diet"],
        )
    ]
    min_prep = min((d.prep for d in dishes), default=None)
    info = restaurant_info_with_eta(r_meta, p, min_prep=min_prep)
    msg = None if dishes else "No eligible dishes match your profile restrictions at this restaurant."
    return Menu(dishes=dishes, restaurant=info, warnings=warnings, message=msg)


async def view_cart(include_history: bool = False) -> Cart:
    """Read your current cart (supports recovery view and optional non-cancelled order history)."""
    user_id = uid.get()
    row = db_manager.fetchone(
        f"SELECT {_USER_COLS} FROM users WHERE id=?", user_id
    )
    if not row:
        raise CommerceError("UNAUTHORIZED", "Unknown user", status_code=401)
    p = Profile.model_validate_json(row["profile"])
    q = json.loads(row["cart"] or "{}")
    eff_budget, expired = _effective_budget_info(row, p, q)
    cart = check_cart(
        q,
        p,
        eff_budget,
        _temp_allergens_str(row),
        temp_diet=row["temp_diet"],
        allow_recovery_view=True,
        budget_expired=expired,
        explicit_limit=row["temp_max_total"],
    )
    if include_history:
        hist_rows = db_manager.fetchall(
            "SELECT id, cart, created FROM orders WHERE uid=? AND cancelled=0 ORDER BY created DESC LIMIT 5",
            user_id,
        )
        recent = []
        for hr in hist_rows:
            hc = Cart.model_validate_json(hr["cart"])
            recent.append(
                {
                    "order_id": hr["id"],
                    "restaurant_id": hc.restaurant_id,
                    "restaurant_name": hc.restaurant_name,
                    "quantities": hc.quantities,
                    "items": [{"dish_id": d.dish_id, "name": d.name, "price": d.price} for d in hc.items],
                    "total": hc.total,
                    "created_at": hr["created"],
                }
            )
        cart.recent_orders = recent
    return cart


def _create_budget_proposal_in_tx(
    conn, user_id: int, row, p: Profile, q_new: dict[str, int], eff_budget: int
) -> BudgetProposalResponse:
    """Create and persist a bound single-use budget proposal without mutating the cart."""
    q_old = json.loads(row["cart"] or "{}")
    old_total = sum(catalog[did].price * qty for did, qty in q_old.items() if did in catalog)
    new_total = sum(catalog[did].price * qty for did, qty in q_new.items())
    excess = new_total - eff_budget
    approval_id = secrets.token_urlsafe(24)
    expires_at = time.time() + settings.budget_override_ttl_seconds
    cart_json = json.dumps(q_old, sort_keys=True)
    proposed_json = json.dumps(q_new, sort_keys=True)
    temp_allergens = _temp_allergens_list(row)
    p_hash = _proposal_hash(
        approval_id,
        user_id,
        cart_json,
        proposed_json,
        new_total,
        row["profile"],
        row["temp_diet"],
        temp_allergens,
    )
    conn.execute(
        """UPDATE users SET
            budget_proposal_hash=?, budget_proposal_state=?,
            budget_proposal_expiry=?, budget_proposal_amount=?
           WHERE id=?""",
        (p_hash, proposed_json, expires_at, new_total, user_id),
    )
    return BudgetProposalResponse(
        budget_approval_id=approval_id,
        current_budget=eff_budget,
        existing_cart_total=old_total,
        requested_additional_total=max(0, new_total - old_total),
        proposed_final_total=new_total,
        excess_amount=excess,
        expires_at=expires_at,
        proposed_items=q_new,
        requires_budget_approval=True,
    )


async def add_to_cart(
    dish_id: str = "",
    quantity: int = 1,
    mode: Literal["add", "set"] = "add",
    replace_id: str | None = None,
    budget_approval_id: str | None = None,
    clear: bool = False,
    items: list[dict] | None = None,
) -> Cart:
    """Add/update/remove/replace items, batch-add multiple items atomically, clear cart, or apply budget_approval_id."""
    if clear:
        return await clear_cart()
    if budget_approval_id is not None:
        return await approve_budget_proposal_cart(budget_approval_id)

    batch: list[tuple[str, int]] = []
    if items is not None:
        if not items:
            raise CommerceError("INVALID_QUANTITY", "items list cannot be empty")
        for entry in items:
            did = entry.get("dish_id") if isinstance(entry, dict) else getattr(entry, "dish_id", None)
            qty = entry.get("quantity") if isinstance(entry, dict) else getattr(entry, "quantity", None)
            if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
                raise CommerceError("INVALID_QUANTITY", "Each item quantity must be a positive integer")
            if not did or did not in catalog:
                raise CommerceError("DISH_NOT_FOUND", f"Unknown dish '{did}'", status_code=404)
            batch.append((did, qty))
    else:
        if isinstance(quantity, bool) or not isinstance(quantity, int):
            raise CommerceError("INVALID_QUANTITY", "Quantity must be an integer")
        if not dish_id or dish_id not in catalog:
            raise CommerceError("DISH_NOT_FOUND", f"Unknown dish '{dish_id}'", status_code=404)
        if mode == "add" and quantity <= 0:
            raise CommerceError("INVALID_QUANTITY", "Quantity must be positive when adding")
        if mode == "set" and quantity < 0:
            raise CommerceError("INVALID_QUANTITY", "Quantity cannot be negative")
        batch.append((dish_id, quantity))

    user_id = uid.get()
    pending_proposal_err: CommerceError | None = None

    with db_manager.transaction() as conn:
        row = _load_user_row(conn, user_id)
        p = Profile.model_validate_json(row["profile"])
        q_old = json.loads(row["cart"] or "{}")
        q = dict(q_old)

        if replace_id is not None:
            if replace_id not in catalog:
                raise CommerceError(
                    "DISH_NOT_FOUND", f"Unknown replacement dish '{replace_id}'", status_code=404
                )
            if replace_id not in q:
                raise CommerceError(
                    "INVALID_REPLACEMENT",
                    f"Replacement dish '{replace_id}' is not in your cart",
                )
            q.pop(replace_id)

        for did, qty in batch:
            n = qty + (q.get(did, 0) if (items is not None or mode == "add") else 0)
            if n < 0 or n > 99:
                raise CommerceError("INVALID_QUANTITY", "Quantity must be between 0 and 99")
            if n:
                q[did] = n
            else:
                q.pop(did, None)

        eff_budget, expired = _effective_budget_info(row, p, q)
        old_total = sum(catalog[did].price * qty for did, qty in q_old.items() if did in catalog)
        new_total = sum(catalog[did].price * qty for did, qty in q.items() if did in catalog)
        is_reduction_or_removal = len(q) == 0 or (replace_id is None and new_total < old_total)

        try:
            cart = check_cart(
                q,
                p,
                eff_budget,
                _temp_allergens_str(row),
                temp_diet=row["temp_diet"],
                allow_recovery_view=is_reduction_or_removal,
                budget_expired=expired,
                explicit_limit=row["temp_max_total"],
            )
        except CommerceError as exc:
            if exc.code == "BUDGET_APPROVAL_REQUIRED":
                proposal = _create_budget_proposal_in_tx(conn, user_id, row, p, q, eff_budget)
                details = proposal.model_dump()
                details["next_action"] = (
                    "Show the proposed items and total to the user, obtain explicit approval, "
                    "then call add_to_cart with budget_approval_id."
                )
                pending_proposal_err = CommerceError(
                    "BUDGET_APPROVAL_REQUIRED",
                    exc.message,
                    details=details,
                )
            else:
                raise

        if pending_proposal_err is None:
            if len(q) == 0 and row["cart_had_items"]:
                _clear_order_context(conn, user_id)
                cart = check_cart({}, p)
            else:
                conn.execute(
                    """UPDATE users SET
                        cart=?, cart_had_items=?,
                        ticket=NULL, expiry=NULL, stage=NULL,
                        budget_proposal_hash=NULL, budget_proposal_state=NULL,
                        budget_proposal_expiry=NULL, budget_proposal_amount=NULL
                       WHERE id=?""",
                    (json.dumps(q), 1 if len(q) > 0 else row["cart_had_items"], user_id),
                )

    if pending_proposal_err is not None:
        raise pending_proposal_err
    return cart


async def propose_budget(
    dish_id: str,
    quantity: int = 1,
    mode: Literal["add", "set"] = "add",
    replace_id: str | None = None,
) -> BudgetProposalResponse:
    """Calculate and bind a budget proposal without mutating the cart."""
    if dish_id not in catalog:
        raise CommerceError("DISH_NOT_FOUND", f"Unknown dish '{dish_id}'", status_code=404)
    user_id = uid.get()
    with db_manager.transaction() as conn:
        row = _load_user_row(conn, user_id)
        p = Profile.model_validate_json(row["profile"])
        q = json.loads(row["cart"] or "{}")
        if replace_id is not None:
            if replace_id not in q:
                raise CommerceError("INVALID_REPLACEMENT", f"Replacement dish '{replace_id}' is not in your cart")
            q.pop(replace_id)
        n = quantity + (q.get(dish_id, 0) if mode == "add" else 0)
        if n <= 0 or n > 99:
            raise CommerceError("INVALID_QUANTITY", "Quantity must be between 1 and 99")
        q[dish_id] = n

        for did in q:
            enforce_dish_guardrails(
                catalog[did],
                p,
                extra_avoid=_temp_allergens_str(row),
                dish_name_tokens=dish_name_tokens.get(did),
                temp_diet=row["temp_diet"],
            )
        if len({catalog[did].restaurant_id for did in q}) > 1:
            raise CommerceError("CART_RESTAURANT_CONFLICT", "Cart can only contain dishes from one restaurant")

        eff_budget, _ = _effective_budget_info(row, p, q)
        new_total = sum(catalog[did].price * qty for did, qty in q.items())
        if row["temp_max_total"] is not None and new_total > int(row["temp_max_total"]):
            lim = int(row["temp_max_total"])
            raise CommerceError(
                "EXPLICIT_SPENDING_LIMIT_EXCEEDED",
                f"Estimated total ₹{new_total} exceeds your explicit current-order limit of ₹{lim} by ₹{new_total - lim}. "
                "Revise your current-order spending limit explicitly before proceeding.",
                details={
                    "explicit_limit": lim,
                    "estimated_total": new_total,
                    "excess_amount": new_total - lim,
                    "requires_limit_revision": True,
                },
            )
        return _create_budget_proposal_in_tx(conn, user_id, row, p, q, eff_budget)


def _apply_budget_proposal_in_tx(conn, user_id: int, budget_approval_id: str) -> tuple[Cart, int, float, int]:
    """Verify, consume, and atomically apply the exact proposed cart inside an active transaction."""
    if not budget_approval_id or not isinstance(budget_approval_id, str):
        raise CommerceError("BUDGET_APPROVAL_REQUIRED", "Valid budget_approval_id is required")

    now = time.time()
    row = _load_user_row(conn, user_id)
    if not row["budget_proposal_hash"] or not row["budget_proposal_state"]:
        raise CommerceError("BUDGET_APPROVAL_REQUIRED", "No pending budget proposal found")
    if not row["budget_proposal_expiry"] or row["budget_proposal_expiry"] <= now:
        raise CommerceError("CONFIRMATION_EXPIRED", "Budget approval has expired; request a new proposal")

    p = Profile.model_validate_json(row["profile"])
    q_old = json.loads(row["cart"] or "{}")
    cart_json = json.dumps(q_old, sort_keys=True)
    proposed_json = row["budget_proposal_state"]
    proposed_amount = int(row["budget_proposal_amount"])
    temp_allergens = _temp_allergens_list(row)

    expected = _proposal_hash(
        budget_approval_id,
        user_id,
        cart_json,
        proposed_json,
        proposed_amount,
        row["profile"],
        row["temp_diet"],
        temp_allergens,
    )
    if not hmac.compare_digest(expected, row["budget_proposal_hash"]):
        raise CommerceError(
            "CONFIRMATION_ALREADY_USED",
            "Invalid budget approval ID or cart/profile changed since proposal",
        )

    proposed_q = json.loads(proposed_json)
    cart = check_cart(
        proposed_q,
        p,
        proposed_amount,
        " ".join(temp_allergens),
        temp_diet=row["temp_diet"],
        allow_recovery_view=False,
        explicit_limit=row["temp_max_total"],
    )

    expires_at = now + settings.budget_override_ttl_seconds
    conn.execute(
        """UPDATE users SET
            cart=?, cart_had_items=1,
            temp_budget_limit=?, temp_budget_expiry=?,
            approved_cart_snapshot=?,
            budget_proposal_hash=NULL, budget_proposal_state=NULL,
            budget_proposal_expiry=NULL, budget_proposal_amount=NULL,
            ticket=NULL, expiry=NULL, stage=NULL
           WHERE id=?""",
        (proposed_json, proposed_amount, expires_at, proposed_json, user_id),
    )
    return cart, proposed_amount, expires_at, p.budget


async def approve_budget_proposal(budget_approval_id: str) -> BudgetOverrideResponse:
    """REST Step B: Atomically verify, consume, and apply the exact approved proposed cart."""
    user_id = uid.get()
    with db_manager.transaction() as conn:
        _, proposed_amount, expires_at, perm_budget = _apply_budget_proposal_in_tx(
            conn, user_id, budget_approval_id
        )
    return BudgetOverrideResponse(
        approved_limit=proposed_amount,
        expires_at=expires_at,
        scope="approved_proposed_cart",
        permanent_profile_budget=perm_budget,
    )


async def approve_budget_proposal_cart(budget_approval_id: str) -> Cart:
    """MCP Step B: Atomically verify, consume, and return the applied Cart."""
    user_id = uid.get()
    with db_manager.transaction() as conn:
        cart, _, _, _ = _apply_budget_proposal_in_tx(conn, user_id, budget_approval_id)
    cart.next_action = "Call preview_order before placing the order."
    return cart


async def set_order_constraints(
    avoid: list[str] | None = None,
    diet: str | None = None,
    max_total: int | None = None,
) -> OrderConstraintsResponse:
    """Persist order-level temporary allergen, diet (strengthen-only), or spending constraints."""
    user_id = uid.get()
    with db_manager.transaction() as conn:
        row = _load_user_row(conn, user_id)
        p = Profile.model_validate_json(row["profile"])
        temp_allergens = _temp_allergens_list(row)
        if avoid:
            temp_allergens = list(dict.fromkeys(temp_allergens + avoid))
        new_temp_diet = row["temp_diet"]
        if diet:
            combined = combine_diet_restrictions(new_temp_diet or p.diet, diet)
            new_temp_diet = combined if combined != p.diet else new_temp_diet
        new_max = row["temp_max_total"]
        if max_total is not None:
            new_max = min(new_max, max_total) if new_max is not None else max_total

        conn.execute(
            "UPDATE users SET temp_allergens=?, temp_diet=?, temp_max_total=? WHERE id=?",
            (json.dumps(temp_allergens), new_temp_diet, new_max, user_id),
        )
        _invalidate_tickets_and_proposals(conn, user_id)

        q = json.loads(row["cart"] or "{}")
        conflict_ids: list[str] = []
        conflict_names: list[str] = []
        for did in q:
            d_obj = catalog.get(did)
            if not d_obj:
                continue
            try:
                enforce_dish_guardrails(
                    d_obj,
                    p,
                    extra_avoid=" ".join(temp_allergens),
                    dish_name_tokens=dish_name_tokens.get(did),
                    temp_diet=new_temp_diet,
                )
            except CommerceError:
                conflict_ids.append(did)
                conflict_names.append(d_obj.name)

    return OrderConstraintsResponse(
        effective_diet=combine_diet_restrictions(p.diet, new_temp_diet),
        temp_diet=new_temp_diet,
        temp_allergens=temp_allergens,
        temp_max_total=new_max,
        conflicting_dish_ids=conflict_ids,
        conflicting_dishes=conflict_names,
    )


async def revise_order_spending_limit(max_total: int) -> OrderConstraintsResponse:
    """Deliberately revise the explicit current-order spending limit."""
    user_id = uid.get()
    with db_manager.transaction() as conn:
        row = _load_user_row(conn, user_id)
        p = Profile.model_validate_json(row["profile"])
        temp_allergens = _temp_allergens_list(row)
        new_temp_diet = row["temp_diet"]
        conn.execute("UPDATE users SET temp_max_total=? WHERE id=?", (max_total, user_id))
        _invalidate_tickets_and_proposals(conn, user_id)
    return OrderConstraintsResponse(
        effective_diet=combine_diet_restrictions(p.diet, new_temp_diet),
        temp_diet=new_temp_diet,
        temp_allergens=temp_allergens,
        temp_max_total=max_total,
    )


async def clear_cart() -> Cart:
    """Clear the user's cart and atomically reset all temporary order-level state."""
    user_id = uid.get()
    with db_manager.transaction() as conn:
        row = _load_user_row(conn, user_id)
        p = Profile.model_validate_json(row["profile"])
        _clear_order_context(conn, user_id)
    return check_cart({}, p)


async def preview_order() -> Cart:
    """Review before asking for consent. Ticket lasts five minutes."""
    user_id = uid.get()
    with db_manager.transaction() as conn:
        row = _load_user_row(conn, user_id)
        p = Profile.model_validate_json(row["profile"])
        q = json.loads(row["cart"] or "{}")
        eff_budget, _ = _effective_budget_info(row, p, q)
        temp_allergens = _temp_allergens_list(row)
        c = check_cart(
            q,
            p,
            eff_budget,
            " ".join(temp_allergens),
            temp_diet=row["temp_diet"],
            allow_recovery_view=False,
            explicit_limit=row["temp_max_total"],
            raise_conflict_summary=True,
        )
        if not c.items:
            raise CommerceError("CART_EMPTY", "Your cart is empty")
        cid = secrets.token_urlsafe(24)
        ticket_hash = _confirmation_hash(
            cid, c, p, eff_budget, row["temp_diet"], temp_allergens
        )
        expiry = time.time() + settings.confirmation_ttl_seconds
        conn.execute(
            "UPDATE users SET ticket=?, expiry=?, stage=1 WHERE id=?",
            (ticket_hash, expiry, user_id),
        )
    c.confirmation_id = cid
    c.requires_confirmation = True
    c.requires_second_confirmation = c.total > 2000
    c.expires_at = expiry
    c.next_action = (
        "Show cart summary and ask the user for explicit confirmation before calling place_order."
    )
    return c


async def place_order(confirmation_id: str) -> Order | Cart:
    """Only after explicit yes. Above INR 2000 first returns a new ticket. Ask again before redeeming it."""
    if not confirmation_id or not isinstance(confirmation_id, str):
        raise CommerceError("CONFIRMATION_REQUIRED", "A valid confirmation_id is required")

    user_id = uid.get()
    now = time.time()
    with db_manager.transaction() as conn:
        row = _load_user_row(conn, user_id)
        if not row["ticket"]:
            raise CommerceError("CONFIRMATION_REQUIRED", "Invalid or already used confirmation")
        if not row["expiry"] or row["expiry"] <= now:
            raise CommerceError("CONFIRMATION_EXPIRED", "Confirmation has expired; preview order again")

        p = Profile.model_validate_json(row["profile"])
        q = json.loads(row["cart"] or "{}")
        eff_budget, _ = _effective_budget_info(row, p, q)
        temp_allergens = _temp_allergens_list(row)
        c = check_cart(
            q,
            p,
            eff_budget,
            " ".join(temp_allergens),
            temp_diet=row["temp_diet"],
            allow_recovery_view=False,
            explicit_limit=row["temp_max_total"],
            raise_conflict_summary=True,
        )
        if not c.items:
            raise CommerceError("CART_EMPTY", "Your cart is empty")

        expected = _confirmation_hash(
            confirmation_id, c, p, eff_budget, row["temp_diet"], temp_allergens
        )
        if not hmac.compare_digest(expected, row["ticket"]):
            raise CommerceError("CONFIRMATION_ALREADY_USED", "Invalid or expired confirmation")

        if c.total > 2000 and row["stage"] == 1:
            new_cid = secrets.token_urlsafe(24)
            new_hash = _confirmation_hash(
                new_cid, c, p, eff_budget, row["temp_diet"], temp_allergens
            )
            conn.execute(
                "UPDATE users SET stage=2, ticket=? WHERE id=?",
                (new_hash, user_id),
            )
            c.confirmation_id = new_cid
            c.requires_confirmation = True
            c.requires_second_confirmation = True
            c.expires_at = row["expiry"]
            c.next_action = (
                "High-value order (> INR 2000): ask the user for explicit second confirmation "
                "before calling place_order with the new confirmation_id."
            )
            return c

        order_id = secrets.token_hex(10)
        conn.execute(
            "INSERT INTO orders(id, uid, cart, created, address, eta) VALUES(?,?,?,?,?,?)",
            (order_id, user_id, c.model_dump_json(), now, p.address, c.estimated_delivery_time),
        )
        _clear_order_context(conn, user_id)
    return Order(
        order_id=order_id,
        status="PLACED",
        cart=c,
        restaurant_id=c.restaurant_id,
        restaurant_name=c.restaurant_name,
        delivery_address=p.address,
        estimated_delivery_time=c.estimated_delivery_time,
        created_at=now,
        cancellable=True,
        next_action="Use track_order to monitor delivery status or cancel_order before preparation begins.",
    )


def get_order_for_viewer(viewer_uid: int, order_id: str) -> Order:
    """Return order if viewer is owner or authorized group participant; otherwise raise 403/404."""
    row = db_manager.fetchone("SELECT * FROM orders WHERE id=?", order_id)
    if not row:
        raise CommerceError("ORDER_NOT_FOUND", f"Order '{order_id}' not found", status_code=404)
    if int(row["uid"]) == int(viewer_uid):
        return _order_status(row, viewer_uid=viewer_uid)
    grp = db_manager.fetchone("SELECT id FROM group_orders WHERE order_id=?", order_id)
    if grp:
        mem = db_manager.fetchone(
            "SELECT 1 FROM group_members WHERE group_id=? AND uid=?", grp["id"], viewer_uid
        )
        if mem:
            return _order_status(row, viewer_uid=viewer_uid)
    raise CommerceError("FORBIDDEN", "You do not have access to this order", status_code=403)


async def track_order(order_id: str) -> Order:
    """Check your order's simulated status."""
    return get_order_for_viewer(uid.get(), order_id)


async def cancel_order(order_id: str) -> Order:
    """Cancel before preparation begins."""
    user_id = uid.get()
    with db_manager.transaction() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if not row:
            raise CommerceError("ORDER_NOT_FOUND", f"Order '{order_id}' not found", status_code=404)
        if int(row["uid"]) != int(user_id):
            raise CommerceError("FORBIDDEN", "Only the order owner can cancel this order", status_code=403)
        current = _order_status(row, viewer_uid=user_id)
        if current.status not in ("PLACED", "ACCEPTED"):
            raise CommerceError(
                "ORDER_NOT_CANCELLABLE",
                f"Cannot cancel order in status '{current.status}'",
            )
        conn.execute(
            "UPDATE orders SET cancelled=1 WHERE id=? AND uid=?", (order_id, user_id)
        )
        updated = conn.execute(
            "SELECT * FROM orders WHERE id=? AND uid=?", (order_id, user_id)
        ).fetchone()
    return _order_status(updated, viewer_uid=user_id)


async def list_orders(limit: int = 20, offset: int = 0) -> OrderHistoryResponse:
    """Return paginated newest-first order history (personal + participating group orders)."""
    user_id = uid.get()
    bounded_limit = max(1, min(limit, 50))
    bounded_offset = max(0, offset)
    where_clause = (
        "uid=? OR id IN ("
        "SELECT g.order_id FROM group_orders g "
        "JOIN group_members gm ON gm.group_id=g.id "
        "WHERE gm.uid=? AND g.order_id IS NOT NULL"
        ")"
    )
    total_row = db_manager.fetchone(
        f"SELECT COUNT(*) AS cnt FROM orders WHERE {where_clause}", user_id, user_id
    )
    total_count = int(total_row["cnt"]) if total_row else 0
    rows = db_manager.fetchall(
        f"SELECT * FROM orders WHERE {where_clause} ORDER BY created DESC LIMIT ? OFFSET ?",
        user_id,
        user_id,
        bounded_limit,
        bounded_offset,
    )
    return OrderHistoryResponse(
        orders=[_order_status(r, viewer_uid=user_id) for r in rows],
        total_count=total_count,
        limit=bounded_limit,
        offset=bounded_offset,
    )
