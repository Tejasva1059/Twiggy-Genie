"""Centralized dietary and allergen guardrails independent of any AI agent."""
import re
from app.core.errors import CommerceError
from app.models.domain import OFFICIAL_ALLERGENS, Dish, Profile

_OFFICIAL_SET = frozenset(OFFICIAL_ALLERGENS)

# Canonical allergen -> ingredient keywords for conservative dish-name matching
_INGREDIENT_KEYWORDS: dict[str, frozenset[str]] = {
    "peanut": frozenset({"peanut", "peanuts", "groundnut", "groundnuts", "moongphali"}),
    "tree_nut": frozenset(
        {
            "almond",
            "almonds",
            "cashew",
            "cashews",
            "walnut",
            "walnuts",
            "pistachio",
            "pistachios",
            "hazelnut",
            "hazelnuts",
            "kaju",
            "badam",
        }
    ),
    "dairy": frozenset(
        {
            "milk",
            "dairy",
            "paneer",
            "cheese",
            "butter",
            "curd",
            "ghee",
            "cream",
            "yogurt",
            "malai",
            "lassi",
            "kheer",
            "rasmalai",
            "gulab",
        }
    ),
    "gluten": frozenset({"wheat", "gluten", "maida", "naan", "roti", "paratha", "kulcha"}),
    "soy": frozenset({"soy", "soya", "soybean", "soybeans", "tofu"}),
    "egg": frozenset({"egg", "eggs", "anda", "omelette"}),
    "shellfish": frozenset({"prawn", "prawns", "shrimp", "crab", "shellfish", "lobster"}),
}

_DIRECT_ALIASES: dict[str, tuple[str, ...]] = {
    "peanut": ("peanut",),
    "peanuts": ("peanut",),
    "groundnut": ("peanut",),
    "groundnuts": ("peanut",),
    "moongphali": ("peanut",),
    "tree_nut": ("tree_nut",),
    "tree nut": ("tree_nut",),
    "tree nuts": ("tree_nut",),
    "tree-nut": ("tree_nut",),
    "tree-nuts": ("tree_nut",),
    "almond": ("tree_nut",),
    "almonds": ("tree_nut",),
    "cashew": ("tree_nut",),
    "cashews": ("tree_nut",),
    "walnut": ("tree_nut",),
    "walnuts": ("tree_nut",),
    "pistachio": ("tree_nut",),
    "pistachios": ("tree_nut",),
    "hazelnut": ("tree_nut",),
    "hazelnuts": ("tree_nut",),
    "nut": ("peanut", "tree_nut"),
    "nuts": ("peanut", "tree_nut"),
    "dairy": ("dairy",),
    "milk": ("dairy",),
    "lactose": ("dairy",),
    "paneer": ("dairy",),
    "cheese": ("dairy",),
    "butter": ("dairy",),
    "curd": ("dairy",),
    "ghee": ("dairy",),
    "cream": ("dairy",),
    "yogurt": ("dairy",),
    "gluten": ("gluten",),
    "wheat": ("gluten",),
    "maida": ("gluten",),
    "soy": ("soy",),
    "soya": ("soy",),
    "soybean": ("soy",),
    "soybeans": ("soy",),
    "tofu": ("soy",),
    "egg": ("egg",),
    "eggs": ("egg",),
    "anda": ("egg",),
    "shellfish": ("shellfish",),
    "prawn": ("shellfish",),
    "prawns": ("shellfish",),
    "shrimp": ("shellfish",),
    "crab": ("shellfish",),
}

_ALLOWED_VEG_TYPES = {
    "veg": frozenset({"veg"}),
    "jain": frozenset({"veg"}),
    "eggetarian": frozenset({"veg", "egg"}),
    "nonveg": frozenset({"veg", "egg", "nonveg"}),
}

_DIET_STRICTNESS = {
    "nonveg": 0,
    "eggetarian": 1,
    "veg": 2,
    "jain": 3,
}


def combine_diet_restrictions(profile_diet: str, temp_diet: str | None = None) -> str:
    """Return the stricter of profile_diet and temp_diet; never weakens profile_diet."""
    if not temp_diet or temp_diet not in _DIET_STRICTNESS:
        return profile_diet
    return (
        temp_diet
        if _DIET_STRICTNESS[temp_diet] > _DIET_STRICTNESS[profile_diet]
        else profile_diet
    )


def tokenize_name(name: str) -> frozenset[str]:
    """Word-boundary tokenization avoiding false substring matches like eggplant/veggie."""
    return frozenset(re.findall(r"[a-z]+", name.lower()))


def parse_exclusions(
    profile_allergens: list[str], extra_avoid: str = ""
) -> tuple[frozenset[str], tuple[str, ...]]:
    """Return (canonical_official_exclusions, unknown_unverifiable_allergens)."""
    official: set[str] = set()
    unknown: list[str] = []
    seen_unknown: set[str] = set()

    raw_items: list[str] = list(profile_allergens)
    if extra_avoid:
        # Split on commas or whitespace, while preserving multi-word 'tree nut(s)'
        cleaned = re.sub(r"\btree[\s_-]+nuts?\b", "tree_nut", extra_avoid.lower())
        raw_items.extend(part for part in re.split(r"[\s,;]+", cleaned) if part)

    for raw in raw_items:
        norm = re.sub(r"\s+", " ", raw.strip().lower())
        if not norm:
            continue
        mapped = _DIRECT_ALIASES.get(norm)
        if mapped:
            official.update(mapped)
        elif norm in _OFFICIAL_SET:
            official.add(norm)
        elif norm not in seen_unknown:
            seen_unknown.add(norm)
            unknown.append(norm)

    return frozenset(official), tuple(unknown)


def check_dietary_compatibility(
    d: Dish,
    p: Profile,
    require_veg: bool = False,
    require_jain: bool = False,
    temp_diet: str | None = None,
) -> str | None:
    """Return None if diet is compatible, else a human-readable violation reason."""
    eff_diet = combine_diet_restrictions(p.diet, temp_diet)
    if d.veg_type not in _ALLOWED_VEG_TYPES[eff_diet]:
        return f"Dish '{d.name}' ({d.veg_type}) violates {eff_diet} dietary restriction"
    if eff_diet == "jain" and not d.jain_friendly:
        return f"Dish '{d.name}' is not Jain-friendly"
    if require_veg and d.veg_type != "veg":
        return f"Dish '{d.name}' ({d.veg_type}) violates vegetarian filter"
    if require_jain and not (d.veg_type == "veg" and d.jain_friendly):
        return f"Dish '{d.name}' is not Jain-friendly"
    return None


def check_allergen_compatibility(
    d: Dish,
    official_exclusions: frozenset[str],
    unknown_exclusions: tuple[str, ...] = (),
    dish_name_tokens: frozenset[str] | None = None,
) -> tuple[str | None, str | None]:
    """
    Check dish against official and unknown allergens.
    Returns (error_code, reason) or (None, None) if safe.
    """
    dish_allergens = frozenset(d.allergens)
    overlap = official_exclusions & dish_allergens
    if overlap:
        return (
            "ALLERGEN_CONFLICT",
            f"Dish '{d.name}' contains excluded allergen(s): {', '.join(sorted(overlap))}",
        )

    tokens = dish_name_tokens if dish_name_tokens is not None else tokenize_name(d.name)
    for exc in official_exclusions:
        kw = _INGREDIENT_KEYWORDS.get(exc)
        if kw and (kw & tokens):
            return (
                "ALLERGEN_CONFLICT",
                f"Dish '{d.name}' may contain excluded allergen '{exc}' based on dish name",
            )

    for unk in unknown_exclusions:
        unk_tokens = tokenize_name(unk)
        if unk_tokens and (unk_tokens & tokens):
            return (
                "ALLERGEN_CONFLICT",
                f"Dish '{d.name}' matches excluded allergen '{unk}'",
            )

    if unknown_exclusions:
        return (
            "ALLERGEN_UNVERIFIED",
            f"Cannot reliably verify dish '{d.name}' for unverified allergen(s): "
            f"{', '.join(unknown_exclusions)}. Dataset only labels official allergens "
            f"({', '.join(OFFICIAL_ALLERGENS)}).",
        )

    return None, None


def enforce_dish_guardrails(
    d: Dish,
    p: Profile,
    extra_avoid: str = "",
    require_veg: bool = False,
    require_jain: bool = False,
    dish_name_tokens: frozenset[str] | None = None,
    temp_diet: str | None = None,
) -> None:
    """Raise structured CommerceError if dish violates availability, city, diet, or allergens."""
    if not d.opened:
        raise CommerceError(
            "RESTAURANT_CLOSED",
            f"Restaurant '{d.restaurant}' ({d.restaurant_id}) is currently closed",
        )
    if d.city.casefold() != p.city.strip().casefold():
        raise CommerceError(
            "RESTAURANT_OUTSIDE_CITY",
            f"Restaurant '{d.restaurant}' is in {d.city}, outside your city ({p.city})",
        )
    diet_err = check_dietary_compatibility(
        d, p, require_veg=require_veg, require_jain=require_jain, temp_diet=temp_diet
    )
    if diet_err:
        raise CommerceError("DIET_RESTRICTION", diet_err)

    official, unknown = parse_exclusions(p.allergens, extra_avoid)
    code, reason = check_allergen_compatibility(d, official, unknown, dish_name_tokens)
    if code:
        raise CommerceError(code, reason)
