"""Playwright end-to-end browser tests and screenshot capture for Twiggy Genie Phase 7."""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Configure disposable DB before importing main
_TMP_DIR = tempfile.mkdtemp(prefix="twiggy_p7_e2e_")
os.environ["DB"] = os.path.join(_TMP_DIR, "e2e.db")
os.environ["LLM_ENABLED"] = "true"
os.environ["MCP_URL"] = "http://127.0.0.1:18765/mcp"

import httpx
import uvicorn
from playwright.sync_api import sync_playwright

import main as m
import app.routes.chat as chat_route
from google.genai import types
from app.ai.provider import LLMProvider

SHOT_DIR = Path("screenshots")
SHOT_DIR.mkdir(exist_ok=True)
BASE_URL = "http://127.0.0.1:18765"


class _DeterministicE2EProvider(LLMProvider):
    """Mocked Gemini provider that drives real MCP tool calls without consuming API quota."""

    def _make_resp(self, part: types.Part) -> types.GenerateContentResponse:
        return types.GenerateContentResponse(
            candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))]
        )

    async def generate(self, contents, system_instruction, tools, usage):
        last_user = ""
        has_tool_response = False
        for c in reversed(contents):
            if c.role == "user" and c.parts:
                for p in c.parts:
                    if getattr(p, "function_response", None):
                        has_tool_response = True
                        break
                    if getattr(p, "text", None) and not last_user:
                        last_user = p.text.lower()
                if has_tool_response or last_user:
                    break

        if not has_tool_response:
            if "preview" in last_user:
                return self._make_resp(types.Part.from_function_call(name="preview_order", args={}))
            if "paneer" in last_user or "spicy" in last_user:
                return self._make_resp(
                    types.Part.from_function_call(
                        name="search_restaurants",
                        args={"query": "paneer", "max_price": 300},
                    )
                )

        return self._make_resp(
            types.Part.from_text(text="Here are eligible dishes matching your dietary and budget constraints.")
        )

    async def generate_stream(self, contents, system_instruction, tools, usage):
        yield await self.generate(contents, system_instruction, tools, usage)


def _start_server():
    chat_route._agent._provider = _DeterministicE2EProvider()
    config = uvicorn.Config(m.app, host="127.0.0.1", port=18765, log_level="warning")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(40):
        try:
            if httpx.get(f"{BASE_URL}/health", timeout=1.0).status_code == 200:
                break
        except Exception:
            time.sleep(0.25)
    return server


def run_browser_e2e() -> dict:
    server = _start_server()
    results: dict[str, str] = {}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()

            # 1. Login screen
            page.goto(BASE_URL, wait_until="networkidle")
            page.get_by_role("tab", name="Sign In").wait_for(timeout=10000)
            page.screenshot(path=str(SHOT_DIR / "01_login.png"))
            results["login_screen"] = "PASS"

            # 2. Registration screen & account creation
            page.get_by_role("tab", name="Create Account").click()
            page.fill("#auth-email", f"e2e_{int(time.time())}@example.com")
            page.fill("#auth-password", "StrongPass123!")
            page.fill("#auth-address", "100ft Road Indiranagar")
            page.screenshot(path=str(SHOT_DIR / "02_registration.png"))
            page.get_by_role("button", name="Create Account").click()

            # Wait for main chat screen
            page.get_by_text("What are you craving today?").wait_for(timeout=10000)
            page.screenshot(path=str(SHOT_DIR / "03_main_chat.png"))
            results["registration_and_welcome"] = "PASS"

            # 3. Account switching via Logout + Demo Mode
            page.get_by_role("button", name="Logout").click()
            page.get_by_role("tab", name="Demo Mode").click()
            page.get_by_role("button", name="Start Demo Session").click()
            page.get_by_text("What are you craving today?").wait_for(timeout=10000)
            results["account_switch_demo"] = "PASS"

            # 4. Recommendation cards via chat query (real MCP search_restaurants)
            composer = page.get_by_label("Chat message")
            composer.fill("Show me paneer dishes under 300")
            page.get_by_role("button", name="Send message").click()
            add_btn = page.get_by_role("button", name="Add", exact=True).first
            add_btn.wait_for(timeout=15000)
            page.screenshot(path=str(SHOT_DIR / "04_recommendation_cards.png"))
            results["recommendation_cards"] = "PASS"

            # 5. Live cart: add dish via UI button
            add_btn.click()
            page.wait_for_function(
                "() => !document.querySelector('aside[aria-label=\"Shopping cart\"] button:last-of-type')?.disabled",
                timeout=10000,
            )
            page.wait_for_timeout(300)
            page.screenshot(path=str(SHOT_DIR / "05_live_cart.png"))
            results["live_cart"] = "PASS"

            # 6. Order preview -> confirmation card -> ack -> confirm button
            page.get_by_role("button", name="Review Order").click()
            confirm_card = page.get_by_test_id("confirmation-card").first
            confirm_card.wait_for(timeout=15000)
            confirm_btn = confirm_card.get_by_role("button", name="Confirm")
            page.wait_for_function(
                "() => !document.querySelector('[data-testid=\"confirmation-card\"] button').disabled",
                timeout=10000,
            )
            page.screenshot(path=str(SHOT_DIR / "06_order_confirmation.png"))
            confirm_btn.click()
            page.get_by_text("Completed").first.wait_for(timeout=15000)
            results["order_confirmation_and_place"] = "PASS"

            # 7. Order history & live tracking modal (verifies real backend order created)
            page.get_by_role("button", name="Order History & Tracking").click()
            page.get_by_text("Orders & Live Tracking").wait_for(timeout=10000)
            page.locator("div[role='dialog'] ul li button").first.click()
            page.get_by_text("Live Tracking Timeline").wait_for(timeout=10000)
            page.screenshot(path=str(SHOT_DIR / "07_order_tracking.png"))
            page.get_by_role("button", name="Close orders dialog").click()
            results["order_tracking"] = "PASS"

            # 8. Conversation history
            page.get_by_role("button", name="New Conversation").first.click()
            page.wait_for_timeout(400)
            page.screenshot(path=str(SHOT_DIR / "08_conversation_history.png"))
            results["conversation_history"] = "PASS"

            # 9. Profile & Preferences modal
            page.get_by_role("button", name="Saved Preferences").click()
            page.get_by_text("Personalization Enabled").wait_for(timeout=10000)
            page.screenshot(path=str(SHOT_DIR / "09_profile_preferences.png"))
            page.get_by_role("button", name="Close settings").click()
            results["profile_preferences"] = "PASS"

            # 10. Mobile responsive layout (390x844, no horizontal overflow)
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(400)
            overflow = page.evaluate(
                "() => document.documentElement.scrollWidth > document.documentElement.clientWidth"
            )
            assert not overflow, "Horizontal overflow detected at 390px mobile width"
            page.screenshot(path=str(SHOT_DIR / "10_mobile_layout.png"))
            results["mobile_responsive_390px"] = "PASS"

            # 11. Browser refresh preserves authenticated session
            page.reload(wait_until="networkidle")
            page.get_by_label("Chat message").wait_for(timeout=10000)
            results["browser_refresh_session"] = "PASS"

            browser.close()
    finally:
        server.should_exit = True
    return results


if __name__ == "__main__":
    res = run_browser_e2e()
    for k, v in res.items():
        print(f"{k}: {v}")
