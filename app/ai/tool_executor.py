"""Authenticated MCP tool executor with loop prevention, token compaction, and result sanitization."""
import json
from app.ai.intent import ExtractedIntent, dish_matches_request
from app.ai.safety import AgentState, sanitize_for_model
from app.ai.tool_registry import MODEL_CALLABLE_TOOLS
from app.ai.usage_tracker import UsageRecord
from app.models.domain import Dish, Profile
from app.services.catalog import catalog
from app.services.commerce import with_eta

_COMPACT_DISH_KEYS = frozenset(
    {
        "dish_id",
        "restaurant_id",
        "restaurant",
        "cuisine",
        "name",
        "price",
        "diet",
        "jain_friendly",
        "spice",
        "allergens",
        "rating",
        "restaurant_rating",
        "delivery_eta_minutes",
        "opened",
        "recommendation_reason",
    }
)


def _compact_search_for_model(data: dict) -> dict:
    """Keep search results concise for free-tier token efficiency without dropping safety fields."""
    rests = data.get("restaurants")
    if not isinstance(rests, list):
        return data
    trimmed = []
    for r in rests[:4]:
        matches = r.get("matches") or []
        compact_matches = [
            {k: v for k, v in d.items() if k in _COMPACT_DISH_KEYS}
            for d in matches[:3]
        ]
        trimmed.append(
            {
                "restaurant_id": r.get("restaurant_id"),
                "name": r.get("name"),
                "cuisine": r.get("cuisine"),
                "rating": r.get("rating"),
                "distance_km": r.get("distance_km"),
                "matches": compact_matches,
            }
        )
    return {
        "restaurants": trimmed,
        "total_restaurants": data.get("total_restaurants", len(trimmed)),
        "warnings": data.get("warnings", []),
        "message": data.get("message"),
    }


def validate_dish_for_intent(
    d: Dish,
    qty: int,
    ti: ExtractedIntent,
    *,
    profile: Profile | None = None,
    rec_eta: int | None = None,
    check_dish_match: bool = True,
) -> str | None:
    """Centralized validation of a single dish + quantity against ExtractedIntent and authoritative ETA."""
    if not d.opened:
        return f"Restaurant '{d.restaurant}' is closed."
    if check_dish_match:
        if ti.dish_name and not dish_matches_request(d.name, d.cuisine, ti.dish_name):
            return f"Dish '{d.name}' does not match requested '{ti.dish_name}'."
        if ti.cuisine and not ti.dish_name and ti.cuisine.lower() not in d.cuisine.lower():
            return f"Dish '{d.name}' does not match requested cuisine '{ti.cuisine}'."
    if ti.restaurant_name and ti.restaurant_name.lower() not in d.restaurant.lower():
        return f"Restaurant '{d.restaurant}' does not match requested '{ti.restaurant_name}'."
    if ti.max_item_price is not None and d.price > ti.max_item_price:
        return f"Dish '{d.name}' (₹{d.price}) exceeds requested item price ₹{ti.max_item_price}."
    if ti.max_total_budget is not None and d.price * max(1, qty) > ti.max_total_budget:
        return f"Total ₹{d.price * qty} exceeds requested budget ₹{ti.max_total_budget}."
    if ti.min_spice is not None and d.spice < ti.min_spice:
        return f"Dish '{d.name}' spice {d.spice} is below requested minimum {ti.min_spice}."
    if ti.max_spice is not None and d.spice > ti.max_spice:
        return f"Dish '{d.name}' spice {d.spice} exceeds requested maximum {ti.max_spice}."
    if "jain" in ti.dietary_restrictions and not d.jain_friendly:
        return f"Dish '{d.name}' is not Jain-friendly."
    if "veg" in ti.dietary_restrictions and d.diet not in ("veg", "jain"):
        return f"Dish '{d.name}' is not vegetarian."
    if "eggetarian" in ti.dietary_restrictions and d.diet == "nonveg":
        return f"Dish '{d.name}' is non-vegetarian."
    if ti.allergen_exclusions:
        dish_allergens = {a.lower() for a in (d.allergens or [])}
        if any(a.lower() in dish_allergens for a in ti.allergen_exclusions):
            return f"Dish '{d.name}' contains an excluded allergen."
    if ti.max_eta is not None:
        if profile is not None:
            eta_val = with_eta(d, profile).delivery_eta_minutes
        else:
            eta_val = rec_eta
        if eta_val is not None and eta_val > ti.max_eta:
            return f"Dish '{d.name}' delivery ETA ({eta_val} min) exceeds requested {ti.max_eta} min."
    return None


class MCPToolExecutor:
    """Executes allowlisted MCP tools via ClientSession and tracks pending preview/budget state."""

    def __init__(
        self,
        mcp_session,
        state: dict,
        usage: UsageRecord,
        emit,
        turn_intent: ExtractedIntent | None = None,
        explicit_reference: bool = False,
        profile: Profile | None = None,
    ):
        self._mcp = mcp_session
        self._state = state
        self._usage = usage
        self._emit = emit
        self._turn_intent = turn_intent
        self._explicit_ref = explicit_reference
        self._profile = profile
        self._initial_recommendations: list[dict] = list(state.get("last_recommended_dishes") or [])
        self._last_cart_quantities: dict[str, int] = dict(state.get("last_cart_quantities") or {})
        self._seen_calls: dict[tuple[str, str], dict] = {}
        self._seen_search_sigs: set[tuple] = set()
        self.current_turn_recommendations: list[dict] = []
        self.mutated_cart: bool = False
        self.pending_preview: dict | None = None
        self.pending_budget_proposal: dict | None = None
        self.should_terminate_loop: bool = False

    def _validate_model_add(self, args: dict) -> str | None:
        """Centralized validation for all model-requested cart mutations (add, set, batch, replace, ordinal)."""
        ti = self._turn_intent
        if ti is None:
            return None

        if ti.negated:
            return "Cart mutation blocked because the user negated ordering."

        if args.get("budget_approval_id"):
            return None

        if args.get("clear"):
            if ti.is_clear or ti.is_removal or ti.is_replacement:
                return None
            return "Cart clear blocked because the user did not request clearing the cart."

        raw_items = args.get("items")
        if not raw_items and args.get("quantity", 1) == 0:
            if ti.is_removal or ti.is_clear or ti.is_replacement or ti.action == "remove":
                return None
            return "Cart item removal blocked because the user did not request removal."

        if ti.is_recommendation and ti.ordinal_index is None and not self._explicit_ref:
            return "Cart addition blocked because the user requested recommendations only."

        # Normalize single or batch items into a unified list
        target_items: list[tuple[str, int]] = []
        if isinstance(raw_items, list) and raw_items:
            for entry in raw_items:
                if not isinstance(entry, dict):
                    return "Invalid batch item format."
                target_items.append((str(entry.get("dish_id") or ""), int(entry.get("quantity", 1))))
        elif args.get("dish_id"):
            target_items.append((str(args["dish_id"]), int(args.get("quantity", 1))))
        else:
            return "No dish specified for cart mutation."

        # Ordinal reference check against original displayed recommendation list
        if ti.ordinal_index is not None:
            recs = self._initial_recommendations or self._state.get("last_recommended_dishes") or []
            idx = ti.ordinal_index
            if not recs or (idx >= 0 and idx >= len(recs)) or (idx < 0 and abs(idx) > len(recs)):
                return "Cannot resolve the requested option from the displayed recommendations."
            expected_did = recs[idx]["dish_id"]
            for did, _ in target_items:
                if did != expected_did:
                    return f"Selected dish '{did}' does not match requested option '{expected_did}'."

        replace_id = args.get("replace_id")
        max_allowed_qty = ti.quantity
        if replace_id and not ti.quantity_explicit:
            max_allowed_qty = max(ti.quantity, self._last_cart_quantities.get(replace_id, 1))

        check_match = not ti.is_replacement and ti.ordinal_index is None
        batch_total = 0
        for did, item_qty in target_items:
            if item_qty < 1:
                return "Batch item quantity must be at least 1."
            if ti.is_removal and args.get("mode") == "set":
                prev_qty = self._last_cart_quantities.get(did)
                if prev_qty is not None and item_qty >= prev_qty:
                    return f"Removal cannot increase or keep quantity {item_qty} (was {prev_qty})."
            elif item_qty > max_allowed_qty:
                return f"Proposed quantity {item_qty} exceeds requested quantity {max_allowed_qty}."
            d = catalog.get(did)
            if not d:
                return f"Unknown dish '{did}'."
            rec_match = next(
                (r for r in self.current_turn_recommendations if r.get("dish_id") == did),
                None,
            )
            err = validate_dish_for_intent(
                d,
                item_qty,
                ti,
                profile=self._profile,
                rec_eta=rec_match.get("delivery_eta_minutes") if rec_match else None,
                check_dish_match=check_match,
            )
            if err:
                return err
            batch_total += d.price * item_qty

        if ti.max_total_budget is not None and batch_total > ti.max_total_budget:
            return f"Total ₹{batch_total} exceeds requested budget ₹{ti.max_total_budget}."
        return None

    def _search_equivalence_sig(self, args: dict) -> tuple:
        return (
            str(args.get("query", "")).strip().lower(),
            str(args.get("cuisine", "")).strip().lower(),
            bool(args.get("veg", False)),
            bool(args.get("jain", False)),
            str(args.get("avoid", "")).strip().lower(),
            args.get("max_price"),
            args.get("strict_max_price"),
            args.get("min_spice", 0),
            args.get("max_spice", 5),
            args.get("max_eta"),
        )

    async def execute(self, name: str, args: dict) -> dict:
        if name not in MODEL_CALLABLE_TOOLS:
            return {
                "error": f"Tool '{name}' requires explicit user confirmation via the backend state machine.",
                "code": "TOOL_NOT_PERMITTED",
            }

        if name == "add_to_cart":
            err_msg = self._validate_model_add(args)
            if err_msg:
                return {"error": err_msg, "code": "DISH_CONSTRAINT_MISMATCH"}

        canonical_args = json.dumps(args, sort_keys=True, default=str)
        sig = (name, canonical_args)
        if sig in self._seen_calls:
            self._usage.duplicate_call_count += 1
            if self._usage.duplicate_call_count >= 2:
                self.should_terminate_loop = True
                self._usage.loop_termination_reason = "duplicate_tool_calls"
            return {
                "warning": "Duplicate identical tool call skipped; stop repeating this call.",
                "cached": True,
            }

        if name == "search_restaurants":
            eq_sig = self._search_equivalence_sig(args)
            if eq_sig in self._seen_search_sigs:
                self._usage.duplicate_call_count += 1
                if self._usage.duplicate_call_count >= 2:
                    self.should_terminate_loop = True
                    self._usage.loop_termination_reason = "duplicate_search_queries"
                return {
                    "warning": "Equivalent search already performed; use previous search results.",
                    "cached": True,
                }
            self._seen_search_sigs.add(eq_sig)

        self._emit("tool", name)
        self._usage.tool_calls += 1
        self._usage.tool_names.append(name)
        result = await self._mcp.call_tool(name, args)

        if result.isError:
            raw_err = result.content[0].text if result.content else "Tool error"
            err_obj: dict = {"error": raw_err}
            if "{" in raw_err:
                try:
                    err_obj = json.loads(raw_err[raw_err.index("{") :])
                except json.JSONDecodeError:
                    pass
            if err_obj.get("code") == "BUDGET_APPROVAL_REQUIRED" and err_obj.get("budget_approval_id"):
                self.pending_budget_proposal = err_obj
            self._emit("tool_done", name)
            return sanitize_for_model(err_obj)

        raw = result.structuredContent
        if raw is None and result.content:
            raw = json.loads(result.content[0].text)
        data = raw.get("result", raw) if isinstance(raw, dict) else {"result": raw}

        if name in ("add_to_cart", "view_cart"):
            qty_map = dict(data.get("quantities") or {})
            self._last_cart_quantities = qty_map
            self._state["last_cart_quantities"] = qty_map

        if name == "add_to_cart":
            self.mutated_cart = True
            self._usage.cart_mutated = True
            self.pending_preview = None
            self.pending_budget_proposal = None
            self._state.pop("pending_consent", None)
            self._state["agent_state"] = (
                AgentState.CART_ACTIVE.value if data.get("items") else AgentState.IDLE.value
            )
            self._emit("cart_updated", {"total": data.get("total", 0)})

        elif name == "preview_order":
            if data.get("confirmation_id"):
                # Store preview data, but do NOT arm AWAITING_ORDER_CONFIRMATION until prompt is delivered!
                self.pending_preview = data
                self._usage.preview_generated = True

        sanitized = sanitize_for_model(data)
        if name == "search_restaurants":
            sanitized = _compact_search_for_model(sanitized)
            if not sanitized.get("restaurants"):
                self._usage.empty_result_count += 1
                if self._usage.empty_result_count >= 2:
                    self.should_terminate_loop = True
                    self._usage.loop_termination_reason = "repeated_empty_results"
            recs = []
            idx = 1
            for r in sanitized.get("restaurants", []):
                for d in r.get("matches", []):
                    recs.append(
                        {
                            "index": idx,
                            "dish_id": d["dish_id"],
                            "name": d["name"],
                            "price": d["price"],
                            "restaurant_id": d["restaurant_id"],
                            "restaurant": d["restaurant"],
                            "diet": d.get("diet"),
                            "jain_friendly": d.get("jain_friendly", False),
                            "spice": d.get("spice", 0),
                            "allergens": d.get("allergens", []),
                            "rating": d.get("rating"),
                            "restaurant_rating": r.get("rating"),
                            "delivery_eta_minutes": d.get("delivery_eta_minutes"),
                            "recommendation_reason": d.get("recommendation_reason"),
                        }
                    )
                    idx += 1
            self.current_turn_recommendations = recs[:10]
            self._state["last_recommended_dishes"] = recs[:10]
            self._emit("recommendation_results", {"count": len(recs), "items": recs[:10]})
        elif name == "get_menu":
            recs = [
                {
                    "index": i + 1,
                    "dish_id": d["dish_id"],
                    "name": d["name"],
                    "price": d["price"],
                    "restaurant_id": d["restaurant_id"],
                    "restaurant": d["restaurant"],
                    "diet": d.get("diet"),
                    "jain_friendly": d.get("jain_friendly", False),
                    "spice": d.get("spice", 0),
                    "allergens": d.get("allergens", []),
                    "rating": d.get("rating"),
                    "delivery_eta_minutes": d.get("delivery_eta_minutes"),
                }
                for i, d in enumerate(sanitized.get("dishes", [])[:10])
            ]
            self._state["last_recommended_dishes"] = recs
            self._emit("recommendation_results", {"count": len(recs), "items": recs})

        self._seen_calls[sig] = sanitized
        self._emit("tool_done", name)
        return sanitized
