"""Shared structured intent extraction, Unicode/language normalization, and dish-matching safety."""
from __future__ import annotations

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, Field

from app.services.guardrails import parse_exclusions


CUISINE_KEYWORDS: dict[str, str] = {
    "chinese": "Chinese",
    "south indian": "South Indian",
    "north indian": "North Indian",
    "italian": "Italian",
    "dessert": "Desserts",
    "desserts": "Desserts",
    "sweets": "Desserts",
    "sweet": "Desserts",
    "mithai": "Desserts",
    "fast food": "Fast Food",
    "street food": "Street Food",
    "mughlai": "Mughlai",
    "biryani": "Biryani",
    "cafe": "Cafe",
    "bakery": "Bakery",
    "healthy": "Healthy",
}

ALLERGEN_ALIAS_PATTERNS: list[tuple[str, str]] = [
    (r"\b(peanuts?|groundnuts?|moongfali|mungfali)\b", "peanut"),
    (r"\b(tree[\s_-]?nuts?|nuts?|cashews?|kaju|almonds?|badam|walnuts?|pistachios?)\b", "tree_nut"),
    (r"\b(dairy|milk|doodh|lactose|butter|cheese|cream|ghee)\b", "dairy"),
    (r"\b(soy|soya|soybeans?)\b", "soy"),
    (r"\b(eggs?|anda|ande)\b", "egg"),
    (r"\b(gluten|wheat|maida|atta|gehu)\b", "gluten"),
    (r"\b(seafood|shellfish|prawns?|shrimps?|fish|crab|jhinga|machhli)\b", "shellfish"),
    (r"\b(sesame|til)\b", "sesame"),
]

_WORD_NUMBERS: dict[str, int] = {
    "one": 1,
    "ek": 1,
    "two": 2,
    "do": 2,
    "three": 3,
    "teen": 3,
    "four": 4,
    "char": 4,
    "five": 5,
    "paanch": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "das": 10,
}

_STOPWORDS = {
    "a",
    "an",
    "the",
    "to",
    "in",
    "into",
    "for",
    "of",
    "on",
    "at",
    "my",
    "our",
    "me",
    "i",
    "want",
    "would",
    "like",
    "order",
    "get",
    "give",
    "add",
    "daalo",
    "mangao",
    "karo",
    "kardo",
    "please",
    "pls",
    "plz",
    "group",
    "cart",
    "food",
    "dish",
    "item",
    "meal",
    "dinner",
    "lunch",
    "breakfast",
    "snacks",
    "snack",
    "office",
    "everyone",
    "person",
    "each",
    "total",
    "per",
    "something",
    "kuch",
    "nice",
    "good",
    "light",
    "heavy",
    "that",
    "which",
    "arrives",
    "arrive",
    "delivery",
    "deliver",
    "delivered",
    "within",
    "under",
    "below",
    "less",
    "than",
    "max",
    "maximum",
    "budget",
    "forgot",
    "mention",
    "cannot",
    "cant",
    "eat",
    "follow",
    "restrictions",
    "restriction",
    "mujhe",
    "se",
    "hai",
    "dalna",
    "daalna",
    "mat",
    "this",
    "severe",
    "severely",
    "remember",
    "remembered",
    "just",
    "check",
    "unsafe",
    "consume",
    "bahut",
    "either",
    "all",
    "orders",
    "apply",
    "are",
    "is",
    "have",
    "has",
    "ke",
    "andar",
    "niche",
    "swap",
    "replace",
    "substitute",
    "switch",
    "change",
    "instead",
    "spicy",
    "teekha",
    "mild",
    "veg",
    "vegetarian",
    "jain",
    "eggetarian",
    "nonveg",
    "without",
    "no",
    "avoid",
    "free",
    "bina",
    "allergic",
    "allergy",
    "am",
    "with",
    "and",
    "or",
}

_PLURAL_SPELLING_MAP: dict[str, str] = {
    "biryanis": "biryani",
    "biriyanis": "biryani",
    "biriyani": "biryani",
    "dosas": "dosa",
    "pizzas": "pizza",
    "burgers": "burger",
    "noodles": "noodle",
    "rolls": "roll",
    "momos": "momo",
    "samosas": "samosa",
    "thalis": "thali",
    "curries": "curry",
    "desserts": "dessert",
    "sweets": "sweet",
    "parathas": "paratha",
    "naans": "naan",
    "rotis": "roti",
    "idlis": "idli",
    "vadas": "vada",
    "tikkas": "tikka",
    "kebabs": "kebab",
    "kababs": "kebab",
    "kabab": "kebab",
    "pastas": "pasta",
    "sandwiches": "sandwich",
    "wraps": "wrap",
    "bowls": "bowl",
    "chilli": "chilli",
    "chili": "chilli",
}


def normalize_text(text: str) -> str:
    """Normalize Unicode punctuation, smart apostrophes, whitespace, and casing."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", text)
    s = (
        s.replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u00a0", " ")
    )
    s = re.sub(r"\s+", " ", s).strip()
    return s


def normalize_dish_token(tok: str) -> str:
    t = tok.lower().strip(".,!?\"'()[]{}:;")
    if t in _PLURAL_SPELLING_MAP:
        return _PLURAL_SPELLING_MAP[t]
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    if len(t) > 4 and t.endswith("es") and not t.endswith("ses"):
        return t[:-2]
    if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
        return t[:-1]
    return t


def meaningful_dish_tokens(text: str) -> list[str]:
    raw = re.findall(r"[a-zA-Z]+", normalize_text(text).lower())
    out: list[str] = []
    for w in raw:
        if w in _STOPWORDS:
            continue
        nw = normalize_dish_token(w)
        if nw and nw not in _STOPWORDS and nw not in out:
            out.append(nw)
    return out


def dish_matches_request(dish_name: str, dish_cuisine: str, requested_query: str) -> bool:
    """Strictly verify every meaningful token of requested_query appears in dish_name or cuisine.

    Prevents silently dropping rare/unavailable modifiers (e.g. 'dragonfruit dosa' -> 'Masala Dosa',
    or 'chicken biryani' -> 'Chicken Kathi Roll').
    """
    req_tokens = meaningful_dish_tokens(requested_query)
    if not req_tokens:
        return True
    name_tokens = {normalize_dish_token(w) for w in re.findall(r"[a-zA-Z]+", dish_name.lower())}
    cuisine_tokens = {normalize_dish_token(w) for w in re.findall(r"[a-zA-Z]+", dish_cuisine.lower())}
    combined = name_tokens | cuisine_tokens
    for rt in req_tokens:
        if rt in combined:
            continue
        if any(rt in ct or ct in rt for ct in name_tokens if len(ct) >= 4 and len(rt) >= 4):
            continue
        return False
    return True


class ExtractedIntent(BaseModel):
    action: Literal[
        "order",
        "search",
        "modify_qty",
        "remove",
        "replace",
        "preview",
        "confirm",
        "decline",
        "track",
        "cancel",
        "group_create",
        "group_view",
        "group_lock",
        "group_unlock",
        "group_preview",
        "group_add",
        "declare_constraints",
        "clarify",
        "negated",
        "unknown",
    ] = "order"
    dish_name: str | None = None
    cuisine: str | None = None
    restaurant_name: str | None = None
    quantity: int = Field(default=1, ge=1, le=50)
    quantity_explicit: bool = False
    ordinal_index: int | None = None
    people_count: int | None = None
    max_item_price: int | None = None
    max_total_budget: int | None = None
    is_strict_under: bool = False
    per_person_budget: int | None = None
    max_eta: int | None = None
    min_rating: float | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    dietary_restrictions: list[str] = Field(default_factory=list)
    allergen_exclusions: list[str] = Field(default_factory=list)
    negated: bool = False
    negation_type: Literal["action", "ingredient"] | None = None
    is_question: bool = False
    is_replacement: bool = False
    is_removal: bool = False
    is_clear: bool = False
    is_recommendation: bool = False
    confirmation_intent: Literal["YES", "NO"] | None = None
    group_context: bool = False
    clarification_reason: str | None = None


_PRICE_PATTERN = re.compile(
    r"(?P<kw>under|below|less than|within|max(?:imum)?|budget|up to|upto)?\s*"
    r"(?:₹|rs\.?|inr)\s*(?P<amt1>\d+)"
    r"(?:\s*(?P<post1>ke andar|ke niche|or less|total|each|per person))?"
    r"|(?P<kw2>under|below|less than|within|max(?:imum)?|budget|up to|upto)\s*"
    r"(?:₹|rs\.?|inr)?\s*(?P<amt2>\d+)"
    r"(?:\s*(?P<post2>rupees?|rs\.?|inr|total|each|per person))?"
    r"|(?P<amt3>\d+)\s*(?:rupees?|rs\.?|inr)\s*(?P<post3>ke andar|ke niche|total|each|per person)?",
    re.IGNORECASE,
)


_ETA_PATTERN = re.compile(
    r"(?:(?:within|in|under|below|max(?:imum)?)\s+)?(\d+)\s*(?:min|mins|minute|minutes)(?:\s*ke\s*andar)?\b",
    re.IGNORECASE,
)


def extract_intent(raw_text: str) -> ExtractedIntent:
    """Deterministically extract structured ordering/group intent from normalized user text."""
    norm = normalize_text(raw_text)
    low = norm.lower()
    is_question = "?" in low or bool(
        re.match(r"^(?:is|are|can|could|should|would|what|how|show|view|check|kitna|kya)\b", low)
    )
    group_ctx = any(
        kw in low for kw in ("group order", "group cart", "everyone spending", "group budget", "group")
    )

    # Extract allergen exclusions first so "no peanuts" / "I don't want chicken" are distinguished
    allergens: list[str] = []
    if re.search(
        r"\b(without|allerg\w*|no|avoid|free|bina|don'?t want|do not want|cannot eat|can'?t eat|cannot consume|can'?t consume|unsafe|mat dalna|mat daalna)\b",
        low,
    ):
        for pat, canon in ALLERGEN_ALIAS_PATTERNS:
            if re.search(pat, low):
                if canon not in allergens:
                    allergens.append(canon)
        # Also run official guardrail parser on exclusion phrase
        official_ex, _ = parse_exclusions([], low)
        for a in official_ex:
            if a not in allergens:
                allergens.append(a)

    # Distinguish ingredient exclusion ("no peanuts", "I don't want chicken") vs action negation ("Don't add dosa")
    has_action_neg = bool(
        re.search(
            r"\b(?:don'?t|do not|never|please don'?t)\s+(?:add|order|place|lock|unlock|confirm|buy|remove|cancel|clear|empty|replace|swap)\b"
            r"|\b(?:mat|nahi)\s+(?:add|order|karo|karna|lock)\b"
            r"|(?:order|add|lock)\s+(?:mat|nahi)\s*(?:karo|karna)?\b",
            low,
        )
    )
    if has_action_neg:
        return ExtractedIntent(
            action="negated",
            negated=True,
            negation_type="action",
            is_question=is_question,
            is_recommendation=bool(re.search(r"\b(show|suggest|recommend|list|options?|find)\b", low)),
            group_context=group_ctx,
            allergen_exclusions=allergens,
        )

    # Bare ingredient preference ("I don't want chicken") without an add/order verb -> treat as constraint/negation
    if re.search(r"\b(?:i\s+don'?t\s+want|do not want)\s+\w+", low) and not re.search(
        r"\b(add|order|search|find|show|want to order)\b", low
    ):
        return ExtractedIntent(
            action="negated",
            negated=True,
            negation_type="ingredient",
            is_question=is_question,
            group_context=group_ctx,
            allergen_exclusions=allergens,
        )

    # 1. Extract & strip ETA / duration expressions FIRST so "within 5 minutes" is NEVER parsed as ₹5
    eta_m = _ETA_PATTERN.search(low)
    max_eta = int(eta_m.group(1)) if eta_m else None
    text_no_eta = _ETA_PATTERN.sub(" ", low)

    # 1b. Extract & strip named restaurant ("from Spice House 7", "at Biryani Hub 96") BEFORE quantity
    restaurant_name: str | None = None
    rest_m = re.search(
        r"\b(?:from|at)\s+([a-z][a-z\s]{1,35}?\s+\d+)\b",
        text_no_eta,
    )
    if rest_m:
        restaurant_name = rest_m.group(1).strip()
        text_no_eta = text_no_eta[: rest_m.start()] + " " + text_no_eta[rest_m.end() :]

    # 2. Extract currency / budget limits BEFORE quantity
    max_total: int | None = None
    max_item: int | None = None
    per_person: int | None = None
    strict_under = False
    pm = _PRICE_PATTERN.search(text_no_eta)
    if pm:
        raw_amt = pm.group("amt1") or pm.group("amt2") or pm.group("amt3")
        kw = (pm.group("kw") or pm.group("kw2") or "").lower()
        post = (pm.group("post1") or pm.group("post2") or pm.group("post3") or "").lower()
        amt = int(raw_amt)
        strict_under = kw in ("under", "below", "less than")
        eff_amt = amt - 1 if strict_under else amt
        if "per person" in post or "for everyone" in low:
            if "per person" in post:
                per_person = eff_amt
            else:
                max_total = eff_amt
        elif "each" in post:
            max_item = eff_amt
        else:
            max_total = eff_amt

    text_no_price = _PRICE_PATTERN.sub(" ", text_no_eta)

    # Extract ordinal selection ("the second one", "last one", "dusra") BEFORE quantity extraction
    ordinal_index: int | None = None
    _ORDINAL_MAP = {
        "first": 0, "1st": 0,
        "second": 1, "2nd": 1, "dusra": 1,
        "third": 2, "3rd": 2, "tisra": 2,
        "fourth": 3, "4th": 3,
        "fifth": 4, "5th": 4,
        "last": -1, "aakhri": -1,
    }
    _ord_pat = re.compile(
        r"\b(?:the\s+)?(first|second|third|fourth|fifth|last|1st|2nd|3rd|4th|5th|dusra|tisra|aakhri)(?:\s+one)?\b",
        re.IGNORECASE,
    )
    ord_m = _ord_pat.search(text_no_price)
    if ord_m:
        ordinal_index = _ORDINAL_MAP.get(ord_m.group(1).lower())
        text_no_price = _ord_pat.sub(" ", text_no_price)

    # People count ("for two", "for 3")
    people_count: int | None = None
    pm_ppl = re.search(r"\bfor\s+(one|two|three|four|five|ek|do|teen|\d+)\b", text_no_price)
    if pm_ppl:
        rp = pm_ppl.group(1)
        people_count = int(rp) if rp.isdigit() else _WORD_NUMBERS.get(rp)

    # Quantity extraction (safe from ETA, currency, and ordinal references)
    qty = 1
    qty_explicit = False
    qm = re.search(
        r"\b(one|two|three|four|five|six|seven|eight|nine|ten|ek|do|teen|char|paanch|das|[1-9]\d?)\b",
        text_no_price,
    )
    if qm:
        rq = qm.group(1)
        qty = int(rq) if rq.isdigit() else _WORD_NUMBERS.get(rq, 1)
        qty_explicit = True
    elif people_count and people_count > 1:
        qty = people_count
        qty_explicit = True

    # Ensure text_no_eta passed to dish-name cleanup below has BOTH eta and price stripped
    text_no_eta = text_no_price

    if max_total is not None and max_item is None:
        max_item = max_total // max(1, qty)
    elif max_item is not None and max_total is None:
        max_total = max_item * max(1, qty)

    # Diet
    diets: list[str] = []
    if re.search(r"\bjain\b", low):
        diets.append("jain")
    if re.search(r"\b(veg|vegetarian)\b", low):
        diets.append("veg")
    if re.search(r"\beggetarian\b", low):
        diets.append("eggetarian")

    # Spice
    min_spice: int | None = None
    max_spice: int | None = None
    if re.search(r"\b(less spicy|mild|not spicy)\b", low):
        max_spice = 2
    elif re.search(r"\b(spicy|teekha|hot)\b", low):
        min_spice = 3

    # Cuisine
    cuisine: str | None = None
    for kw, canon_c in sorted(CUISINE_KEYWORDS.items(), key=lambda x: -len(x[0])):
        if re.search(r"\b" + re.escape(kw) + r"\b", low):
            cuisine = canon_c
            break

    # Standalone dietary / allergy declaration check BEFORE group_view fallback
    cleaned_pre = re.sub(r"[,.;:!?]+", " ", text_no_price)
    cleaned_pre = re.sub(
        r"\b(add|daalo|mangao|order|get|give|show|find|suggest|make|it|to|in|into|my|our|the|a|an|for|group|order|cart|"
        r"please|karo|kardo|total|each|per|person|everyone|under|below|within|budget|max|maximum|less|than|rupees|inr|rs|"
        r"office|dinner|lunch|breakfast|without|allergic|allergy|am|i|avoid|no|free|bina|soy|soya|peanut|peanuts|nut|nuts|"
        r"tree_nut|milk|dairy|doodh|egg|eggs|anda|gluten|wheat|gehu|moongfali|kaju|badam|jhinga|veg|vegetarian|jain|eggetarian|"
        r"spicy|teekha|mild|minutes|minute|min|food|dish|meal|light|something|kuch|that|which|arrives|arrive|me|want|would|like|"
        r"have|has|forgot|mention|cannot|cant|eat|consume|follow|restrictions|restriction|mujhe|se|hai|dalna|daalna|mat|this|ke|"
        r"severe|severely|remember|remembered|just|check|unsafe|bahut|either|all|orders|apply|are|is)\b",
        " ",
        cleaned_pre,
    )
    cleaned_pre = re.sub(r"\b\d+\b", " ", cleaned_pre)
    cleaned_pre = re.sub(r"\b(" + "|".join(_WORD_NUMBERS.keys()) + r")\b", " ", cleaned_pre)
    pre_toks = [w for w in re.findall(r"[a-zA-Z]+", cleaned_pre) if w.lower() not in _STOPWORDS]
    has_order_verb = bool(
        re.search(
            r"\b(add|daalo|mangao|get|give|show|find|suggest|search|create|start|lock|unlock|preview|remove|replace|swap|make)\b",
            low,
        )
        or (re.search(r"\border\b", low) and not re.search(r"\b(group|this|my|the|for)\s+order\b", low))
    )
    is_food_request = bool(
        re.search(r"\b(food|meal|lunch|dinner|breakfast|snacks?|khana)\b", low)
    ) and not re.search(r"\b(follow|restrictions?|allergic|allergy)\b", low)
    if (allergens or diets) and not has_order_verb and not pre_toks and not is_food_request:
        return ExtractedIntent(
            action="declare_constraints",
            dietary_restrictions=diets,
            allergen_exclusions=allergens,
            is_question=is_question,
            group_context=group_ctx,
        )

    # Group actions
    if group_ctx:
        if re.search(r"\b(create|start|banao|shuru)\b", low) and not is_question:
            return ExtractedIntent(
                action="group_create",
                max_total_budget=max_total or 1500,
                group_context=True,
                is_question=is_question,
            )
        if re.search(r"\bunlock\b", low) and not is_question:
            return ExtractedIntent(action="group_unlock", group_context=True, is_question=is_question)
        if re.search(r"\block\b", low) and not is_question:
            return ExtractedIntent(action="group_lock", group_context=True, is_question=is_question)
        if re.search(r"\bpreview\b", low) and not is_question:
            return ExtractedIntent(action="group_preview", group_context=True, is_question=is_question)
        if is_question or "everyone spending" in low or "how much" in low or re.search(r"\b(show|view)\b", low):
            return ExtractedIntent(action="group_view", group_context=True, is_question=is_question)

    # Dish query extraction: strip known modifiers, punctuation, and stopwords
    cleaned = re.sub(r"[,.;:!?]+", " ", text_no_eta)
    cleaned = re.sub(r"\b[dr]\d{3,4}\b", " ", cleaned)
    cleaned = re.sub(
        r"\b(add|daalo|mangao|order|get|give|show|find|suggest|make|remove|delete|drop|clear|empty|hatao|hata|nikal|"
        r"replace|swap|switch|change|substitute|instead|it|to|in|into|my|our|the|a|an|for|group|order|cart|"
        r"please|karo|kardo|total|each|per|person|everyone|under|below|within|budget|max|maximum|less|than|rupees|inr|rs|"
        r"office|dinner|lunch|breakfast|without|allergic|allergy|am|i|avoid|no|free|bina|soy|soya|peanut|peanuts|nut|nuts|"
        r"tree_nut|milk|dairy|doodh|egg|eggs|anda|gluten|wheat|gehu|moongfali|kaju|badam|jhinga|veg|vegetarian|jain|eggetarian|"
        r"spicy|teekha|mild|minutes|minute|min|food|dish|meal|light|something|kuch|that|which|arrives|arrive|me|want|would|like|"
        r"have|has|forgot|mention|cannot|cant|eat|follow|restrictions|restriction|mujhe|se|hai|dalna|daalna|ke)\b",
        " ",
        cleaned,
    )
    cleaned = re.sub(r"\b\d+\b", " ", cleaned)
    cleaned = re.sub(r"\b(" + "|".join(_WORD_NUMBERS.keys()) + r")\b", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    # Filter out any remaining stopwords/non-alpha tokens
    dish_toks = [
        w for w in re.findall(r"[a-zA-Z]+", cleaned) if w.lower() not in _STOPWORDS
    ]
    cleaned = " ".join(dish_toks)

    action = "group_add" if (group_ctx and re.search(r"\b(add|daalo|mangao)\b", low)) else "order"
    if action == "group_add" and not cleaned and not cuisine:
        return ExtractedIntent(
            action="clarify",
            group_context=True,
            clarification_reason="Which dish would you like to add to your group order?",
        )

    return ExtractedIntent(
        action=action,
        dish_name=cleaned or None,
        cuisine=cuisine,
        restaurant_name=restaurant_name,
        quantity=qty,
        quantity_explicit=qty_explicit,
        ordinal_index=ordinal_index,
        people_count=people_count,
        max_item_price=max_item,
        max_total_budget=max_total,
        is_strict_under=strict_under,
        per_person_budget=per_person,
        max_eta=max_eta,
        min_spice=min_spice,
        max_spice=max_spice,
        dietary_restrictions=diets,
        allergen_exclusions=allergens,
        is_question=is_question,
        is_replacement=bool(re.search(r"\b(replace|swap|switch|change|substitute|instead)\b", low)),
        is_removal=bool(re.search(r"\b(remove|delete|drop|hatao|hata|nikal)\b", low)),
        is_clear=bool(re.search(r"\b(clear|empty)\b.*\b(cart|basket)\b|\bclear cart\b", low)),
        is_recommendation=bool(re.search(r"\b(show|suggest|recommend|list|options?|find|best|top)\b", low)),
        group_context=group_ctx,
    )
