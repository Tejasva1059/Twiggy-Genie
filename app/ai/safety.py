"""Deterministic confirmation state machine, consent records, rendering, and sanitization."""
import re
import secrets
import time
from enum import Enum


class AgentState(str, Enum):
    IDLE = "IDLE"
    BROWSING = "BROWSING"
    AWAITING_CLARIFICATION = "AWAITING_CLARIFICATION"
    CART_ACTIVE = "CART_ACTIVE"
    AWAITING_BUDGET_APPROVAL = "AWAITING_BUDGET_APPROVAL"
    AWAITING_ORDER_CONFIRMATION = "AWAITING_ORDER_CONFIRMATION"
    AWAITING_HIGH_VALUE_CONFIRMATION = "AWAITING_HIGH_VALUE_CONFIRMATION"
    ORDER_PLACED = "ORDER_PLACED"
    AWAITING_CANCELLATION_CONFIRMATION = "AWAITING_CANCELLATION_CONFIRMATION"


_EXPLICIT_YES_RE = re.compile(
    r"^(?:yes|yes please|yep|yeah|confirm|confirmed|place order|place the order|"
    r"go ahead|proceed|haan|ha|hanji|haan kar do|order kar do|ok confirm|okay confirm)[\s.!]*$",
    re.IGNORECASE,
)

_EXPLICIT_NO_RE = re.compile(
    r"^(?:no|nope|nahi|mat|cancel|stop|don'?t|do not|never)[\s.!]*$|"
    r"\b(?:do not|don'?t|never|mat|nahi)\s+(?:place|confirm|order|proceed|cancel|add)\b|"
    r"\babhi\s+order\s+mat\s+karna\b",
    re.IGNORECASE,
)

_CONDITIONAL_RE = re.compile(
    r"\b(?:but|lekin|par|magar|if|agar|maybe|shayad|badal|change)\b|\?",
    re.IGNORECASE,
)

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_HINGLISH_RE = re.compile(
    r"\b(?:kuch|dikhao|chahiye|kar\s+do|hata\s+do|nahi|mat|haan|thoda|kam|pichli|mera|kaha|abhi|bilkul|andar|bina)\b",
    re.IGNORECASE,
)


def detect_language(text: str) -> str:
    if _DEVANAGARI_RE.search(text):
        return "hi"
    if _HINGLISH_RE.search(text):
        return "hinglish"
    return "en"

_SENSITIVE_KEYS = frozenset(
    {
        "confirmation_id",
        "budget_approval_id",
        "token",
        "password",
        "pw",
        "salt",
        "ticket",
        "description",
        "lat",
        "lng",
        "latitude",
        "longitude",
    }
)


def classify_confirmation_turn(text: str) -> str:
    """Return 'YES', 'NO', or 'OTHER' for a fresh user turn."""
    cleaned = text.strip()
    if _EXPLICIT_NO_RE.search(cleaned):
        return "NO"
    if _CONDITIONAL_RE.search(cleaned):
        return "OTHER"
    if _EXPLICIT_YES_RE.match(cleaned):
        return "YES"
    return "OTHER"


def sanitize_for_model(obj):
    """Recursively strip sensitive credentials, confirmation/approval IDs, and untrusted descriptions."""
    if isinstance(obj, dict):
        return {
            k: sanitize_for_model(v)
            for k, v in obj.items()
            if k not in _SENSITIVE_KEYS
        }
    if isinstance(obj, list):
        return [sanitize_for_model(x) for x in obj]
    return obj


def build_pending_consent(
    user_id: int,
    conversation_id: str,
    action_type: str,
    cart_snapshot: dict,
    ticket_ref: str,
    stage: int,
    authoritative_total: int,
    expires_at: float,
) -> dict:
    """Create a backend-only pending consent record (prompt_delivered and acknowledged start False)."""
    now = time.time()
    return {
        "prompt_id": secrets.token_urlsafe(16),
        "uid": user_id,
        "conversation_id": conversation_id,
        "action_type": action_type,
        "cart_snapshot": dict(cart_snapshot),
        "ticket_ref": ticket_ref,
        "stage": stage,
        "authoritative_total": authoritative_total,
        "assistant_message_id": secrets.token_hex(8),
        "created_at": now,
        "expires_at": expires_at,
        "prompt_delivered": False,
        "acknowledged": False,
        "acknowledged_at": None,
        "consumed": False,
    }


def render_order_confirmation(preview: dict, is_high_value_stage2: bool = False) -> str:
    """Deterministically render an authoritative order summary and placement question from MCP data."""
    items = preview.get("items") or []
    quantities = preview.get("quantities") or {}
    line_totals = preview.get("line_totals") or {}
    restaurant = preview.get("restaurant_name") or (items[0].get("restaurant") if items else "Restaurant")
    total = preview.get("total", 0)
    eta = preview.get("estimated_delivery_time") or max((i.get("eta", 0) for i in items), default=0)

    lines = ["Your order summary", "", f"Restaurant: {restaurant}", ""]
    for d in items:
        did = d["dish_id"]
        qty = quantities.get(did, 1)
        unit_price = d["price"]
        lt = line_totals.get(did, unit_price * qty)
        lines.append(f"{qty} × {d['name']} — ₹{lt} (₹{unit_price} each)")

    lines.append("")
    lines.append(f"Total: ₹{total}")
    lines.append(f"Estimated delivery: {eta} minutes")
    lines.append("")
    if is_high_value_stage2:
        lines.append("This order exceeds ₹2,000 and requires a second explicit confirmation.")
        lines.append("Confirm again to place this order? Reply Yes or No.")
    else:
        lines.append("Would you like me to place this order?")
        lines.append("Reply Yes or No.")
    return "\n".join(lines)


def render_budget_approval_prompt(proposal: dict) -> str:
    """Deterministically render an authoritative budget approval question from MCP data."""
    cur_budget = proposal.get("current_budget", 0)
    proposed_total = proposal.get("proposed_final_total", 0)
    excess = proposal.get("excess_amount", max(0, proposed_total - cur_budget))
    proposed_items = proposal.get("proposed_items") or {}
    items_desc = ", ".join(f"{qty} × {did}" for did, qty in proposed_items.items())
    return (
        f"Your current budget is ₹{cur_budget}. "
        f"This order ({items_desc}) costs ₹{proposed_total} (₹{excess} above your budget).\n"
        "Would you like to approve this temporary budget increase for this order? Reply Yes or No."
    )


def render_cancellation_prompt(order: dict) -> str:
    """Deterministically render an order cancellation confirmation prompt."""
    oid = order.get("order_id", "")
    rest = order.get("restaurant_name") or "your restaurant"
    total = (order.get("cart") or {}).get("total", 0)
    status = order.get("status", "PLACED")
    return (
        f"Order {oid} from {rest} (₹{total}, status: {status}).\n"
        "Are you sure you want to cancel this order? Reply Yes or No."
    )
