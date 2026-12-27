"""Deterministic, explainable recommendation and IST time-based meal ranking."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from app.models.domain import Dish, Preferences, Profile

try:
    _IST = ZoneInfo("Asia/Kolkata")
except ZoneInfoNotFoundError:
    _IST = timezone(timedelta(hours=5, minutes=30), name="IST")


def get_ist_meal_period(now: datetime | None = None) -> str:
    dt = now.astimezone(_IST) if (now and now.tzinfo) else (now or datetime.now(_IST))
    h = dt.hour
    if 6 <= h < 11:
        return "breakfast"
    if 11 <= h < 15:
        return "lunch"
    if 15 <= h < 19:
        return "evening_snacks"
    if 19 <= h < 23:
        return "dinner"
    return "late_night"


_MEAL_KEYWORDS = {
    "breakfast": ("idli", "dosa", "vada", "poha", "upma", "paratha", "tea", "coffee"),
    "lunch": ("thali", "biryani", "rice", "dal", "paneer", "curry", "khichdi"),
    "evening_snacks": ("chaat", "samosa", "vada pav", "pav bhaji", "momos", "pakora"),
    "dinner": ("biryani", "paneer", "tikka", "naan", "curry", "fried rice", "noodles"),
    "late_night": ("biryani", "fried rice", "noodles", "roll", "pizza", "burger"),
}


def explain_recommendation(d: Dish, meal_period: str, prefs: Preferences | None = None) -> str:
    reasons = [d.diet, f"₹{d.price}", f"~{d.eta} min", f"rating {d.rating}"]
    if prefs and prefs.personalization_enabled:
        if d.cuisine in prefs.favourite_cuisines:
            reasons.append(f"matches favourite cuisine ({d.cuisine})")
        if d.name in prefs.favourite_dishes:
            reasons.append("matches favourite dish")
    if any(k in d.name.lower() for k in _MEAL_KEYWORDS.get(meal_period, ())):
        reasons.append(f"fits {meal_period.replace('_', ' ')}")
    return "Recommended because it is " + ", ".join(reasons) + "."


def rank_eligible_dishes(
    dishes: list[Dish],
    profile: Profile,
    prefs: Preferences | None = None,
    category: str | None = None,
    now: datetime | None = None,
) -> list[tuple[Dish, str]]:
    """Deterministically rank already-eligible dishes with explainable reasons."""
    meal_period = get_ist_meal_period(now)
    meal_kw = _MEAL_KEYWORDS.get(meal_period, ())

    def score(d: Dish) -> tuple:
        if category == "budget_friendly":
            return (d.price, -d.rating, d.dish_id)
        if category == "fast_delivery":
            return (d.eta, -d.rating, d.dish_id)
        if category == "highly_rated":
            return (-d.rating, -d.restaurant_rating, d.dish_id)
        if category == "less_spicy":
            return (d.spice, -d.rating, d.dish_id)
        if category == "spicy":
            return (-d.spice, -d.rating, d.dish_id)

        bonus = 0.0
        if prefs and prefs.personalization_enabled:
            if d.cuisine in prefs.favourite_cuisines:
                bonus += 1.5
            if d.name in prefs.favourite_dishes:
                bonus += 2.0
            if d.restaurant in prefs.favourite_restaurants:
                bonus += 1.0
            derived = prefs.derived_from_history or {}
            if d.cuisine in derived.get("top_cuisines", []):
                bonus += 0.75
            if d.name in derived.get("top_dishes", []):
                bonus += 1.0
            if prefs.preferred_spice is not None:
                bonus -= abs(d.spice - prefs.preferred_spice) * 0.3
        if any(k in d.name.lower() for k in meal_kw):
            bonus += 0.5
        return (-(d.rating + bonus), d.eta, d.price, d.dish_id)

    ordered = sorted(dishes, key=score)
    return [(d, explain_recommendation(d, meal_period, prefs)) for d in ordered]
