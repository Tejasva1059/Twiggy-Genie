"""Deterministic rule-based conversational ordering engine backed by shared intent extraction."""
import re

from app.ai.intent import dish_matches_request, extract_intent, normalize_text

vocabulary = set()


def summary(c):
    return (
        ", ".join(f"{c['quantities'][d['dish_id']]} × {d['name']}" for d in c["items"])
        + f" · ₹{c['total']}"
    )


async def respond(t, state, call):
    norm_t = normalize_text(t).lower().strip()
    ticket = state.pop("ticket", None)
    if norm_t in ("something nice", "something good", "food", "order food"):
        return "What cuisine or dish would you like?"

    if norm_t in ["yes", "haan", "ha", "yes please"]:
        if not ticket:
            return "Please ask for a preview first."
        x = await call("place_order", confirmation_id=ticket)
        if "order_id" in x:
            state.clear()
            state["order"] = x["order_id"]
            return "Placed · " + x["order_id"]
        state["ticket"] = x["confirmation_id"]
        return summary(x) + " exceeds ₹2,000. Confirm again with yes?"
    if norm_t in ["no", "nahi"]:
        return "No order placed. Your cart is unchanged."

    if norm_t.startswith(("track", "cancel")):
        if not state.get("order"):
            return "Which order would you like to manage?"
        return (
            await call(
                "track_order" if norm_t.startswith("track") else "cancel_order",
                order_id=state["order"],
            )
        )["status"]

    intent = extract_intent(norm_t)
    if intent.negated:
        if intent.negation_type == "ingredient":
            return "Understood, I will exclude that. What would you like to order instead?"
        return "No action taken. Your cart is unchanged."

    cart = await call("view_cart")
    items = cart["items"]
    qty = intent.quantity

    if norm_t in ["preview", "checkout", "view cart"]:
        pass
    elif re.search(r"\b(clear cart|clear my cart|empty cart|sab hata do|sab hatao)\b", norm_t):
        if not items:
            return "Your cart is already empty."
        await call("add_to_cart", clear=True)
        return "Cart cleared."
    elif "make it" in norm_t:
        if len(items) != 1:
            return "Which dish should I change?"
        has_num = bool(
            re.search(
                r"\b(one|two|three|four|five|ek|do|teen|[1-9]\d?)\b",
                norm_t,
            )
        )
        if not has_num:
            return "How many portions?"
        if qty * items[0]["price"] > state.get("limit", 10**9):
            return "That exceeds your requested limit."
        await call("add_to_cart", dish_id=items[0]["dish_id"], mode="set", quantity=qty)
    elif re.search(r"\b(remove|reduce|kam karo|hata do|hatao)\b", norm_t):
        if not items:
            return "Your cart is empty."
        is_decrement = bool(
            re.search(
                r"\b(reduce by|kam karo|hata do)\b|^remove\s+(one|two|three|ek|do|teen|\d+)\b",
                norm_t,
            )
        )
        if is_decrement:
            if len(items) != 1:
                return "Which dish should I reduce?"
            dec = qty if re.search(r"\b(one|two|three|ek|do|teen|\d+)\b", norm_t) else 1
            cur_qty = cart["quantities"][items[0]["dish_id"]]
            new_qty = max(0, cur_qty - dec)
            await call("add_to_cart", dish_id=items[0]["dish_id"], mode="set", quantity=new_qty)
            if new_qty == 0:
                return "Cart cleared."
        else:
            target_q = re.sub(
                r"\b(remove|the|a|an|my|from|cart|please|hata|do|hatao)\b", " ", norm_t
            )
            target_q = re.sub(r"\s+", " ", target_q).strip()
            if not target_q:
                if len(items) != 1:
                    return "Which item would you like to remove?"
                await call("add_to_cart", dish_id=items[0]["dish_id"], mode="set", quantity=0)
                return "Cart cleared."
            matched = [
                it for it in items if dish_matches_request(it["name"], it.get("cuisine", ""), target_q)
            ]
            if not matched:
                return f"'{target_q}' is not in your cart. Your cart is unchanged."
            if len(matched) > 1:
                names = " or ".join(m["name"] for m in matched[:3])
                return f"Which one would you like to remove — {names}?"
            await call("add_to_cart", dish_id=matched[0]["dish_id"], mode="set", quantity=0)
            if len(items) == 1:
                return f"Removed {matched[0]['name']}. Your cart is now empty."
    else:
        swap = "swap" in norm_t or "less spicy" in norm_t
        if swap and len(items) != 1:
            return "Which single dish should I replace?"
        if swap:
            qty = cart["quantities"][items[0]["dish_id"]]

        limit = min(
            state.get("limit", 10**9) if items else 10**9,
            intent.max_total_budget if intent.max_total_budget is not None else 10**9,
        )
        filters = state.get("filters", {}).copy() if items else {}
        if intent.max_eta is not None:
            filters["max_eta"] = intent.max_eta
        if "veg" in intent.dietary_restrictions:
            filters["veg"] = True
        if "jain" in intent.dietary_restrictions:
            filters["jain"] = True
        if intent.allergen_exclusions:
            existing_avoid = filters.get("avoid", "")
            filters["avoid"] = (existing_avoid + " " + " ".join(intent.allergen_exclusions)).strip()
        elif re.search(r"\b(without|allerg\w*|no|avoid|free|bina)\b", norm_t):
            return "Which ingredient should I exclude?"

        # Preserve vocabulary matching for any caller-populated terms
        vocab_match = next(
            (
                s
                for s in sorted(vocabulary, key=lambda x: (-len(x), x))
                if re.search(r"\b" + re.escape(s) + r"\b", norm_t)
            ),
            None,
        )
        query = vocab_match or intent.dish_name or ""
        cuisine = intent.cuisine

        if (
            not query
            and not cuisine
            and not swap
            and not re.search(r"\b(something|kuch|spicy|teekha|suggest|vegetarian|jain)\b", norm_t)
        ):
            return "What dish or flavour would you like?"

        # If dish_name is just the cuisine keyword (e.g. "chinese"), search by cuisine cleanly
        search_query = query
        if cuisine and query and query.lower() == cuisine.lower().rstrip("s"):
            search_query = ""

        # Compute max_price safely
        effective_budget = limit if limit < 10**9 else None
        per_item_max = (
            (limit - (0 if swap else cart["total"])) // max(1, qty)
            if limit < 10**9
            else None
        )
        if intent.max_item_price is not None and per_item_max is not None:
            per_item_max = min(per_item_max, intent.max_item_price)
        elif intent.max_item_price is not None:
            per_item_max = intent.max_item_price

        args = dict(
            filters,
            query=search_query,
            min_spice=3 if not swap and re.search(r"\b(spicy|teekha)\b", norm_t) else 0,
            max_spice=items[0]["spice"] - 1 if swap else 1 if "mild" in norm_t else 5,
            persist_order_constraints=bool(
                filters.get("avoid") or filters.get("veg") or filters.get("jain") or limit < 10**9
            ),
            max_order_total=effective_budget,
        )
        if cuisine:
            args["cuisine"] = cuisine
        if per_item_max is not None:
            args["max_price"] = max(0, per_item_max)

        results = await call("search_restaurants", **args)
        options = [
            d
            for r in results["restaurants"]
            for d in r["matches"]
            if (not items or d["restaurant_id"] == items[0]["restaurant_id"])
            and (not search_query or dish_matches_request(d["name"], d.get("cuisine", ""), search_query))
            and (per_item_max is None or d["price"] <= per_item_max)
        ]
        if not options:
            if filters.get("avoid"):
                return (
                    f"I could not find any matching dishes without {filters['avoid']} within your constraints. "
                    "Would you like a safe alternative?"
                )
            return "No match within your constraints. What else would you like?"

        rem_budget = cart.get("remaining_budget")
        if rem_budget is not None and qty > 1:
            affordable = [o for o in options if o["price"] * qty <= rem_budget]
            d = affordable[0] if affordable else options[0]
        else:
            d = options[0]
        if re.search(r"\b(show|suggest|find)\b", norm_t):
            return f"{d['name']} · ₹{d['price']} · {d['eta']} min. Say add {d['name']} to choose it."
        try:
            await call(
                "add_to_cart",
                dish_id=d["dish_id"],
                quantity=qty,
                replace_id=items[0]["dish_id"] if swap else None,
            )
        except ValueError as exc:
            return str(exc)
        state.update(limit=limit, filters=filters)

    c = await call("preview_order")
    state["ticket"] = c["confirmation_id"]
    return (
        summary(c)
        + f" from {c['items'][0]['restaurant']} · {max(i['eta'] for i in c['items'])} min. Place order? Reply yes or no."
    )
