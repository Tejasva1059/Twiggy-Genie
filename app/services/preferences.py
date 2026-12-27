"""Authenticated user preference memory and non-cancelled order history derivation."""
import json
import time
from collections import Counter
from app.database.db import db_manager
from app.models.domain import Cart, Preferences, PreferencesUpdate


def derive_historical_preferences(uid: int, since_ts: float = 0.0) -> dict:
    """Derive non-authoritative preferences strictly from DELIVERED (non-cancelled) orders."""
    delivered_cutoff = time.time() - 60.0
    rows = db_manager.fetchall(
        "SELECT cart FROM orders WHERE uid=? AND cancelled=0 AND created > ? AND created <= ? ORDER BY created DESC LIMIT 20",
        uid,
        since_ts,
        delivered_cutoff,
    )
    if not rows:
        return {}
    cuisines: Counter = Counter()
    dishes: Counter = Counter()
    rests: Counter = Counter()
    for r in rows:
        c = Cart.model_validate_json(r["cart"])
        for d in c.items:
            qty = c.quantities.get(d.dish_id, 1)
            cuisines[d.cuisine] += qty
            dishes[d.name] += qty
            rests[d.restaurant] += qty
    return {
        "order_count": len(rows),
        "top_cuisines": [k for k, _ in cuisines.most_common(3)],
        "top_dishes": [k for k, _ in dishes.most_common(5)],
        "top_restaurants": [k for k, _ in rests.most_common(3)],
    }


def get_preferences(uid: int) -> Preferences:
    row = db_manager.fetchone("SELECT * FROM user_preferences WHERE uid=?", uid)
    if not row:
        derived = derive_historical_preferences(uid)
        return Preferences(derived_from_history=derived)

    enabled = bool(row["personalization_enabled"])
    cleared_at = float(row["derived_cleared_at"] or 0.0) if "derived_cleared_at" in row.keys() else 0.0
    derived = derive_historical_preferences(uid, since_ts=cleared_at) if enabled else {}
    return Preferences(
        favourite_cuisines=json.loads(row["favourite_cuisines"] or "[]"),
        favourite_dishes=json.loads(row["favourite_dishes"] or "[]"),
        favourite_restaurants=json.loads(row["favourite_restaurants"] or "[]"),
        preferred_spice=row["preferred_spice"],
        min_budget=row["min_budget"],
        max_budget=row["max_budget"],
        preferred_max_eta=row["preferred_max_eta"],
        preferred_language=row["preferred_language"] or "en",
        personalization_enabled=enabled,
        derived_from_history=derived,
    )


def update_preferences(uid: int, patch: PreferencesUpdate) -> Preferences:
    current = get_preferences(uid)
    data = current.model_dump(exclude={"derived_from_history"})
    for k, v in patch.model_dump(exclude_unset=True).items():
        data[k] = v

    now = time.time()
    with db_manager.transaction() as conn:
        conn.execute(
            """
            INSERT INTO user_preferences(
                uid, favourite_cuisines, favourite_dishes, favourite_restaurants,
                preferred_spice, min_budget, max_budget, preferred_max_eta,
                preferred_language, personalization_enabled, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(uid) DO UPDATE SET
                favourite_cuisines=excluded.favourite_cuisines,
                favourite_dishes=excluded.favourite_dishes,
                favourite_restaurants=excluded.favourite_restaurants,
                preferred_spice=excluded.preferred_spice,
                min_budget=excluded.min_budget,
                max_budget=excluded.max_budget,
                preferred_max_eta=excluded.preferred_max_eta,
                preferred_language=excluded.preferred_language,
                personalization_enabled=excluded.personalization_enabled,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                json.dumps(data["favourite_cuisines"]),
                json.dumps(data["favourite_dishes"]),
                json.dumps(data["favourite_restaurants"]),
                data["preferred_spice"],
                data["min_budget"],
                data["max_budget"],
                data["preferred_max_eta"],
                data["preferred_language"],
                1 if data["personalization_enabled"] else 0,
                now,
            ),
        )
    return get_preferences(uid)


def delete_preferences(uid: int) -> dict:
    """Clear stored and derived preferences without silently reconstructing them from old orders."""
    current = get_preferences(uid)
    now = time.time()
    with db_manager.transaction() as conn:
        conn.execute(
            """
            INSERT INTO user_preferences(
                uid, favourite_cuisines, favourite_dishes, favourite_restaurants,
                preferred_spice, min_budget, max_budget, preferred_max_eta,
                preferred_language, personalization_enabled, derived_cleared_at, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(uid) DO UPDATE SET
                favourite_cuisines='[]',
                favourite_dishes='[]',
                favourite_restaurants='[]',
                preferred_spice=NULL,
                min_budget=NULL,
                max_budget=NULL,
                preferred_max_eta=NULL,
                preferred_language='en',
                derived_cleared_at=excluded.derived_cleared_at,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                "[]",
                "[]",
                "[]",
                None,
                None,
                None,
                None,
                "en",
                1 if current.personalization_enabled else 0,
                now,
                now,
            ),
        )
    return {"cleared": True}
