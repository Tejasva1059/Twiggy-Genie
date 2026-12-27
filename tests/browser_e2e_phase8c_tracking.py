"""Phase 8C Playwright tests for live chat OrderTrackingCard, SSE updates, polling fallback, refresh, and mobile."""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_TMP_DIR = tempfile.mkdtemp(prefix="twiggy_p8c_e2e_")
os.environ["DB"] = os.path.join(_TMP_DIR, "e2e8c.db")
os.environ["LLM_ENABLED"] = "true"
os.environ["MCP_URL"] = "http://127.0.0.1:18769/mcp"
os.environ["ORDER_STAGE_SECONDS"] = "0.6"

import httpx
import uvicorn
from google.genai import types
from playwright.sync_api import sync_playwright
import app.routes.chat as chat_route
import main as m
from app.ai.provider import LLMProvider

BASE_URL = "http://127.0.0.1:18769"
SHOT_DIR = Path("screenshots")
SHOT_DIR.mkdir(exist_ok=True)


class _TrackMockProvider(LLMProvider):
    def _resp(self, part: types.Part) -> types.GenerateContentResponse:
        return types.GenerateContentResponse(
            candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))]
        )

    async def generate(self, contents, system_instruction, tools, usage):
        has_tool = any(
            getattr(p, "function_response", None)
            for c in contents
            if c.role in ("user", "tool") and c.parts
            for p in c.parts
        )
        if not has_tool:
            return self._resp(types.Part.from_function_call(name="preview_order", args={}))
        return self._resp(types.Part.from_text(text="Order preview ready."))

    async def generate_stream(self, contents, system_instruction, tools, usage):
        yield await self.generate(contents, system_instruction, tools, usage)


def _start_server():
    chat_route._agent._provider = _TrackMockProvider()
    config = uvicorn.Config(m.app, host="127.0.0.1", port=18769, log_level="warning")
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


def run_phase8c_playwright() -> dict[str, str]:
    server = _start_server()
    results: dict[str, str] = {}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()

            page.goto(BASE_URL, wait_until="networkidle")
            page.get_by_role("tab", name="Demo Mode").click()
            page.get_by_role("button", name="Start Demo Session").click()
            page.get_by_text("What are you craving today?").wait_for(timeout=10000)

            # Seed cart via API, then preview & confirm via chat
            page.evaluate(
                "async () => await fetch('/api/add_to_cart?dish_id=D0001&quantity=1', { method: 'POST', headers: { Authorization: 'Bearer ' + sessionStorage.getItem('twiggy_token') } })"
            )
            page.get_by_label("Chat message").fill("Preview my order")
            page.get_by_role("button", name="Send message").click()

            page.wait_for_function(
                "() => !document.querySelector('[data-testid=\"confirmation-card\"] button')?.disabled",
                timeout=10000,
            )
            page.get_by_test_id("confirmation-card").last.get_by_role("button", name="Confirm").click()

            # Live OrderTrackingCard appears in chat and progresses automatically to DELIVERED!
            card = page.get_by_test_id("order-tracking-card").first
            card.wait_for(timeout=10000)
            page.screenshot(path=str(SHOT_DIR / "15_live_tracking_desktop.png"))
            card.get_by_text("Your order has been delivered.").wait_for(timeout=10000)
            results["live_chat_tracking_sse_lifecycle"] = "PASS"

            # Mobile 390px tracking layout check
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(300)
            overflow = page.evaluate(
                "() => document.documentElement.scrollWidth > document.documentElement.clientWidth"
            )
            assert not overflow
            page.screenshot(path=str(SHOT_DIR / "16_live_tracking_mobile.png"))
            results["mobile_tracking_390px"] = "PASS"

            # Browser refresh while active order is PLACED/in-progress restores 1 tracking card & continues SSE updates
            page.evaluate(
                "async () => await fetch('/api/add_to_cart?dish_id=D0001&quantity=1', { method: 'POST', headers: { Authorization: 'Bearer ' + sessionStorage.getItem('twiggy_token') } })"
            )
            page.get_by_label("Chat message").fill("Preview my order")
            page.get_by_role("button", name="Send message").click()
            page.wait_for_function(
                "() => { const cards = document.querySelectorAll('[data-testid=\"confirmation-card\"]'); return cards.length && !cards[cards.length-1].querySelector('button')?.disabled; }",
                timeout=10000,
            )
            page.get_by_test_id("confirmation-card").last.get_by_role("button", name="Confirm").click()
            page.get_by_test_id("order-tracking-card").nth(1).wait_for(timeout=10000)

            page.reload(wait_until="networkidle")
            page.get_by_label("Chat message").wait_for(timeout=10000)
            # Restored conversation has 2 tracking cards (1st delivered + 2nd active), no duplicates
            assert page.get_by_test_id("order-tracking-card").count() == 2
            page.get_by_test_id("order-tracking-card").nth(1).get_by_text("Your order has been delivered.").wait_for(timeout=10000)
            results["browser_refresh_restores_active_tracking"] = "PASS"

            # Polling fallback check: abort /events route and place second order
            page.route("**/api/orders/*/events", lambda route: route.abort())
            page.evaluate(
                "async () => await fetch('/api/add_to_cart?dish_id=D0001&quantity=1', { method: 'POST', headers: { Authorization: 'Bearer ' + sessionStorage.getItem('twiggy_token') } })"
            )
            page.get_by_label("Chat message").fill("Preview my order")
            page.get_by_role("button", name="Send message").click()
            page.wait_for_function(
                "() => { const cards = document.querySelectorAll('[data-testid=\"confirmation-card\"]'); return cards.length && !cards[cards.length-1].querySelector('button')?.disabled; }",
                timeout=10000,
            )
            page.get_by_test_id("confirmation-card").last.get_by_role("button", name="Confirm").click()
            page.get_by_test_id("order-tracking-card").last.get_by_text("Polling fallback").wait_for(timeout=10000)
            results["polling_fallback"] = "PASS"

            ctx.close()
            browser.close()
    finally:
        server.should_exit = True
    return results


if __name__ == "__main__":
    res = run_phase8c_playwright()
    for k, v in res.items():
        print(f"{k}: {v}")
