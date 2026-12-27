"""Structured streaming event formatter preserving index.html and evaluate.py compatibility."""

TOOL_ACTIVITY_LABELS = {
    "search_restaurants": "Searching restaurants...",
    "get_menu": "Checking restaurant menu...",
    "add_to_cart": "Updating your cart...",
    "view_cart": "Checking your cart...",
    "preview_order": "Preparing your order preview...",
    "place_order": "Placing your order...",
    "track_order": "Checking order status...",
    "cancel_order": "Cancelling your order...",
}


def format_event(kind: str, payload) -> dict:
    if kind == "tool":
        return {
            "tool": payload,
            "activity": TOOL_ACTIVITY_LABELS.get(payload, f"Running {payload}..."),
        }
    if kind == "text_chunk":
        return {"text_chunk": payload}
    if kind == "reply":
        return {"reply": payload}
    return {kind: payload}
