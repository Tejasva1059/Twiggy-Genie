"""Phase 8C regression tests: group join invalidation, group chat intelligence, and live order SSE tracking."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import httpx
import pytest
from fastapi.testclient import TestClient
from app.services.auth import authenticate_bearer
from app.services.group_orders import handle_group_chat_command
import main as m


def _tok(client: TestClient, diet="nonveg", allergens=None, city="Bengaluru", budget=5000):
    return client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    ).json()["token"]


def test_1_2_3_membership_join_invalidates_stage1_stage2_and_duplicate_idempotent():
    client = TestClient(m.app)
    owner_tok = _tok(client, budget=5000)
    mem2_tok = _tok(client, budget=5000)
    mem3_tok = _tok(client, budget=5000)
    oh = {"Authorization": f"Bearer {owner_tok}"}
    m2h = {"Authorization": f"Bearer {mem2_tok}"}
    m3h = {"Authorization": f"Bearer {mem3_tok}"}

    cr = client.post("/api/groups", headers=oh, json={"name": "Join Safety", "group_budget": 10000}).json()
    gid = cr["group"]["group_id"]
    inv = cr["invite_token"]

    # Add D0001 x 1 -> Stage 1 preview -> mem2 joins -> old confirmation_id must be invalidated!
    assert client.post(f"/api/groups/{gid}/cart", headers=oh, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
    prev1 = client.post(f"/api/groups/{gid}/preview", headers=oh).json()
    v_before = client.get(f"/api/groups/{gid}", headers=oh).json()["cart_version"]

    # Genuinely new member joins -> increments cart_version & invalidates prev1
    j2 = client.post("/api/groups/join", headers=m2h, json={"invite_token": inv})
    assert j2.status_code == 200
    assert j2.json()["cart_version"] == v_before + 1
    assert client.post(
        f"/api/groups/{gid}/place_order", headers=oh, json={"confirmation_id": prev1["confirmation_id"]}
    ).status_code == 400

    # Duplicate join is idempotent: does NOT increment cart_version or invalidate a fresh preview
    prev_dup = client.post(f"/api/groups/{gid}/preview", headers=oh).json()
    v_dup = client.get(f"/api/groups/{gid}", headers=oh).json()["cart_version"]
    j2_dup = client.post("/api/groups/join", headers=m2h, json={"invite_token": inv})
    assert j2_dup.status_code == 200
    assert j2_dup.json()["cart_version"] == v_dup

    # High-value Stage 2 confirmation (> ₹2,000) invalidated when mem3 joins
    assert client.post(
        f"/api/groups/{gid}/cart", headers=oh, json={"dish_id": "D0001", "quantity": 7, "mode": "set"}
    ).status_code == 200
    prev_hv = client.post(f"/api/groups/{gid}/preview", headers=oh).json()
    assert prev_hv["requires_second_confirmation"] is True
    st1 = client.post(
        f"/api/groups/{gid}/place_order", headers=oh, json={"confirmation_id": prev_hv["confirmation_id"]}
    ).json()
    assert st1["status"] == "AWAITING_SECOND_CONFIRMATION"

    # mem3 joins -> Stage 2 confirmation invalidated!
    assert client.post("/api/groups/join", headers=m3h, json={"invite_token": inv}).status_code == 200
    assert client.post(
        f"/api/groups/{gid}/place_order", headers=oh, json={"confirmation_id": st1["confirmation_id"]}
    ).status_code == 400


def test_4_5_6_group_chat_negation_ambiguity_and_price_vs_quantity():
    client = TestClient(m.app)
    owner_tok = _tok(client, diet="veg", budget=5000)
    oh = {"Authorization": f"Bearer {owner_tok}"}
    owner_uid = authenticate_bearer(owner_tok)

    cr = client.post("/api/groups", headers=oh, json={"name": "Lunch Crew", "group_budget": 2000}).json()
    gid = cr["group"]["group_id"]
    state: dict = {"active_group_id": gid}

    # 4. Negative group commands cause NO mutation
    r_neg1 = handle_group_chat_command(owner_uid, "Don't add dosa to my group cart", state)
    assert "not modify" in r_neg1.lower() or "will not" in r_neg1.lower()
    assert client.get(f"/api/groups/{gid}", headers=oh).json()["items"] == []

    r_neg2 = handle_group_chat_command(owner_uid, "Don't lock the group cart", state)
    assert "open" in r_neg2.lower()
    assert client.get(f"/api/groups/{gid}", headers=oh).json()["status"] == "OPEN"

    # 5. Ambiguous add asks one clarifying question without picking first catalogue dish
    r_amb = handle_group_chat_command(owner_uid, "Add to my group cart", state)
    assert "which dish" in r_amb.lower()
    assert client.get(f"/api/groups/{gid}", headers=oh).json()["items"] == []

    # Multiple active groups without active_group_id asks clarification
    cr2 = client.post("/api/groups", headers=oh, json={"name": "Dinner Crew", "group_budget": 2000}).json()
    r_multi = handle_group_chat_command(owner_uid, "Add dosa to my group order", {})
    assert "multiple active group" in r_multi.lower()

    # 6. Budget value ("under ₹200" / "under ₹300") is NOT interpreted as quantity=200/300!
    r_none = handle_group_chat_command(owner_uid, "Add a dosa under ₹200 to my group order", state)
    assert "no eligible dish" in r_none.lower()
    assert client.get(f"/api/groups/{gid}", headers=oh).json()["items"] == []

    r_price = handle_group_chat_command(owner_uid, "Add a dosa under ₹300 to my group order", state)
    grp_after = client.get(f"/api/groups/{gid}", headers=oh).json()
    assert len(grp_after["items"]) == 1
    item = grp_after["items"][0]
    assert item["quantity"] == 1
    assert item["price"] <= 300
    assert "1 ×" in r_price


@pytest.fixture(scope="module")
def live_p8c():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    db_file = os.path.join(tempfile.gettempdir(), f"twiggy_p8c_{port}.db")
    for ext in ("", "-wal", "-shm"):
        if os.path.exists(db_file + ext):
            os.remove(db_file + ext)
    env = os.environ.copy()
    env["DB"] = db_file
    env["MCP_URL"] = f"http://127.0.0.1:{port}/mcp"
    env["ORDER_STAGE_SECONDS"] = "0.35"
    env["ORDER_SSE_HEARTBEAT_SECONDS"] = "1.0"
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    for _ in range(40):
        try:
            if httpx.get(f"{base_url}/health", timeout=1.0).status_code == 200:
                break
        except Exception:
            time.sleep(0.25)
    yield base_url
    proc.terminate()
    proc.wait(timeout=5)
    for ext in ("", "-wal", "-shm"):
        if os.path.exists(db_file + ext):
            try:
                os.remove(db_file + ext)
            except OSError:
                pass


def test_7_to_14_16_live_order_sse_lifecycle_privacy_and_group_tracking(live_p8c):
    async def run():
        async with httpx.AsyncClient(base_url=live_p8c, trust_env=False) as http:
            owner_tok = (
                await http.post("/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000})
            ).json()["token"]
            mem_tok = (
                await http.post("/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000})
            ).json()["token"]
            outsider_tok = (
                await http.post("/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000})
            ).json()["token"]

            oh = {"Authorization": f"Bearer {owner_tok}"}
            mh = {"Authorization": f"Bearer {mem_tok}"}
            xh = {"Authorization": f"Bearer {outsider_tok}"}

            # Set owner address to verify owner-only privacy
            await http.patch("/api/profile", headers=oh, json={"address": "Secret Owner Villa 42"})

            # Create group order, join member, add item, preview, place
            cr = (await http.post("/api/groups", headers=oh, json={"name": "Live Track", "group_budget": 2000})).json()
            gid = cr["group"]["group_id"]
            await http.post("/api/groups/join", headers=mh, json={"invite_token": cr["invite_token"]})
            await http.post(f"/api/groups/{gid}/cart", headers=oh, json={"dish_id": "D0001", "quantity": 1})
            prev = (await http.post(f"/api/groups/{gid}/preview", headers=oh)).json()
            placed = (
                await http.post(
                    f"/api/groups/{gid}/place_order", headers=oh, json={"confirmation_id": prev["confirmation_id"]}
                )
            ).json()
            oid = placed["order_id"]

            # 7. SSE authentication required
            assert (await http.get(f"/api/orders/{oid}/events")).status_code == 401

            # 8. Cross-user tracking rejected (403)
            assert (await http.get(f"/api/orders/{oid}/events", headers=xh)).status_code == 403
            assert (await http.get(f"/api/orders/{oid}", headers=xh)).status_code == 403

            # 13 & 14. Group participant can view/track order, but delivery_address is redacted & cancellable is False
            mem_order = (await http.get(f"/api/orders/{oid}", headers=mh)).json()
            assert mem_order["is_group_order"] is True
            assert mem_order["delivery_address"] is None
            assert mem_order["cancellable"] is False
            assert (await http.post(f"/api/cancel_order?order_id={oid}", headers=mh)).status_code == 403

            owner_order = (await http.get(f"/api/orders/{oid}", headers=oh)).json()
            assert owner_order["delivery_address"] == "Secret Owner Villa 42"

            # 9 & 16. Complete lifecycle via SSE with NO duplicate statuses
            statuses = []
            async with http.stream("GET", f"/api/orders/{oid}/events", headers=mh, timeout=10.0) as resp:
                assert resp.status_code == 200
                async for line in resp.aiter_lines():
                    if line.startswith("data:"):
                        ev = json.loads(line[5:].strip())
                        statuses.append(ev["status"])
                        assert ev["delivery_address"] is None
                        if ev["status"] == "DELIVERED":
                            break
            assert statuses == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]

            # 10. Order cancellation updates via SSE
            await http.post("/api/add_to_cart?dish_id=D0001&quantity=1", headers=oh)
            p_cid = (await http.post("/api/preview_order", headers=oh)).json()["confirmation_id"]
            p_ord = (await http.post("/api/place_order", headers=oh, json={"confirmation_id": p_cid})).json()
            p_oid = p_ord["order_id"]
            cancel_statuses = []

            async def watch_cancel():
                async with http.stream("GET", f"/api/orders/{p_oid}/events", headers=oh, timeout=5.0) as resp:
                    async for line in resp.aiter_lines():
                        if line.startswith("data:"):
                            ev = json.loads(line[5:].strip())
                            cancel_statuses.append(ev["status"])
                            if ev["status"] == "CANCELLED":
                                break

            t = asyncio.create_task(watch_cancel())
            await asyncio.sleep(0.1)
            assert (await http.post(f"/api/cancel_order?order_id={p_oid}", headers=oh)).status_code == 200
            await asyncio.wait_for(t, timeout=4.0)
            assert "CANCELLED" in cancel_statuses

    asyncio.run(run())
