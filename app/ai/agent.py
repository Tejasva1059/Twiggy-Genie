"""Genie AI Agent orchestrating MCP tools, genuine Gemini streaming, strict confirmation state machine, and safe fallback."""
import asyncio
import json
import re
import time
from google.genai import types
from genie import respond as rule_based_respond
from app.ai.conversation import append_turn, build_gemini_contents
from app.ai.exceptions import AIProviderError, AIQuotaError, AITimeoutError
from app.ai.gemini_client import GeminiClient
from app.ai.prompts import GENIE_SYSTEM_INSTRUCTION
from app.ai.safety import (
    AgentState,
    build_pending_consent,
    classify_confirmation_turn,
    detect_language,
    render_budget_approval_prompt,
    render_cancellation_prompt,
    render_order_confirmation,
)
from app.ai.tool_executor import MCPToolExecutor, validate_dish_for_intent
from app.services.catalog import catalog
from app.ai.tool_registry import mcp_tools_to_gemini_declarations
from app.ai.usage_tracker import UsageRecord
from app.core.config import settings
from app.core.logging import logger
from app.models.domain import Profile
from app.services.preferences import get_preferences


def _cart_summary_payload(c: dict) -> dict:
    items = c.get("items") or []
    qty = c.get("quantities") or {}
    return {
        "restaurant": c.get("restaurant_name") or (items[0].get("restaurant") if items else None),
        "items": [
            {"dish_id": d["dish_id"], "name": d["name"], "quantity": qty.get(d["dish_id"], 1), "price": d["price"]}
            for d in items
        ],
        "total": c.get("total", 0),
        "eta": c.get("estimated_delivery_time", 0),
    }


class GenieAgent:
    """Conversational agent combining deterministic backend confirmation with Gemini + MCP."""

    def __init__(self, provider=None):
        self._provider = provider

    def _get_provider(self):
        if self._provider is not None:
            return self._provider
        return GeminiClient()

    async def _call_mcp_direct(
        self,
        mcp_session,
        name: str,
        args: dict,
        usage: UsageRecord,
        emit,
        deadline: float | None = None,
    ) -> dict:
        if deadline is not None:
            rem = deadline - time.monotonic()
            if rem <= 0:
                usage.timeout_stage = usage.timeout_stage or "tool_execution"
                usage.loop_termination_reason = "turn_timeout"
                usage.usage_status = "unknown"
                raise AITimeoutError("Overall per-turn time budget exceeded")
        emit("tool", name)
        usage.tool_calls += 1
        usage.tool_names.append(name)
        if deadline is not None:
            rem = max(0.01, deadline - time.monotonic())
            try:
                res = await asyncio.wait_for(mcp_session.call_tool(name, args), timeout=rem)
            except asyncio.TimeoutError as exc:
                usage.timeout_stage = usage.timeout_stage or "tool_execution"
                usage.loop_termination_reason = "turn_timeout"
                usage.usage_status = "unknown"
                raise AITimeoutError("Overall per-turn time budget exceeded") from exc
        else:
            res = await mcp_session.call_tool(name, args)
        if res.isError:
            raw = res.content[0].text if res.content else "Tool error"
            if "{" in raw:
                try:
                    err_obj = json.loads(raw[raw.index("{") :])
                    raise ValueError(err_obj.get("error", raw))
                except json.JSONDecodeError:
                    pass
            raise ValueError(raw)
        raw = res.structuredContent or json.loads(res.content[0].text)
        data = raw.get("result", raw) if isinstance(raw, dict) else {"result": raw}
        emit("tool_done", name)
        return data

    def _is_consent_valid(
        self,
        consent: dict | None,
        user_id: int,
        prompt_id: str | None = None,
        conversation_id: str | None = None,
    ) -> bool:
        if not consent or consent.get("consumed"):
            return False
        if not consent.get("prompt_delivered") or not consent.get("acknowledged"):
            return False
        if not prompt_id or not conversation_id:
            return False
        if consent.get("uid") != user_id:
            return False
        if consent.get("conversation_id") != conversation_id:
            return False
        if consent.get("prompt_id") != prompt_id:
            return False
        if consent.get("expires_at", 0) <= time.time():
            return False
        return True

    async def _handle_pending_state(
        self,
        text: str,
        state: dict,
        mcp_session,
        user_id: int,
        usage: UsageRecord,
        emit,
        prompt_id: str | None = None,
        conversation_id: str | None = None,
    ) -> str | None:
        """Deterministically handle pending consent states ONLY when delivered AND acknowledged."""
        consent = state.get("pending_consent")
        if not consent:
            return None

        action = consent.get("action_type")
        intent = classify_confirmation_turn(text)

        if intent == "NO":
            state.pop("pending_consent", None)
            state["agent_state"] = AgentState.CART_ACTIVE.value
            if action == "BUDGET_APPROVAL":
                return "No budget change made. Your cart is unchanged."
            if action == "ORDER_CANCELLATION":
                return "Order was not cancelled."
            return "No order placed. Your cart is unchanged."

        if intent != "YES" or not self._is_consent_valid(
            consent, user_id, prompt_id=prompt_id, conversation_id=conversation_id
        ):
            if intent == "YES" and (not prompt_id or not conversation_id):
                # Missing identifiers must never authorize sensitive action
                return "Please use the active confirmation prompt in your conversation to confirm."
            state.pop("pending_consent", None)
            state["agent_state"] = AgentState.CART_ACTIVE.value
            return None

        # Verify live cart still matches consent cart_snapshot (catches out-of-band REST/MCP cart edits)
        if action in ("ORDER_CONFIRMATION", "HIGH_VALUE_CONFIRMATION"):
            vc = await self._call_mcp_direct(mcp_session, "view_cart", {}, usage, emit)
            if vc.get("quantities", {}) != consent.get("cart_snapshot", {}):
                state.pop("pending_consent", None)
                state["agent_state"] = AgentState.CART_ACTIVE.value
                return "Your cart changed since the preview. Please ask for a fresh preview before confirming."

            consent["consumed"] = True
            res = await self._call_mcp_direct(
                mcp_session, "place_order", {"confirmation_id": consent["ticket_ref"]}, usage, emit
            )
            if "order_id" in res:
                state.pop("pending_consent", None)
                state["order"] = res["order_id"]
                state["agent_state"] = AgentState.ORDER_PLACED.value
                emit("order_placed", {"order_id": res["order_id"]})
                return f"Placed · {res['order_id']} ({res.get('status', 'PLACED')})."

            # High-value Stage 1 returned Stage 2 challenge (prompt_delivered & acknowledged start False)
            msg = render_order_confirmation(res, is_high_value_stage2=True)
            new_consent = build_pending_consent(
                user_id=user_id,
                conversation_id=conversation_id or str(user_id),
                action_type="HIGH_VALUE_CONFIRMATION",
                cart_snapshot=res.get("quantities", {}),
                ticket_ref=res["confirmation_id"],
                stage=2,
                authoritative_total=res.get("total", 0),
                expires_at=res.get("expires_at") or (time.time() + 300),
            )
            emit(
                "high_value_confirmation_required",
                {
                    "prompt_id": new_consent["prompt_id"],
                    "action_type": new_consent["action_type"],
                    "summary": msg,
                    "cart_summary": _cart_summary_payload(res),
                    "total": res.get("total", 0),
                    "expires_at": new_consent["expires_at"],
                },
            )
            state["pending_consent"] = new_consent
            state["agent_state"] = AgentState.AWAITING_HIGH_VALUE_CONFIRMATION.value
            return msg

        if action == "BUDGET_APPROVAL":
            consent["consumed"] = True
            await self._call_mcp_direct(
                mcp_session, "add_to_cart", {"budget_approval_id": consent["ticket_ref"]}, usage, emit
            )
            prev = await self._call_mcp_direct(mcp_session, "preview_order", {}, usage, emit)
            return self._prepare_preview_consent(state, user_id, conversation_id or str(user_id), prev, emit)

        if action == "ORDER_CANCELLATION":
            consent["consumed"] = True
            res = await self._call_mcp_direct(
                mcp_session, "cancel_order", {"order_id": consent["ticket_ref"]}, usage, emit
            )
            state.pop("pending_consent", None)
            state["agent_state"] = AgentState.IDLE.value
            return f"Order {res.get('order_id', '')} has been cancelled ({res.get('status', 'CANCELLED')})."

        state.pop("pending_consent", None)
        return None

    def _prepare_preview_consent(
        self, state: dict, user_id: int, conversation_id: str, prev: dict, emit
    ) -> str:
        """Create un-delivered, un-acknowledged pending_consent and emit structured event."""
        msg = render_order_confirmation(prev, is_high_value_stage2=False)
        consent = build_pending_consent(
            user_id=user_id,
            conversation_id=conversation_id,
            action_type="ORDER_CONFIRMATION",
            cart_snapshot=prev.get("quantities", {}),
            ticket_ref=prev["confirmation_id"],
            stage=1,
            authoritative_total=prev.get("total", 0),
            expires_at=prev.get("expires_at") or (time.time() + 300),
        )
        emit(
            "order_confirmation_required",
            {
                "prompt_id": consent["prompt_id"],
                "action_type": consent["action_type"],
                "summary": msg,
                "cart_summary": _cart_summary_payload(prev),
                "total": prev.get("total", 0),
                "expires_at": consent["expires_at"],
            },
        )
        state["pending_consent"] = consent
        state["agent_state"] = AgentState.AWAITING_ORDER_CONFIRMATION.value
        return msg

    async def handle_message(
        self,
        text: str,
        state: dict,
        mcp_session,
        profile: Profile,
        emit,
        user_id: int = 0,
        prompt_id: str | None = None,
        conversation_id: str | None = None,
        group_mcp_session=None,
    ) -> tuple[str, UsageRecord]:
        conv_id = conversation_id or str(user_id)
        usage = UsageRecord(
            model=settings.gemini_model if settings.llm_enabled else "",
            execution_mode="gemini_live" if settings.llm_enabled else "rule_based",
            usage_status="free_tier" if settings.llm_enabled else "rule_based",
        )
        emit("status", "Processing...")

        # 1. Deterministic confirmation / budget / cancellation state machine
        try:
            direct_reply = await self._handle_pending_state(
                text,
                state,
                mcp_session,
                user_id,
                usage,
                emit,
                prompt_id=prompt_id,
                conversation_id=conv_id,
            )
        except ValueError as exc:
            state.pop("pending_consent", None)
            direct_reply = str(exc)
        if direct_reply is not None:
            append_turn(state, "user", text)
            append_turn(state, "model", direct_reply)
            return direct_reply, usage

        # 2. Deterministic cancellation request guard
        if re.search(r"\bcancel\b.*\border\b|\bcancel my order\b", text, re.I) and not re.search(
            r"\b(don'?t|do not|never|mat|nahi)\b", text, re.I
        ):
            oid = state.get("order")
            if not oid:
                reply = "Which order ID would you like to cancel?"
                append_turn(state, "user", text)
                append_turn(state, "model", reply)
                return reply, usage
            try:
                trk = await self._call_mcp_direct(mcp_session, "track_order", {"order_id": oid}, usage, emit)
                msg = render_cancellation_prompt(trk)
                consent = build_pending_consent(
                    user_id=user_id,
                    conversation_id=conv_id,
                    action_type="ORDER_CANCELLATION",
                    cart_snapshot={},
                    ticket_ref=oid,
                    stage=1,
                    authoritative_total=(trk.get("cart") or {}).get("total", 0),
                    expires_at=time.time() + 300,
                )
                emit(
                    "cancellation_confirmation_required",
                    {
                        "prompt_id": consent["prompt_id"],
                        "action_type": consent["action_type"],
                        "summary": msg,
                        "order_id": oid,
                        "expires_at": consent["expires_at"],
                    },
                )
                state["pending_consent"] = consent
                state["agent_state"] = AgentState.AWAITING_CANCELLATION_CONFIRMATION.value
                append_turn(state, "user", text)
                append_turn(state, "model", msg)
                return msg, usage
            except ValueError as exc:
                return str(exc), usage

        # 2a. Standalone dietary / allergen declarations (must run before Gemini or rule-based ordering)
        from app.ai.intent import extract_intent, normalize_text
        from app.services.commerce import set_order_constraints
        from app.services.group_orders import list_user_groups, set_group_member_constraints

        norm_text = normalize_text(text)
        norm_low = norm_text.lower()
        active_groups = [
            g for g in list_user_groups(user_id) if g.status in ("OPEN", "LOCKED")
        ]

        # Resolve only authenticated active groups. Parse group references separately
        # so a word in a name cannot erase the same word in a food restriction.
        def id_pattern(g):
            return r"(?<![\w-])" + re.escape(g.group_id) + r"(?![\w-])"

        id_matched = [g for g in active_groups if re.search(id_pattern(g), norm_text)]
        masked_for_intent = norm_text
        for g in id_matched:
            masked_for_intent = re.sub(id_pattern(g), "group", masked_for_intent)

        name_matched = []
        pending_clar = state.get("pending_constraint_clarification")
        if not id_matched:
            # Match the entire label in an explicit group reference, longest first.
            by_name = {}
            for g in active_groups:
                label = normalize_text(g.name).casefold()
                if label:
                    by_name.setdefault(label, []).append(g)
            spans = []
            for label in sorted(by_name, key=len, reverse=True):
                pattern = r"(?<!\w)" + re.escape(label) + r"(?!\w)"
                for match in re.finditer(pattern, norm_text, re.IGNORECASE):
                    start, end = match.span()
                    if any(start < right and end > left for left, right in spans):
                        continue
                    before, after = norm_low[:start], norm_low[end:]
                    scoped = (
                        re.match(r"\s+groups?\b", after)
                        or re.search(r"\bgroup\s+(?:named\s+)?$", before)
                        or re.search(r"\b(?:in|for|to|on)\s+(?:my|the)\s+$", before)
                        or (pending_clar and re.search(r"\bapply\b.*\bto\s+$", before))
                        or (pending_clar and norm_low.rstrip(".!?") == label)
                    )
                    if scoped:
                        spans.append((start, end))
                        for g in by_name[label]:
                            if g not in name_matched:
                                name_matched.append(g)
            for left, right in sorted(spans, reverse=True):
                masked_for_intent = masked_for_intent[:left] + "group" + masked_for_intent[right:]

        if id_matched or name_matched:
            masked_for_intent = re.sub(
                r"\bgroups?(?:\s*(?:and|&|,)\s*groups?|\s+groups?)*\b", "group",
                masked_for_intent, flags=re.IGNORECASE,
            )
            masked_for_intent = re.sub(
                r"\b(?:both|all|either)\s+group\b", "group", masked_for_intent, flags=re.IGNORECASE
            )

        if not id_matched and not name_matched and re.search(r"\bgroup\b", norm_low) and not re.search(
            r"\b(add|daalo|mangao|order|get|give|show|find|suggest|search|create|start|lock|unlock|preview|remove|replace|swap|make)\b",
            norm_low,
        ):
            masked_for_intent = re.sub(
                r"\b(?:in|to|for)\s+(?:my|the)\s+[a-z0-9_]+(?:\s+[a-z0-9_]+){0,2}\s+group\b",
                "in group",
                masked_for_intent,
                flags=re.IGNORECASE,
            )

        decl_intent = extract_intent(masked_for_intent)
        is_clar_reply = bool(
            pending_clar
            and (id_matched or name_matched or re.search(
                r"\b(apply|restriction|both|all|either|personal|group|grp_|keep)\b",
                norm_low,
            ))
        )

        if decl_intent.action == "declare_constraints" or is_clar_reply:
            state.pop("pending_consent", None)
            state.pop("ticket", None)
            state["agent_state"] = AgentState.CART_ACTIVE.value
            allergens = decl_intent.allergen_exclusions or (
                pending_clar.get("allergens", []) if pending_clar else []
            )
            diets = decl_intent.dietary_restrictions or (
                pending_clar.get("diets", []) if pending_clar else []
            )
            diet_str = diets[0] if diets else None

            vc = await self._call_mcp_direct(mcp_session, "view_cart", {}, usage, emit)
            personal_items = vc.get("items") or []
            populated_groups = [g for g in active_groups if g.items]

            desc_parts = []
            if allergens:
                desc_parts.append("allergen(s): " + ", ".join(allergens))
            if diets:
                desc_parts.append("diet: " + ", ".join(diets))
            summary_label = "; ".join(desc_parts) or "active safety restrictions"

            all_scope = bool(
                re.search(
                    r"\b(all my orders|all orders|both|either group|all groups|every group|everywhere)\b",
                    norm_low,
                )
            )
            named_groups = id_matched or name_matched

            if named_groups:
                # Duplicate group names (e.g. two groups named "Lunch"): protect all matching & ask clarification
                if len(named_groups) > 1 and id_matched:
                    state.pop("pending_constraint_clarification", None)
                    conflicts = []
                    for mg in named_groups:
                        conflicts.extend(set_group_member_constraints(
                            user_id, mg.group_id, allergens=allergens, diets=diets
                        ))
                    msg = f"Applied {summary_label} to {len(named_groups)} selected groups."
                    if conflicts:
                        msg += " Checkout is blocked for conflicting items. Please remove or replace them."
                elif len(named_groups) > 1:
                    g_conflicts: list[str] = []
                    for mg in named_groups:
                        g_conflicts.extend(
                            set_group_member_constraints(user_id, mg.group_id, allergens=allergens, diets=diets)
                        )
                    state["pending_constraint_clarification"] = {"allergens": allergens, "diets": diets}
                    ids_str = ", ".join(f"{mg.name} ({mg.group_id})" for mg in named_groups)
                    c_note = (
                        f" Conflicting item(s) found ({', '.join(dict.fromkeys(g_conflicts))}); checkout is blocked."
                        if g_conflicts
                        else ""
                    )
                    msg = (
                        f"You have multiple active groups with that name ({ids_str}). "
                        f"I have applied your restriction ({summary_label}) to all of them to prevent unsafe checkout.{c_note} "
                        "Which group ID did you intend?"
                    )
                else:
                    target_g = named_groups[0]
                    state.pop("pending_constraint_clarification", None)
                    conflicts = set_group_member_constraints(
                        user_id, target_g.group_id, allergens=allergens, diets=diets
                    )
                    if conflicts:
                        msg = (
                            f"⚠️ Restriction applied ({summary_label}) to **{target_g.name}**, "
                            f"but it contains conflicting item(s): {', '.join(conflicts)}. "
                            "Your cart is preserved, and checkout is blocked until the conflicting item(s) are removed or replaced."
                        )
                    else:
                        msg = (
                            f"Updated your group order **{target_g.name}** restrictions ({summary_label}). "
                            "Your saved profile was not modified."
                        )
            elif all_scope and active_groups:
                state.pop("pending_constraint_clarification", None)
                p_res = await set_order_constraints(avoid=allergens or None, diet=diet_str)
                g_conflicts = []
                for ag in active_groups:
                    g_conflicts.extend(
                        set_group_member_constraints(user_id, ag.group_id, allergens=allergens, diets=diets)
                    )
                all_conflicts = list(dict.fromkeys([*p_res.conflicting_dishes, *g_conflicts]))
                g_names = ", ".join(ag.name for ag in active_groups)
                if all_conflicts:
                    msg = (
                        f"⚠️ Applied restriction ({summary_label}) across your personal cart and group orders ({g_names}). "
                        f"Conflicting item(s): {', '.join(all_conflicts)}. Checkout is blocked until removed or replaced."
                    )
                else:
                    msg = (
                        f"Applied restriction ({summary_label}) across all your active orders ({g_names}). "
                        "Your saved profile was not modified."
                    )
            elif len(populated_groups) >= 2 or (personal_items and len(populated_groups) >= 1):
                # Multiple populated active contexts: protect ALL of them immediately and ask one clarification
                p_res = await set_order_constraints(avoid=allergens or None, diet=diet_str)
                g_conflicts = []
                for pg in populated_groups:
                    g_conflicts.extend(
                        set_group_member_constraints(user_id, pg.group_id, allergens=allergens, diets=diets)
                    )
                state["pending_constraint_clarification"] = {"allergens": allergens, "diets": diets}
                all_conflicts = list(dict.fromkeys([*p_res.conflicting_dishes, *g_conflicts]))
                scope_names = ", ".join(pg.name for pg in populated_groups)
                conflict_warn = (
                    f" Conflicting item(s) found ({', '.join(all_conflicts)}); checkout is blocked until removed."
                    if all_conflicts
                    else ""
                )
                msg = (
                    f"You have multiple active carts/groups ({scope_names}). "
                    f"I have applied your safety restriction ({summary_label}) across all active carts to prevent unsafe checkout.{conflict_warn} "
                    "Which group or cart should I keep this restriction on (e.g. a specific group name, personal cart, or all)?"
                )
            elif len(populated_groups) == 1 and not personal_items:
                # Single populated group alongside empty groups -> select the populated group directly
                state.pop("pending_constraint_clarification", None)
                target_g = populated_groups[0]
                conflicts = set_group_member_constraints(
                    user_id, target_g.group_id, allergens=allergens, diets=diets
                )
                if conflicts:
                    msg = (
                        f"⚠️ Restriction applied ({summary_label}) to **{target_g.name}**, "
                        f"but it contains conflicting item(s): {', '.join(conflicts)}. "
                        "Your cart is preserved, and checkout is blocked until the conflicting item(s) are removed or replaced."
                    )
                else:
                    msg = (
                        f"Updated your group order **{target_g.name}** restrictions ({summary_label}). "
                        "Your saved profile was not modified."
                    )
            elif decl_intent.group_context and active_groups:
                state.pop("pending_constraint_clarification", None)
                target_g = active_groups[0]
                conflicts = set_group_member_constraints(
                    user_id, target_g.group_id, allergens=allergens, diets=diets
                )
                msg = (
                    f"Updated your group order **{target_g.name}** restrictions ({summary_label}). "
                    "Your saved profile was not modified."
                )
            else:
                state.pop("pending_constraint_clarification", None)
                p_res = await set_order_constraints(avoid=allergens or None, diet=diet_str)
                if p_res.conflicting_dish_ids:
                    alt_note = ""
                    try:
                        sr = await self._call_mcp_direct(
                            mcp_session,
                            "search_restaurants",
                            {"query": "", "limit": 5},
                            usage,
                            emit,
                        )
                        alts = [
                            f"{d['name']} (₹{d['price']})"
                            for r in sr.get("restaurants", [])
                            for d in r.get("matches", [])
                        ][:3]
                        if alts:
                            alt_note = " Safe alternatives: " + ", ".join(alts) + "."
                    except Exception:
                        pass
                    conflict_list = ", ".join(
                        f"{n} ({did})"
                        for n, did in zip(p_res.conflicting_dishes, p_res.conflicting_dish_ids)
                    )
                    msg = (
                        f"⚠️ Warning: Your cart contains conflicting item(s): {conflict_list} "
                        f"which violate your restriction ({summary_label}). "
                        "Your cart is preserved, and preview/checkout is blocked until you remove or replace them."
                        + alt_note
                    )
                else:
                    msg = (
                        f"Understood — I have applied your temporary restriction ({summary_label}) for this order. "
                        "Your saved profile was not modified. What would you like to order?"
                    )
            append_turn(state, "user", text)
            append_turn(state, "model", msg)
            return msg, usage

        # 2b. Group ordering natural-language integration via authenticated /mcp-group when available
        from app.services.group_orders import handle_group_chat_command, handle_group_chat_via_mcp

        grp_reply = (
            await handle_group_chat_via_mcp(user_id, text, state, group_mcp_session)
            if group_mcp_session is not None
            else handle_group_chat_command(user_id, text, state)
        )
        if grp_reply is not None:
            append_turn(state, "user", text)
            append_turn(state, "model", grp_reply)
            return grp_reply, usage

        # 3. Discover MCP tools
        mcp_tools = (await mcp_session.list_tools()).tools
        decls = mcp_tools_to_gemini_declarations(mcp_tools, has_cart_items=True)
        gemini_tools = [types.Tool(function_declarations=decls)] if decls else []

        # 4. Run Gemini streaming tool-calling loop when enabled
        turn_intent = extract_intent(norm_text)
        explicit_ref = bool(
            re.search(
                r"\b(?:the\s+)?(?:first|second|third|fourth|last)\s+one\b|\b(?:add|order)\s+(?:that|it)\b|\b(?:dusra|tisra|aakhri|make it|remove|replace|swap)\b",
                norm_low,
            )
        )
        executor = MCPToolExecutor(
            mcp_session,
            state,
            usage,
            emit,
            turn_intent=turn_intent,
            explicit_reference=explicit_ref,
            profile=profile,
        )
        if settings.llm_enabled and (self._provider is not None or settings.gemini_api_key):
            try:
                provider = self._get_provider()
                if self._provider is not None:
                    usage.execution_mode = "mocked"
                profile_summary = (
                    f"city={profile.city}, diet={profile.diet}, "
                    f"allergens={profile.allergens}, budget=₹{profile.budget}"
                )
                lang = detect_language(text)
                if lang != "en":
                    emit("language_detected", {"language": lang})
                prefs_summary = ""
                try:
                    prefs = get_preferences(user_id)
                    if prefs.personalization_enabled and (
                        prefs.favourite_cuisines or prefs.favourite_dishes or prefs.preferred_spice is not None
                    ):
                        prefs_summary = (
                            f"cuisines={prefs.favourite_cuisines}, dishes={prefs.favourite_dishes}, "
                            f"spice={prefs.preferred_spice}, lang={prefs.preferred_language}"
                        )
                except Exception:
                    pass
                contents = build_gemini_contents(
                    state, text, profile_summary, prefs_summary=prefs_summary, language=lang
                )
                max_rounds = max(1, settings.llm_max_tool_rounds)
                turn_budget_s = max(
                    1.0,
                    float(
                        getattr(
                            settings,
                            "llm_turn_timeout_seconds",
                            settings.llm_request_timeout_seconds * 2.5,
                        )
                    ),
                )
                turn_deadline = time.monotonic() + turn_budget_s
                final_text = ""

                for _ in range(max_rounds):
                    if time.monotonic() >= turn_deadline:
                        usage.timeout_stage = usage.timeout_stage or "turn_budget"
                        usage.loop_termination_reason = "turn_timeout"
                        usage.usage_status = "unknown"
                        raise AITimeoutError("Overall per-turn time budget exceeded")

                    round_calls = []
                    round_text_parts: list[str] = []
                    last_candidate_content = None

                    async def _consume_round():
                        nonlocal last_candidate_content
                        async for chunk in provider.generate_stream(
                            contents, GENIE_SYSTEM_INSTRUCTION, gemini_tools, usage
                        ):
                            chunk_calls = getattr(chunk, "function_calls", None) or []
                            if chunk_calls:
                                round_calls.extend(chunk_calls)
                            chunk_txt = getattr(chunk, "text", None) or ""
                            if chunk_txt:
                                round_text_parts.append(chunk_txt)
                                if (
                                    not round_calls
                                    and not executor.pending_preview
                                    and not executor.pending_budget_proposal
                                    and not executor.mutated_cart
                                ):
                                    emit("text_chunk", chunk_txt)
                            cands = getattr(chunk, "candidates", None) or []
                            if cands and getattr(cands[0], "content", None):
                                last_candidate_content = cands[0].content

                    rem_turn = max(0.05, turn_deadline - time.monotonic())
                    try:
                        await asyncio.wait_for(_consume_round(), timeout=rem_turn)
                    except asyncio.TimeoutError as exc:
                        usage.timeout_stage = usage.timeout_stage or "turn_budget"
                        usage.loop_termination_reason = "turn_timeout"
                        usage.usage_status = "unknown"
                        raise AITimeoutError("Overall per-turn time budget exceeded") from exc

                    if not round_calls:
                        final_text = "".join(round_text_parts).strip()
                        break

                    if last_candidate_content is not None:
                        contents.append(last_candidate_content)

                    fn_parts: list[types.Part] = []
                    for fc in round_calls:
                        rem_tool = turn_deadline - time.monotonic()
                        if rem_tool <= 0:
                            usage.timeout_stage = usage.timeout_stage or "turn_budget"
                            usage.loop_termination_reason = "turn_timeout"
                            usage.usage_status = "unknown"
                            raise AITimeoutError("Overall per-turn time budget exceeded")
                        try:
                            fn_res = await asyncio.wait_for(
                                executor.execute(fc.name, dict(fc.args or {})),
                                timeout=rem_tool,
                            )
                        except asyncio.TimeoutError as exc:
                            usage.timeout_stage = usage.timeout_stage or "tool_execution"
                            usage.loop_termination_reason = "turn_timeout"
                            usage.usage_status = "unknown"
                            raise AITimeoutError("Overall per-turn time budget exceeded") from exc
                        fn_parts.append(
                            types.Part.from_function_response(
                                name=fc.name, response={"result": fn_res}
                            )
                        )
                    contents.append(types.Content(role="user", parts=fn_parts))

                    if executor.should_terminate_loop:
                        break

                # 5. Deterministic confirmation rendering overrides model text
                if executor.pending_budget_proposal is not None:
                    prop = executor.pending_budget_proposal
                    msg = render_budget_approval_prompt(prop)
                    consent = build_pending_consent(
                        user_id=user_id,
                        conversation_id=conv_id,
                        action_type="BUDGET_APPROVAL",
                        cart_snapshot=prop.get("proposed_items", {}),
                        ticket_ref=prop["budget_approval_id"],
                        stage=1,
                        authoritative_total=prop.get("proposed_final_total", 0),
                        expires_at=prop.get("expires_at") or (time.time() + 900),
                    )
                    emit(
                        "budget_approval_required",
                        {
                            "prompt_id": consent["prompt_id"],
                            "action_type": consent["action_type"],
                            "summary": msg,
                            "proposed_total": prop.get("proposed_final_total", 0),
                            "expires_at": consent["expires_at"],
                        },
                    )
                    state["pending_consent"] = consent
                    state["agent_state"] = AgentState.AWAITING_BUDGET_APPROVAL.value
                    append_turn(state, "user", text)
                    append_turn(state, "model", msg)
                    return msg, usage

                # Deterministic completion for delegated ordering requests ONLY from current-turn verified matches
                if (
                    not executor.mutated_cart
                    and executor.pending_preview is None
                    and executor.pending_budget_proposal is None
                    and executor.current_turn_recommendations
                    and not turn_intent.negated
                    and not turn_intent.is_recommendation
                    and not turn_intent.is_question
                ):
                    is_order_req = bool(
                        re.search(
                            r"\b(get me|order me|bring me|i want to order|get something|order something|mere liye manga do|manga do|mangao|order)\b",
                            norm_low,
                        )
                    )
                    if is_order_req:
                        qty = turn_intent.quantity
                        eligible = []
                        for d in executor.current_turn_recommendations:
                            d_obj = catalog.get(d.get("dish_id", ""))
                            if d_obj is None:
                                continue
                            if (
                                validate_dish_for_intent(
                                    d_obj,
                                    qty,
                                    turn_intent,
                                    profile=profile,
                                    rec_eta=d.get("delivery_eta_minutes"),
                                    check_dish_match=True,
                                )
                                is None
                            ):
                                eligible.append(d)

                        if eligible:
                            best = eligible[0]
                            try:
                                await self._call_mcp_direct(
                                    mcp_session,
                                    "add_to_cart",
                                    {"dish_id": best["dish_id"], "quantity": qty},
                                    usage,
                                    emit,
                                    deadline=turn_deadline,
                                )
                                executor.mutated_cart = True
                                usage.cart_mutated = True
                            except ValueError as exc:
                                final_text = str(exc)

                if executor.mutated_cart and executor.pending_preview is None:
                    try:
                        vc = await self._call_mcp_direct(
                            mcp_session, "view_cart", {}, usage, emit, deadline=turn_deadline
                        )
                        if vc.get("items") and vc.get("budget_valid", True) and vc.get("dietary_valid", True):
                            executor.pending_preview = await self._call_mcp_direct(
                                mcp_session, "preview_order", {}, usage, emit, deadline=turn_deadline
                            )
                            usage.preview_generated = True
                    except ValueError:
                        pass

                if executor.pending_preview is not None:
                    msg = self._prepare_preview_consent(
                        state, user_id, conv_id, executor.pending_preview, emit
                    )
                    append_turn(state, "user", text)
                    append_turn(state, "model", msg)
                    return msg, usage

                if not final_text:
                    if not executor.mutated_cart and (
                        usage.empty_result_count > 0 or usage.loop_termination_reason
                    ):
                        final_text = (
                            "Sorry, no matching eligible dishes were found within your constraints. "
                            "Your cart was not modified. Would you like to see available alternatives?"
                        )
                    elif not executor.mutated_cart:
                        final_text = "Your cart was not modified. Please let me know how you would like to proceed."
                    else:
                        final_text = "Your cart was updated. Please check your cart or ask for a preview to proceed."

                append_turn(state, "user", text)
                append_turn(state, "model", final_text)
                return final_text, usage
            except AIProviderError as exc:
                logger.warning("Gemini provider unavailable (%s)", type(exc).__name__)
                usage.provider_error = type(exc).__name__
                if isinstance(exc, AIQuotaError):
                    usage.execution_mode = "quota_blocked"
                else:
                    usage.execution_mode = "provider_error"
                if executor.mutated_cart:
                    return (
                        "Your cart was updated, but the assistant timed out or became unavailable before finishing. "
                        "No order was placed—please review your cart or request a preview.",
                        usage,
                    )
                if not settings.llm_fallback_enabled:
                    if isinstance(exc, AITimeoutError):
                        return (
                            "The assistant timed out before making any changes. "
                            "Your cart is unchanged and no order was placed.",
                            usage,
                        )
                    return (
                        "AI assistant is temporarily unavailable. Check your cart before retrying.",
                        usage,
                    )
                usage.fallback_used = True
                usage.execution_mode = "gemini_fallback"
                usage.usage_status = "fallback"

        # 6. Intentional rule-based execution OR Gemini fallback
        async def rule_call(name, **args):
            if name == "place_order":
                raise ValueError("Confirmation required before placing order.")
            res = await self._call_mcp_direct(mcp_session, name, args, usage, emit)
            if name == "preview_order" and res.get("confirmation_id"):
                state["_rule_preview"] = res
            return res

        from app.ai.intent import normalize_text

        reply = await rule_based_respond(normalize_text(text).lower().strip(), state, rule_call)
        rp = state.pop("_rule_preview", None)
        if rp is not None:
            reply = self._prepare_preview_consent(state, user_id, conv_id, rp, emit)
        append_turn(state, "user", text)
        append_turn(state, "model", reply)
        return reply, usage
