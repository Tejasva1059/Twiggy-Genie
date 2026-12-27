"""Bounded per-conversation history and structured short-term memory."""
from google.genai import types
from app.services.recommendations import get_ist_meal_period

MAX_HISTORY_TURNS = 6


def append_turn(state: dict, role: str, text: str) -> None:
    history = state.setdefault("history", [])
    history.append({"role": role, "text": text[:500]})
    if len(history) > MAX_HISTORY_TURNS * 2:
        state["history"] = history[-(MAX_HISTORY_TURNS * 2) :]


def build_gemini_contents(
    state: dict,
    user_text: str,
    profile_summary: str,
    prefs_summary: str = "",
    language: str = "en",
) -> list[types.Content]:
    contents: list[types.Content] = []
    for item in state.get("history", [])[-(MAX_HISTORY_TURNS * 2) :]:
        role = "user" if item.get("role") == "user" else "model"
        contents.append(
            types.Content(role=role, parts=[types.Part.from_text(text=item["text"])])
        )
    ctx_parts = [
        f"User: {profile_summary}",
        f"MealPeriod(IST): {get_ist_meal_period()}",
        f"Language: {language}",
    ]
    if prefs_summary:
        ctx_parts.append(f"Preferences: {prefs_summary}")
    last_recs = state.get("last_recommended_dishes") or []
    if last_recs:
        rec_str = "; ".join(
            f"#{r['index']}:{r['dish_id']}({r['name']},₹{r['price']},{r['restaurant_id']})"
            for r in last_recs[:10]
        )
        ctx_parts.append(f"LastRecommended: [{rec_str}]")
    prompt = "[" + " | ".join(ctx_parts) + f"]\nUser: {user_text}"
    contents.append(types.Content(role="user", parts=[types.Part.from_text(text=prompt)]))
    return contents
