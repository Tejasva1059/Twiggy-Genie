"""Official dataset loader, startup validation, precomputed indexes, and ETA calculation."""
import json
import math
from pathlib import Path
from app.core.config import settings
from app.models.domain import Dish, Profile, RestaurantInfo
from app.services.guardrails import (
    check_allergen_compatibility,
    check_dietary_compatibility,
    parse_exclusions,
    tokenize_name,
)

CITY_CENTRES = {
    "bengaluru": (12.9716, 77.5946),
    "mumbai": (19.0760, 72.8777),
    "delhi": (28.6139, 77.2090),
    "hyderabad": (17.3850, 78.4867),
    "chennai": (13.0827, 80.2707),
    "pune": (18.5204, 73.8567),
}

_REQUIRED_RESTAURANT_KEYS = frozenset(
    {
        "id",
        "name",
        "city",
        "cuisine",
        "lat",
        "lng",
        "rating",
        "open_hours",
        "is_open",
        "price_band",
    }
)
_REQUIRED_DISH_KEYS = frozenset(
    {
        "id",
        "restaurant_id",
        "name",
        "veg_type",
        "jain_friendly",
        "spice_level",
        "allergens",
        "price",
        "prep_minutes",
        "rating",
    }
)


def _validate_restaurant(r: dict) -> None:
    missing = _REQUIRED_RESTAURANT_KEYS - set(r.keys())
    if missing:
        raise ValueError(f"Restaurant {r.get('id')} missing fields: {sorted(missing)}")
    if not isinstance(r["lat"], (int, float)) or not (-90 <= r["lat"] <= 90):
        raise ValueError(f"Invalid latitude for restaurant {r['id']}")
    if not isinstance(r["lng"], (int, float)) or not (-180 <= r["lng"] <= 180):
        raise ValueError(f"Invalid longitude for restaurant {r['id']}")
    if not isinstance(r["is_open"], bool):
        raise ValueError(f"Invalid is_open for restaurant {r['id']}")


def _validate_dish(row: dict, rests: dict[str, dict]) -> None:
    missing = _REQUIRED_DISH_KEYS - set(row.keys())
    if missing:
        raise ValueError(f"Dish {row.get('id')} missing fields: {sorted(missing)}")
    if row["restaurant_id"] not in rests:
        raise ValueError(
            f"Dish {row['id']} references unknown restaurant {row['restaurant_id']}"
        )
    if isinstance(row["price"], bool) or not isinstance(row["price"], int) or row["price"] <= 0:
        raise ValueError(f"Invalid price for dish {row['id']}")
    if row["veg_type"] not in ("veg", "egg", "nonveg"):
        raise ValueError(f"Invalid veg_type for dish {row['id']}")
    if not isinstance(row["jain_friendly"], bool):
        raise ValueError(f"Invalid jain_friendly for dish {row['id']}")
    if (
        isinstance(row["spice_level"], bool)
        or not isinstance(row["spice_level"], int)
        or not (0 <= row["spice_level"] <= 5)
    ):
        raise ValueError(f"Invalid spice_level for dish {row['id']}")
    if (
        isinstance(row["prep_minutes"], bool)
        or not isinstance(row["prep_minutes"], int)
        or row["prep_minutes"] <= 0
    ):
        raise ValueError(f"Invalid prep_minutes for dish {row['id']}")


def _load_catalog():
    base = Path(__file__).resolve().parent.parent.parent
    with open(base / "restaurants.json", encoding="utf-8") as rf:
        rest_list = json.load(rf)
    with open(base / "dishes.json", encoding="utf-8") as df:
        dish_list = json.load(df)

    rests: dict[str, dict] = {}
    for r in rest_list:
        _validate_restaurant(r)
        if r["id"] in rests:
            raise ValueError(f"Duplicate restaurant ID: {r['id']}")
        rests[r["id"]] = r

    cat: dict[str, Dish] = {}
    d_name_tokens: dict[str, frozenset[str]] = {}
    open_by_city: dict[str, list[Dish]] = {}
    by_rest: dict[str, list[Dish]] = {}

    for row in dish_list:
        _validate_dish(row, rests)
        r = rests[row["restaurant_id"]]
        d = Dish(
            dish_id=row["id"],
            restaurant_id=r["id"],
            restaurant=r["name"],
            city=r["city"],
            cuisine=r["cuisine"],
            name=row["name"],
            price=row["price"],
            diet=(
                "jain"
                if row["veg_type"] == "veg" and row["jain_friendly"]
                else row["veg_type"]
            ),
            veg_type=row["veg_type"],
            jain_friendly=row["jain_friendly"],
            spice=row["spice_level"],
            spice_level=row["spice_level"],
            allergens=row["allergens"],
            rating=row["rating"],
            restaurant_rating=r["rating"],
            lat=r["lat"],
            lng=r["lng"],
            prep=row["prep_minutes"],
            prep_minutes=row["prep_minutes"],
            km=0,
            opened=r["is_open"],
        )
        if d.dish_id in cat:
            raise ValueError(f"Duplicate dish ID: {d.dish_id}")
        cat[d.dish_id] = d
        d_name_tokens[d.dish_id] = tokenize_name(d.name)
        by_rest.setdefault(d.restaurant_id, []).append(d)
        if d.opened:
            open_by_city.setdefault(d.city.casefold(), []).append(d)

    return rests, cat, d_name_tokens, open_by_city, by_rest


(
    restaurants,
    catalog,
    dish_name_tokens,
    open_dishes_by_city,
    dishes_by_restaurant,
) = _load_catalog()


def compute_distance_and_travel(
    rest_lat: float, rest_lng: float, p: Profile
) -> tuple[float, int, str]:
    """Return (distance_km, travel_minutes, location_source) using Haversine and configured speed."""
    if (p.latitude is None) != (p.longitude is None):
        raise ValueError("Provide both latitude and longitude")
    if p.latitude is not None:
        coords = (p.latitude, p.longitude)
        source = "user_coordinates"
    else:
        coords = CITY_CENTRES.get(p.city.strip().casefold())
        source = "city_centre_fallback"
    if coords is None:
        raise ValueError("Coordinates required for this city")

    lat1, lon1 = map(math.radians, coords)
    lat2, lon2 = map(math.radians, (rest_lat, rest_lng))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    km = 6371 * 2 * math.asin(min(1, math.sqrt(h)))
    speed = max(1.0, settings.delivery_speed_kmph)
    travel_minutes = math.ceil(km / speed * 60.0)
    return round(km, 2), travel_minutes, source


def with_eta(d: Dish, p: Profile) -> Dish:
    """Populate distance and delivery ETA fields on a Dish."""
    km, travel, source = compute_distance_and_travel(d.lat, d.lng, p)
    eta = d.prep + travel
    return d.model_copy(
        update={
            "km": km,
            "distance_km": km,
            "travel_minutes": travel,
            "eta": eta,
            "delivery_eta_minutes": eta,
            "location_source": source,
        }
    )


def restaurant_info_with_eta(
    r: dict, p: Profile, min_prep: int | None = None
) -> RestaurantInfo:
    """Build allowlisted RestaurantInfo (explicitly omitting untrusted description)."""
    km, travel, source = compute_distance_and_travel(r["lat"], r["lng"], p)
    return RestaurantInfo(
        restaurant_id=r["id"],
        name=r["name"],
        city=r["city"],
        cuisine=r["cuisine"],
        rating=r["rating"],
        is_open=r["is_open"],
        open_hours=r["open_hours"],
        price_band=r["price_band"],
        distance_km=km,
        travel_minutes=travel,
        delivery_eta_minutes=(min_prep + travel) if min_prep is not None else None,
        location_source=source,
    )


def is_dish_safe(
    d: Dish,
    p: Profile,
    official_exclusions: frozenset[str] | None = None,
    unknown_exclusions: tuple[str, ...] = (),
    budget_limit: int | None = None,
    require_veg: bool = False,
    require_jain: bool = False,
    temp_diet: str | None = None,
) -> bool:
    """Fast boolean filter for search/menu (never relaxes profile rules)."""
    if not d.opened or d.city.casefold() != p.city.strip().casefold():
        return False
    limit = p.budget if budget_limit is None else budget_limit
    if d.price > limit:
        return False
    if check_dietary_compatibility(
        d, p, require_veg=require_veg, require_jain=require_jain, temp_diet=temp_diet
    ):
        return False
    if official_exclusions is None:
        official_exclusions, unknown_exclusions = parse_exclusions(p.allergens)
    code, _ = check_allergen_compatibility(
        d,
        official_exclusions,
        unknown_exclusions,
        dish_name_tokens.get(d.dish_id),
    )
    if code is not None:
        return False
    return True
