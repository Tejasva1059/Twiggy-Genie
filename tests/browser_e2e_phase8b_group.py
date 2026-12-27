"""Phase 8B Playwright multi-user group ordering tests and desktop/mobile screenshots."""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_TMP_DIR = tempfile.mkdtemp(prefix="twiggy_p8b_e2e_")
os.environ["DB"] = os.path.join(_TMP_DIR, "e2e8b.db")
os.environ["LLM_ENABLED"] = "false"

import httpx
import uvicorn
from playwright.sync_api import sync_playwright
import main as m

BASE_URL = "http://127.0.0.1:18768"
SHOT_DIR = Path("screenshots")
SHOT_DIR.mkdir(exist_ok=True)


def _start_server():
    config = uvicorn.Config(m.app, host="127.0.0.1", port=18768, log_level="warning")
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


def run_group_playwright() -> dict[str, str]:
    server = _start_server()
    results: dict[str, str] = {}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True)

            # Context 1: Group Owner
            ctx_owner = browser.new_context(viewport={"width": 1440, "height": 900})
            p_owner = ctx_owner.new_page()
            p_owner.goto(BASE_URL, wait_until="networkidle")
            p_owner.get_by_role("tab", name="Demo Mode").click()
            p_owner.fill("#auth-budget", "5000")
            p_owner.get_by_role("button", name="Start Demo Session").click()
            p_owner.get_by_text("What are you craving today?").wait_for(timeout=10000)

            p_owner.get_by_role("button", name="Group Order").click()
            p_owner.get_by_role("button", name="Create Group Order", exact=True).click()
            p_owner.get_by_text("Participants (1)").wait_for(timeout=10000)
            invite_url = p_owner.locator("div[role='dialog'] code").first.inner_text().strip()
            assert "join_group=" in invite_url
            assert "Bearer" not in invite_url
            p_owner.screenshot(path=str(SHOT_DIR / "13_group_order_desktop.png"))
            results["group_create_and_invite_link"] = "PASS"

            # Context 2: Second User joins via invite URL
            ctx_mem = browser.new_context(viewport={"width": 1440, "height": 900})
            p_mem = ctx_mem.new_page()
            p_mem.goto(invite_url, wait_until="networkidle")
            p_mem.get_by_role("tab", name="Demo Mode").click()
            p_mem.fill("#auth-budget", "5000")
            p_mem.get_by_role("button", name="Start Demo Session").click()
            p_mem.get_by_text("Participants (2)").wait_for(timeout=10000)
            p_mem.get_by_text("Leave Group").wait_for(timeout=5000)
            results["second_user_join_group"] = "PASS"

            # Member adds D0001 via API, then owner clicks Increase on member's row in UI without creating owner item
            mem_tok = p_mem.evaluate("() => sessionStorage.getItem('twiggy_token')")
            gid = p_owner.evaluate("async () => (await (await fetch('/api/groups', { headers: { Authorization: 'Bearer ' + sessionStorage.getItem('twiggy_token') } })).json())[0].group_id")
            p_mem.evaluate(
                f"async () => await fetch('/api/groups/{gid}/cart', {{ method: 'POST', headers: {{ 'Content-Type': 'application/json', Authorization: 'Bearer ' + sessionStorage.getItem('twiggy_token') }}, body: JSON.stringify({{ dish_id: 'D0001', quantity: 1, mode: 'add' }}) }})"
            )
            p_owner.wait_for_timeout(800)
            # Trigger refresh/increase on member's item
            p_owner.locator("div[role='dialog'] button[aria-label^='Increase']").first.wait_for(timeout=8000)
            p_owner.locator("div[role='dialog'] button[aria-label^='Increase']").first.click()
            p_owner.wait_for_timeout(600)
            grp_state = p_owner.evaluate(
                f"async () => (await fetch('/api/groups/{gid}', {{ headers: {{ Authorization: 'Bearer ' + sessionStorage.getItem('twiggy_token') }} }})).json()"
            )
            assert len(grp_state["items"]) == 1
            assert grp_state["items"][0]["quantity"] == 2
            assert grp_state["items"][0]["intended_uid"] != grp_state["owner_uid"]
            results["owner_controls_preserve_member_row"] = "PASS"

            # Owner previews group order, then cart changes -> stale preview invalidated automatically
            p_owner.get_by_role("button", name="Preview Group Order").click()
            p_owner.get_by_role("button", name="Confirm Group Order").wait_for(timeout=5000)
            p_owner.locator("div[role='dialog'] button[aria-label^='Increase']").first.click()
            p_owner.get_by_role("button", name="Preview Group Order").wait_for(timeout=5000)
            results["stale_preview_invalidated_in_ui"] = "PASS"

            # Mobile responsive check on Group Order dialog (390x844)
            p_owner.set_viewport_size({"width": 390, "height": 844})
            p_owner.wait_for_timeout(400)
            overflow = p_owner.evaluate(
                "() => document.documentElement.scrollWidth > document.documentElement.clientWidth"
            )
            assert not overflow, "Horizontal overflow on Group Order mobile view"
            p_owner.screenshot(path=str(SHOT_DIR / "14_group_order_mobile.png"))
            results["group_order_mobile_390px"] = "PASS"

            ctx_mem.close()
            ctx_owner.close()
            browser.close()
    finally:
        server.should_exit = True
    return results


if __name__ == "__main__":
    res = run_group_playwright()
    for k, v in res.items():
        print(f"{k}: {v}")
