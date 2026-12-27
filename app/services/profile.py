"""User profile retrieval, updates, and cart revalidation."""
import json
import time
from fastapi import HTTPException
from app.database.db import db_manager
from app.models.domain import (
    Profile,
    ProfileUpdate,
    ProfileUpdateResponse,
)
from app.services.catalog import catalog, is_dish_safe
from app.services.guardrails import parse_exclusions


def load_profile(uid: int) -> Profile:
    row = db_manager.fetchone("SELECT profile FROM users WHERE id=?", uid)
    if not row:
        raise HTTPException(401, "Unauthorized")
    return Profile.model_validate_json(row["profile"])


def _find_incompatible_items(cart_q: dict[str, int], new_profile: Profile) -> list[dict]:
    issues: list[dict] = []
    official, unknown = parse_exclusions(new_profile.allergens)
    total = 0
    for dish_id, qty in cart_q.items():
        d = catalog.get(dish_id)
        if not d:
            issues.append({"dish_id": dish_id, "reason": "Dish no longer exists"})
            continue
        total += d.price * qty
        if not d.opened:
            issues.append({"dish_id": dish_id, "name": d.name, "reason": "Restaurant is closed"})
        elif d.city.casefold() != new_profile.city.casefold():
            issues.append(
                {
                    "dish_id": dish_id,
                    "name": d.name,
                    "reason": f"Dish is in {d.city}, not {new_profile.city}",
                }
            )
        elif not is_dish_safe(d, new_profile, official, unknown):
            issues.append(
                {
                    "dish_id": dish_id,
                    "name": d.name,
                    "reason": "Incompatible with updated diet, allergens, or unit budget",
                }
            )
    if total > new_profile.budget and not issues:
        issues.append(
            {
                "reason": f"Cart total ₹{total} exceeds updated budget ₹{new_profile.budget}"
            }
        )
    return issues


def update_profile(uid: int, patch: ProfileUpdate) -> ProfileUpdateResponse:
    """Atomically update profile, invalidate outstanding confirmations, and revalidate cart."""
    with db_manager.transaction() as conn:
        row = conn.execute(
            "SELECT profile, cart FROM users WHERE id=?", (uid,)
        ).fetchone()
        if not row:
            raise HTTPException(401, "Unauthorized")
        current = Profile.model_validate_json(row["profile"])
        merged_data = current.model_dump()
        for k, v in patch.model_dump(exclude_unset=True).items():
            merged_data[k] = v
        try:
            updated = Profile.model_validate(merged_data)
        except Exception as e:
            raise HTTPException(422, str(e))

        # Invalidate any outstanding confirmation ticket, temp budget override & proposals when profile changes
        conn.execute(
            """UPDATE users SET
                profile=?, ticket=NULL, expiry=NULL, stage=NULL,
                temp_budget_limit=NULL, temp_budget_expiry=NULL,
                approved_cart_snapshot=NULL,
                budget_proposal_hash=NULL, budget_proposal_state=NULL,
                budget_proposal_expiry=NULL, budget_proposal_amount=NULL,
                updated_at=?
               WHERE id=?""",
            (updated.model_dump_json(), time.time(), uid),
        )
        cart_q = json.loads(row["cart"] or "{}")

    incompatible = _find_incompatible_items(cart_q, updated)
    msg = (
        "Profile updated. Some existing cart items are incompatible and must be removed before ordering."
        if incompatible
        else None
    )
    return ProfileUpdateResponse(
        **updated.model_dump(),
        cart_valid=not incompatible,
        incompatible_items=incompatible,
        message=msg,
    )
