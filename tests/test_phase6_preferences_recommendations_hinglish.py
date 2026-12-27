"""Phase 6 Multi-Item MCP, Preferences, Time-Based Recommendations, and Hinglish Safety Tests."""
import asyncio
import datetime
import os
import subprocess
import sys
import tempfile
import time
from zoneinfo import ZoneInfo
import httpx
import pytest
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

os.environ["DB"] = ":memory:"
import main as m
from app.ai.safety import classify_confirmation_turn, detect_language
from app.services.recommendations import get_ist_meal_period, rank_eligible_dishes

PORT = 18773
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture(scope="module")
def live_mcp_phase6():
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    env = os.environ.copy()
    env["DB"] = db_path
    env["MCP_URL"] = f"{BASE}/mcp"
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(PORT)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(40):
            try:
                if httpx.get(f"{BASE}/health", timeout=1.0, trust_env=False).status_code == 200:
                    break
            except Exception:
                time.sleep(0.25)
        else:
            raise RuntimeError("Phase 6 MCP server failed to start")
        yield BASE
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        for suffix in ("", "-wal", "-shm"):
            p = db_path + suffix
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass


def test_hinglish_detection_and_negation_safety():
    assert detect_language("Kuch spicy dikhao.") == "hinglish"
    assert detect_language("मुझे बिना मूंगफली वाला खाना चाहिए।") == "hi"
    assert detect_language("Order spicy paneer") == "en"

    assert classify_confirmation_turn("Abhi order mat karna.") == "NO"
    assert classify_confirmation_turn("Do not add paneer") == "NO"
    assert classify_confirmation_turn("Haan, lekin quantity badal do") == "OTHER"
    assert classify_confirmation_turn("Haan kar do") == "YES"


def test_preferences_and_ist_recommendations():
    client = TestClient(m.app)
    h1 = {"Authorization": f"Bearer {client.post('/api/eval/token', json={'diet':'veg','allergens':[],'city':'Bengaluru','budget':500}).json()['token']}"}
    h2 = {"Authorization": f"Bearer {client.post('/api/eval/token', json={'diet':'veg','allergens':[],'city':'Bengaluru','budget':500}).json()['token']}"}

    upd = client.patch("/api/preferences", headers=h1, json={"favourite_cuisines": ["South Indian"], "preferred_language": "hinglish"})
    assert upd.status_code == 200
    assert upd.json()["favourite_cuisines"] == ["South Indian"]
    # Cross-user isolation
    assert client.get("/api/preferences", headers=h2).json()["favourite_cuisines"] == []
    # Clear preferences
    assert client.delete("/api/preferences", headers=h1).json()["cleared"] is True
    assert client.get("/api/preferences", headers=h1).json()["favourite_cuisines"] == []

    from app.services.recommendations import _IST as ist
    assert get_ist_meal_period(datetime.datetime(2026, 12, 27, 8, 30, tzinfo=ist)) == "breakfast"
    assert get_ist_meal_period(datetime.datetime(2026, 12, 27, 13, 0, tzinfo=ist)) == "lunch"
    assert get_ist_meal_period(datetime.datetime(2026, 12, 27, 17, 0, tzinfo=ist)) == "evening_snacks"
    assert get_ist_meal_period(datetime.datetime(2026, 12, 27, 21, 0, tzinfo=ist)) == "dinner"
    assert get_ist_meal_period(datetime.datetime(2026, 12, 27, 1, 0, tzinfo=ist)) == "late_night"

    veg_dishes = [d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.veg_type == "veg"][:5]
    ranked = rank_eligible_dishes(veg_dishes, m.Profile(diet="veg", allergens=[], city="Bengaluru", budget=500), category="budget_friendly")
    assert ranked[0][0].price <= ranked[1][0].price
    assert "Recommended because" in ranked[0][1]


def test_mcp_multi_item_atomic_cart_and_order_history(live_mcp_phase6):
    async def run():
        async with httpx.AsyncClient(base_url=live_mcp_phase6, trust_env=False) as http:
            tok = (
                await http.post(
                    "/api/eval/token",
                    json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000},
                )
            ).json()["token"]
            http.headers["Authorization"] = f"Bearer {tok}"

            async with streamable_http_client(f"{live_mcp_phase6}/mcp", http_client=http) as (r, w, _):
                async with ClientSession(r, w) as client:
                    await client.initialize()
                    # Get two dishes from R001 and one from another restaurant
                    menu1 = await client.call_tool("get_menu", {"restaurant_id": "R001"})
                    d1 = menu1.structuredContent["dishes"][0]["dish_id"]
                    d2 = menu1.structuredContent["dishes"][1]["dish_id"]
                    other = await client.call_tool("search_restaurants", {"limit": 5})
                    other_did = next(
                        r["matches"][0]["dish_id"]
                        for r in other.structuredContent["restaurants"]
                        if r["restaurant_id"] != "R001"
                    )

                    # Atomic multi-item add from same restaurant succeeds
                    ok = await client.call_tool(
                        "add_to_cart",
                        {"items": [{"dish_id": d1, "quantity": 1}, {"dish_id": d2, "quantity": 2}]},
                    )
                    assert not ok.isError
                    assert ok.structuredContent["quantities"] == {d1: 1, d2: 2}

                    # Cross-restaurant multi-item fails atomically without mutating cart
                    bad = await client.call_tool(
                        "add_to_cart",
                        {"items": [{"dish_id": other_did, "quantity": 1}]},
                    )
                    assert bad.isError
                    vc = await client.call_tool("view_cart", {"include_history": True})
                    assert vc.structuredContent["quantities"] == {d1: 1, d2: 2}

                    # Place order, then verify include_history returns it
                    prev = await client.call_tool("preview_order", {})
                    cid = prev.structuredContent["confirmation_id"]
                    await client.call_tool("place_order", {"confirmation_id": cid})
                    vc_hist = await client.call_tool("view_cart", {"include_history": True})
                    assert len(vc_hist.structuredContent["recent_orders"]) == 1

    asyncio.run(run())
