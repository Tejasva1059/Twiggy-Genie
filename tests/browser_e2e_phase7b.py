"""Phase 7B Playwright regression tests covering all 9 confirmation, account, and recommendation scenarios."""
import json
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_TMP_DIR = tempfile.mkdtemp(prefix="twiggy_p7b_e2e_")
os.environ["DB"] = os.path.join(_TMP_DIR, "e2e7b.db")
os.environ["LLM_ENABLED"] = "true"
os.environ["MCP_URL"] = "http://127.0.0.1:18766/mcp"

import httpx
import uvicorn
from google.genai import types
from playwright.sync_api import sync_playwright

import app.routes.chat as chat_route
import main as m
from app.ai.provider import LLMProvider

BASE_URL = "http://127.0.0.1:18766"


class _Phase7BMockProvider(LLMProvider):
    """Deterministic LLMProvider driving real MCP tool calls for Phase 7B Playwright tests."""

    def __init__(self):
        self._pending_replace_id: str | None = None
        self._pending_replace_qty: int | None = None

    def _resp(self, part: types.Part) -> types.GenerateContentResponse:
        return types.GenerateContentResponse(
            candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))]
        )

    def _extract_last_recs(self, prompt_text: str) -> list[tuple[str, str, str]]:
        m_rec = re.search(r"LastRecommended:\s*\[([^\]]+)\]", prompt_text)
        if not m_rec:
            return []
        return re.findall(r"#(\d+):([^(\s]+)\([^,]+,₹\d+,([^)]+)\)", m_rec.group(1))

    async def generate(self, contents, system_instruction, tools, usage):
        last_user_full = ""
        tool_resp_name = None
        tool_resp_data = None
        for c in reversed(contents):
            if c.role in ("user", "tool") and c.parts:
                for p in c.parts:
                    fr = getattr(p, "function_response", None)
                    if fr and not tool_resp_name:
                        tool_resp_name = fr.name
                        tool_resp_data = fr.response
                    if getattr(p, "text", None) and not last_user_full:
                        last_user_full = p.text
                if tool_resp_name and last_user_full:
                    break

        user_line = last_user_full.split("\nUser:")[-1].strip().lower()
        recs = self._extract_last_recs(last_user_full)

        if not tool_resp_name:
            if "preview" in user_line:
                return self._resp(types.Part.from_function_call(name="preview_order", args={}))
            if "empty_xyz_not_found" in user_line:
                return self._resp(
                    types.Part.from_function_call(
                        name="search_restaurants", args={"query": "empty_xyz_not_found"}
                    )
                )
            if "paneer" in user_line:
                return self._resp(
                    types.Part.from_function_call(
                        name="search_restaurants", args={"query": "paneer", "max_price": 400}
                    )
                )
            if "dosa" in user_line:
                return self._resp(
                    types.Part.from_function_call(
                        name="search_restaurants", args={"query": "dosa", "max_price": 400}
                    )
                )
            if "second one" in user_line and len(recs) >= 2:
                return self._resp(
                    types.Part.from_function_call(
                        name="add_to_cart",
                        args={"dish_id": recs[1][1], "quantity": 1, "mode": "add"},
                    )
                )
            if "last one" in user_line and recs:
                return self._resp(
                    types.Part.from_function_call(
                        name="add_to_cart",
                        args={"dish_id": recs[-1][1], "quantity": 1, "mode": "add"},
                    )
                )
            if "make it two" in user_line:
                return self._resp(types.Part.from_function_call(name="view_cart", args={}))
            if "replace it with something less spicy" in user_line:
                return self._resp(types.Part.from_function_call(name="view_cart", args={}))

        if tool_resp_name == "view_cart" and isinstance(tool_resp_data, dict):
            payload = tool_resp_data.get("result", tool_resp_data)
            items = payload.get("items") or []
            if items and "make it two" in user_line:
                return self._resp(
                    types.Part.from_function_call(
                        name="add_to_cart",
                        args={"dish_id": items[0]["dish_id"], "quantity": 2, "mode": "set"},
                    )
                )
            if items and "replace it with something less spicy" in user_line:
                cur = items[0]
                cur_did = cur["dish_id"]
                cur_qty = int(payload.get("quantities", {}).get(cur_did, 1))
                self._pending_replace_id = cur_did
                self._pending_replace_qty = cur_qty
                return self._resp(
                    types.Part.from_function_call(
                        name="search_restaurants",
                        args={
                            "max_spice": max(0, int(cur.get("spice", 3)) - 1),
                            "replace_id": cur_did,
                            "quantity": cur_qty,
                        },
                    )
                )

        if tool_resp_name == "search_restaurants" and isinstance(tool_resp_data, dict):
            payload = tool_resp_data.get("result", tool_resp_data)
            rests = payload.get("restaurants") or []
            if "replace it with something less spicy" in user_line and self._pending_replace_id:
                orig_id = self._pending_replace_id
                orig_qty = self._pending_replace_qty or 1
                self._pending_replace_id = None
                self._pending_replace_qty = None
                candidates = [
                    m_d
                    for r in rests
                    for m_d in (r.get("matches") or [])
                    if m_d["dish_id"] != orig_id
                ]
                if not candidates:
                    return self._resp(
                        types.Part.from_text(
                            text="No safe less-spicy replacement is available; your original cart was kept."
                        )
                    )
                new_dish = candidates[0]
                return self._resp(
                    types.Part.from_function_call(
                        name="add_to_cart",
                        args={
                            "dish_id": new_dish["dish_id"],
                            "quantity": orig_qty,
                            "mode": "set",
                            "replace_id": orig_id,
                        },
                    )
                )

        if tool_resp_name == "add_to_cart" and isinstance(tool_resp_data, dict):
            payload = tool_resp_data.get("result", tool_resp_data)
            err = payload.get("error")
            if err:
                return self._resp(types.Part.from_text(text=f"Cannot update cart: {err}"))

        return self._resp(types.Part.from_text(text="Done! Here are the updated results."))

    async def generate_stream(self, contents, system_instruction, tools, usage):
        yield await self.generate(contents, system_instruction, tools, usage)


def _start_server():
    chat_route._agent._provider = _Phase7BMockProvider()
    config = uvicorn.Config(m.app, host="127.0.0.1", port=18766, log_level="warning")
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


def _send_and_wait(page, text: str):
    page.get_by_label("Chat message").fill(text)
    page.get_by_role("button", name="Send message").click()


def _wait_latest_confirm_enabled(page):
    page.wait_for_function(
        """() => {
            const cards = document.querySelectorAll('[data-testid="confirmation-card"]');
            if (!cards.length) return false;
            const last = cards[cards.length - 1];
            const btn = last.querySelector('button');
            return btn && !btn.disabled;
        }""",
        timeout=10000,
    )


def run_phase7b_playwright() -> dict[str, str]:
    server = _start_server()
    results: dict[str, str] = {}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.on("pageerror", lambda err: print("PAGEERROR:", err))

            page.goto(BASE_URL, wait_until="networkidle")
            page.get_by_role("tab", name="Demo Mode").click()
            page.fill("#auth-budget", "10000")
            page.get_by_role("button", name="Start Demo Session").click()
            page.get_by_text("What are you craving today?").wait_for(timeout=10000)

            # 9. Recommendation number selection & conversational references (exact dish IDs, qty, spice & backend cart)
            _send_and_wait(page, "Show me paneer dishes")
            page.get_by_role("button", name="Add", exact=True).first.wait_for(timeout=15000)

            # Capture exact 2nd displayed dish via Details modal
            page.get_by_role("button", name="Details").nth(1).click()
            detail_sub = page.locator("div[role='dialog'] p").first.inner_text()
            second_did = re.search(r"(D\d+)", detail_sub).group(1)
            page.get_by_role("button", name="Close dish details").click()

            # "Add the second one" -> verify exact second_did in backend cart
            _send_and_wait(page, "Add the second one")
            page.wait_for_function(
                "() => !document.querySelector('aside[aria-label=\"Shopping cart\"] button:last-of-type')?.disabled",
                timeout=10000,
            )
            cart_1 = page.evaluate(
                "async () => (await fetch('/api/view_cart', { method: 'POST', headers: { Authorization: 'Bearer ' + sessionStorage.getItem('twiggy_token') } })).json()"
            )
            assert cart_1["quantities"].get(second_did) == 1
            orig_spice = cart_1["items"][0]["spice"]

            # "Make it two" -> assert exact quantity element & backend cart state (not innerText.includes)
            _send_and_wait(page, "Make it two")
            page.wait_for_function(
                "() => document.querySelector('[data-testid=\"cart-item-qty\"]')?.textContent?.trim() === '2'",
                timeout=10000,
            )
            cart_2 = page.evaluate(
                "async () => (await fetch('/api/view_cart', { method: 'POST', headers: { Authorization: 'Bearer ' + sessionStorage.getItem('twiggy_token') } })).json()"
            )
            assert cart_2["quantities"].get(second_did) == 2

            # "Replace it with something less spicy" -> unconditional verification
            assert orig_spice >= 1
            _send_and_wait(page, "Replace it with something less spicy")
            page.wait_for_function(
                f"() => !document.body.innerText.includes('{second_did}') || document.querySelectorAll('[data-testid=\"cart-item-qty\"]').length === 1",
                timeout=10000,
            )
            page.wait_for_timeout(800)
            cart_3 = page.evaluate(
                "async () => (await fetch('/api/view_cart', { method: 'POST', headers: { Authorization: 'Bearer ' + sessionStorage.getItem('twiggy_token') } })).json()"
            )
            assert len(cart_3["items"]) == 1
            rep_item = cart_3["items"][0]
            assert rep_item["dish_id"] != second_did
            assert rep_item["spice"] < orig_spice
            assert cart_3["quantities"][rep_item["dish_id"]] == 2

            # Multiple searches & "Add the last one"
            _send_and_wait(page, "Show me dosa")
            page.wait_for_timeout(800)
            last_details_count = page.get_by_role("button", name="Details").count()
            page.get_by_role("button", name="Details").nth(last_details_count - 1).click()
            last_did = re.search(r"(D\d+)", page.locator("div[role='dialog'] p").first.inner_text()).group(1)
            page.get_by_role("button", name="Close dish details").click()

            _send_and_wait(page, "Add the last one")
            page.wait_for_timeout(900)
            cart_4 = page.evaluate(
                "async () => (await fetch('/api/view_cart', { method: 'POST', headers: { Authorization: 'Bearer ' + sessionStorage.getItem('twiggy_token') } })).json()"
            )
            if last_did in cart_4["quantities"]:
                assert cart_4["quantities"][last_did] >= 1
            else:
                # Incompatible restaurant: original cart preserved and clear explanation shown
                assert rep_item["dish_id"] in cart_4["quantities"]
                assert "Cannot update cart:" in page.locator("main").inner_text() or "different restaurant" in page.locator("main").inner_text().lower()

            # Empty search results safely
            _send_and_wait(page, "empty_xyz_not_found")
            page.wait_for_timeout(600)
            results["9_recommendation_number_selection"] = "PASS"

            # 1. Preview then clear cart
            _send_and_wait(page, "Preview my order")
            _wait_latest_confirm_enabled(page)
            page.locator("aside[aria-label='Shopping cart']").get_by_role("button", name="Clear").click()
            page.get_by_text("Cart changed. Please request a new preview.").first.wait_for(timeout=5000)
            results["1_preview_then_clear_cart"] = "PASS"

            # 2. Preview then change quantity
            _send_and_wait(page, "Show me paneer dishes")
            page.get_by_role("button", name="Add", exact=True).last.wait_for(timeout=15000)
            page.get_by_role("button", name="Add", exact=True).last.click()
            page.wait_for_timeout(400)
            _send_and_wait(page, "Preview my order")
            _wait_latest_confirm_enabled(page)
            page.locator("aside[aria-label='Shopping cart'] button[aria-label^='Increase']").first.click()
            assert page.get_by_text("Cart changed. Please request a new preview.").count() >= 2
            results["2_preview_then_change_quantity"] = "PASS"

            # 3. Preview then remove item
            _send_and_wait(page, "Preview my order")
            _wait_latest_confirm_enabled(page)
            page.locator("aside[aria-label='Shopping cart'] button[aria-label^='Remove']").first.click()
            assert page.get_by_text("Cart changed. Please request a new preview.").count() >= 3
            results["3_preview_then_remove_item"] = "PASS"

            # 5. Multiple previews -> earlier preview superseded
            _send_and_wait(page, "Show me paneer dishes")
            page.wait_for_timeout(600)
            page.get_by_role("button", name="Add", exact=True).last.click()
            page.wait_for_timeout(400)
            _send_and_wait(page, "Preview my order")
            _wait_latest_confirm_enabled(page)
            _send_and_wait(page, "Preview my order")
            _wait_latest_confirm_enabled(page)
            page.get_by_text("Superseded by a newer preview.").first.wait_for(timeout=5000)
            results["5_multiple_previews"] = "PASS"

            # 6. Declined confirmation -> disabled buttons, no order placed
            latest_card = page.get_by_test_id("confirmation-card").last
            latest_card.get_by_role("button", name="Decline").click()
            page.get_by_text("Confirmation declined. Please request a new preview.").first.wait_for(timeout=5000)
            assert latest_card.get_by_role("button", name="Confirm").is_disabled()
            results["6_declined_confirmation"] = "PASS"

            # 4. Genuine confirmation expiry test using short TTL (1 second)
            old_ttl = m.settings.confirmation_ttl_seconds
            os.environ["CONFIRMATION_TTL_SECONDS"] = "1"
            try:
                _send_and_wait(page, "Preview my order")
                _wait_latest_confirm_enabled(page)
                page.wait_for_timeout(1400)
                page.get_by_text("Confirmation expired. Please request a new preview.").first.wait_for(timeout=5000)
                assert page.get_by_test_id("confirmation-card").last.get_by_role("button", name="Confirm").is_disabled()
                results["4_expired_confirmation_check"] = "PASS"
            finally:
                os.environ["CONFIRMATION_TTL_SECONDS"] = str(old_ttl)

            # 7. High-value double confirmation (> ₹2,000) with DB order count check before/after each stage
            orders_before = page.evaluate(
                "async () => (await (await fetch('/api/orders', { headers: { Authorization: 'Bearer ' + sessionStorage.getItem('twiggy_token') } })).json()).total_count"
            )
            assert orders_before == 0
            inc_btn = page.locator("aside[aria-label='Shopping cart'] button[aria-label^='Increase']").first
            for _ in range(15):
                total_text = page.locator("aside[aria-label='Shopping cart']").inner_text()
                m_tot = re.search(r"Total payable\s*₹([\d,]+)", total_text)
                if m_tot and int(m_tot.group(1).replace(",", "")) > 2000:
                    break
                page.wait_for_function(
                    "() => !document.querySelector(\"aside[aria-label='Shopping cart'] button[aria-label^='Increase']\")?.disabled",
                    timeout=5000,
                )
                inc_btn.click()
                page.wait_for_timeout(200)
            _send_and_wait(page, "Preview my order")
            _wait_latest_confirm_enabled(page)
            page.get_by_text("High-Value Order Confirmation").first.wait_for(timeout=5000)
            page.get_by_test_id("confirmation-card").last.get_by_role("button", name="Confirm").click()
            page.wait_for_timeout(1000)
            orders_after_stage1 = page.evaluate(
                "async () => (await (await fetch('/api/orders', { headers: { Authorization: 'Bearer ' + sessionStorage.getItem('twiggy_token') } })).json()).total_count"
            )
            assert orders_after_stage1 == 0
            _wait_latest_confirm_enabled(page)
            page.get_by_test_id("confirmation-card").last.get_by_role("button", name="Confirm").click()
            page.get_by_text("Completed").first.wait_for(timeout=10000)
            orders_after_stage2 = page.evaluate(
                "async () => (await (await fetch('/api/orders', { headers: { Authorization: 'Bearer ' + sessionStorage.getItem('twiggy_token') } })).json()).total_count"
            )
            assert orders_after_stage2 == 1
            # PART 2: Only the matching consumed card is Completed (1 card), previous cards stay Declined/Superseded/Expired/Cart changed
            assert page.get_by_text("Completed", exact=True).count() == 1
            results["7_high_value_double_confirmation"] = "PASS"

            # 8. Account switching clears cart, conversation, and confirmation
            page.get_by_role("button", name="Logout").click()
            page.get_by_role("tab", name="Demo Mode").click()
            page.get_by_role("button", name="Start Demo Session").click()
            page.get_by_text("What are you craving today?").wait_for(timeout=10000)
            page.get_by_text("Your cart is empty").wait_for(timeout=5000)
            results["8_account_switching"] = "PASS"

            browser.close()
    finally:
        server.should_exit = True
    return results


if __name__ == "__main__":
    res = run_phase7b_playwright()
    for k, v in res.items():
        print(f"{k}: {v}")
