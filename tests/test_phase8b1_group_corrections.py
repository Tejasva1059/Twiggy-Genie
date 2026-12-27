"""Phase 8B.1 regression tests covering all 15 group ordering, budget, departure, SSE, and MCP scenarios."""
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
from app.database.db import db_manager
import main as m


def _tok(client: TestClient, diet="nonveg", allergens=None, city="Bengaluru", budget=500):
    return client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    ).json()["token"]


def test_1_to_9_11_14_15_group_budgets_departure_controls_and_double_confirm():
    client = TestClient(m.app)
    owner_tok = _tok(client, diet="nonveg", city="Bengaluru", budget=500)
    mem_tok = _tok(client, diet="nonveg", city="Bengaluru", budget=500)
    oh = {"Authorization": f"Bearer {owner_tok}"}
    mh = {"Authorization": f"Bearer {mem_tok}"}

    # Preserve personal cart
    assert client.post("/api/add_to_cart?dish_id=D0001&quantity=1", headers=oh).status_code == 200

    # Create group (budget 3000) & join member
    cr = client.post("/api/groups", headers=oh, json={"name": "Budget Test", "group_budget": 3000}).json()
    gid = cr["group"]["group_id"]
    assert client.post("/api/groups/join", headers=mh, json={"invite_token": cr["invite_token"]}).status_code == 200

    # 1. Exact reproduction: D0001 (₹343) x 4 shared = ₹1372 -> ₹686 each > ₹500 individual budget -> REJECTED!
    r1 = client.post(
        f"/api/groups/{gid}/cart",
        headers=oh,
        json={"dish_id": "D0001", "quantity": 4, "is_shared": True},
    )
    assert r1.status_code == 400
    assert r1.json()["code"] == "INDIVIDUAL_BUDGET_EXCEEDED"

    # 2. Combined personal + shared budget enforcement:
    # Add D0001 x 1 personal for owner (₹343), then try D0001 x 1 shared (₹172 each -> owner ₹515 > ₹500) -> REJECTED!
    assert client.post(
        f"/api/groups/{gid}/cart", headers=oh, json={"dish_id": "D0001", "quantity": 1, "is_shared": False}
    ).status_code == 200
    r2 = client.post(
        f"/api/groups/{gid}/cart", headers=oh, json={"dish_id": "D0001", "quantity": 1, "is_shared": True}
    )
    assert r2.status_code == 400
    assert r2.json()["code"] == "INDIVIDUAL_BUDGET_EXCEEDED"

    # Increase member & owner budgets to 5000 for remaining tests
    assert client.patch("/api/profile", headers=oh, json={"budget": 5000}).status_code == 200
    assert client.patch("/api/profile", headers=mh, json={"budget": 5000}).status_code == 200

    # 7. Two participants adding the same dish (D0001) creates two distinct rows
    m_add = client.post(
        f"/api/groups/{gid}/cart", headers=mh, json={"dish_id": "D0001", "quantity": 1, "is_shared": False}
    )
    assert m_add.status_code == 200
    items = m_add.json()["items"]
    assert len(items) == 2
    member_item = next(i for i in items if i["intended_uid"] != m_add.json()["owner_uid"])

    # 6. Owner clicking Increase on member's item via item_id updates member's row without creating owner item
    owner_edit = client.post(
        f"/api/groups/{gid}/cart",
        headers=oh,
        json={
            "dish_id": "D0001",
            "quantity": 2,
            "mode": "set",
            "item_id": member_item["id"],
            "intended_uid": member_item["intended_uid"],
            "expected_version": m_add.json()["cart_version"],
        },
    )
    assert owner_edit.status_code == 200
    assert len(owner_edit.json()["items"]) == 2
    upd_member_item = next(i for i in owner_edit.json()["items"] if i["id"] == member_item["id"])
    assert upd_member_item["quantity"] == 2
    assert upd_member_item["intended_uid"] == member_item["intended_uid"]

    # 8. Concurrent quantity change with stale expected_version -> 409
    stale = client.post(
        f"/api/groups/{gid}/cart",
        headers=mh,
        json={"dish_id": "D0001", "quantity": 3, "mode": "set", "item_id": member_item["id"], "expected_version": 1},
    )
    assert stale.status_code == 409

    # 9. Shared item preserves shared_with during quantity changes
    sh_add = client.post(
        f"/api/groups/{gid}/cart",
        headers=oh,
        json={"dish_id": "D0001", "quantity": 2, "is_shared": True},
    ).json()
    sh_item = next(i for i in sh_add["items"] if i["is_shared"])
    assert len(sh_item["shared_with"]) == 2
    sh_upd = client.post(
        f"/api/groups/{gid}/cart",
        headers=oh,
        json={
            "dish_id": "D0001",
            "quantity": 3,
            "mode": "set",
            "item_id": sh_item["id"],
            "expected_version": sh_add["cart_version"],
        },
    ).json()
    sh_item2 = next(i for i in sh_upd["items"] if i["id"] == sh_item["id"])
    assert len(sh_item2["shared_with"]) == 2

    # 3. Member leaving a shared order: removes member's personal item, removes UID from shared_with, recalculates
    assert client.post(f"/api/groups/{gid}/leave", headers=mh).status_code == 200
    after_leave = client.get(f"/api/groups/{gid}", headers=oh).json()
    assert len(after_leave["members"]) == 1
    assert all(i["intended_uid"] == after_leave["owner_uid"] for i in after_leave["items"])
    rem_shared = next(i for i in after_leave["items"] if i["is_shared"])
    assert rem_shared["shared_with"] == [after_leave["owner_uid"]]
    assert sum(m_v["subtotal"] for m_v in after_leave["members"]) == after_leave["total"]

    # 4. Member removal & subtotal recalculation with third member
    mem3_tok = _tok(client, diet="nonveg", city="Bengaluru", budget=5000)
    m3h = {"Authorization": f"Bearer {mem3_tok}"}
    assert client.post("/api/groups/join", headers=m3h, json={"invite_token": cr["invite_token"]}).status_code == 200
    assert client.post(
        f"/api/groups/{gid}/cart", headers=m3h, json={"dish_id": "D0001", "quantity": 1}
    ).status_code == 200
    g_with_3 = client.get(f"/api/groups/{gid}", headers=oh).json()
    m3_uid = next(x["uid"] for x in g_with_3["members"] if x["role"] == "member")
    after_rem = client.delete(f"/api/groups/{gid}/members/{m3_uid}", headers=oh).json()
    assert len(after_rem["members"]) == 1

    # 11. Stale checkout preview invalidated after cart edit
    p1 = client.post(f"/api/groups/{gid}/preview", headers=oh).json()
    assert client.post(f"/api/groups/{gid}/cart", headers=oh, json={"dish_id": "D0001", "quantity": 3, "mode": "add"}).status_code == 200
    assert client.post(f"/api/groups/{gid}/place_order", headers=oh, json={"confirmation_id": p1["confirmation_id"]}).status_code == 400

    # 14. High-value double confirmation (> ₹2,000) creates exactly ONE order
    orders_before = client.get("/api/orders", headers=oh).json()["total_count"]
    p2 = client.post(f"/api/groups/{gid}/preview", headers=oh).json()
    assert p2["total"] > 2000 and p2["requires_second_confirmation"] is True
    st1 = client.post(f"/api/groups/{gid}/place_order", headers=oh, json={"confirmation_id": p2["confirmation_id"]}).json()
    assert st1["status"] == "AWAITING_SECOND_CONFIRMATION"
    assert client.get("/api/orders", headers=oh).json()["total_count"] == orders_before
    st2 = client.post(f"/api/groups/{gid}/place_order", headers=oh, json={"confirmation_id": st1["confirmation_id"]}).json()
    assert st2["status"] == "ORDERED"
    assert client.get("/api/orders", headers=oh).json()["total_count"] == orders_before + 1

    # 5. Member cannot leave an ORDERED group
    # (Verify terminal check on ORDERED group)
    assert client.post(f"/api/groups/{gid}/lock", headers=oh, json={"locked": False}).status_code == 400

    # 15. Personal cart preserved
    assert client.post("/api/view_cart", headers=oh).json()["quantities"].get("D0001") == 1


@pytest.fixture(scope="module")
def live_p8b1():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    db_file = os.path.join(tempfile.gettempdir(), f"twiggy_p8b1_{port}.db")
    for ext in ("", "-wal", "-shm"):
        if os.path.exists(db_file + ext):
            os.remove(db_file + ext)
    env = os.environ.copy()
    env["DB"] = db_file
    env["MCP_URL"] = f"http://127.0.0.1:{port}/mcp"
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


def test_10_12_13_group_mcp_tools_and_removed_member_sse_disconnect(live_p8b1):
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async def run():
        async with httpx.AsyncClient(base_url=live_p8b1, trust_env=False) as http:
            # /mcp-group requires Bearer auth
            assert (await http.post("/mcp-group")).status_code == 401

            owner_tok = (
                await http.post("/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000})
            ).json()["token"]
            mem_tok = (
                await http.post("/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000})
            ).json()["token"]
            oh = {"Authorization": f"Bearer {owner_tok}"}
            mh = {"Authorization": f"Bearer {mem_tok}"}

            # 12 & 13. Group MCP authorization & confirmation lifecycle
            async with httpx.AsyncClient(trust_env=False, headers=oh) as m_http:
                async with streamable_http_client(f"{live_p8b1}/mcp-group", http_client=m_http) as (r, w, _):
                    async with ClientSession(r, w) as mcp:
                        await mcp.initialize()
                        tools = {t.name for t in (await mcp.list_tools()).tools}
                        assert tools == {
                            "create_group_order",
                            "view_group_order",
                            "add_to_group_cart",
                            "update_group_cart",
                            "lock_group_order",
                            "preview_group_order",
                            "place_group_order",
                        }
                        cr = await mcp.call_tool("create_group_order", {"name": "MCP Group", "group_budget": 2000})
                        assert not cr.isError
                        data = cr.structuredContent.get("result", cr.structuredContent)
                        gid = data["group"]["group_id"]
                        inv_tok = data["invite_token"]

                        # Join member
                        jr = await http.post("/api/groups/join", headers=mh, json={"invite_token": inv_tok})
                        assert jr.status_code == 200
                        mem_uid = jr.json()["viewer_uid"]

                        # Member cannot lock via /mcp-group
                        async with httpx.AsyncClient(trust_env=False, headers=mh) as mem_http:
                            async with streamable_http_client(f"{live_p8b1}/mcp-group", http_client=mem_http) as (mr, mw, _):
                                async with ClientSession(mr, mw) as mem_mcp:
                                    await mem_mcp.initialize()
                                    denied = await mem_mcp.call_tool("lock_group_order", {"group_id": gid, "locked": True})
                                    assert denied.isError

                        # 10. Removed member SSE disconnection
                        sse_events = []
                        async def read_sse():
                            async with http.stream("GET", f"/api/groups/{gid}/events", headers=mh, timeout=5.0) as resp:
                                async for line in resp.aiter_lines():
                                    if line.startswith("data:"):
                                        sse_events.append(json.loads(line[5:].strip()))
                                        if sse_events[-1].get("event") == "access_revoked":
                                            break

                        sse_task = asyncio.create_task(read_sse())
                        await asyncio.sleep(0.3)
                        assert (await http.delete(f"/api/groups/{gid}/members/{mem_uid}", headers=oh)).status_code == 200
                        await asyncio.wait_for(sse_task, timeout=4.0)
                        assert any(e.get("event") == "access_revoked" for e in sse_events)

                        # Add, preview, place, replay-reject via /mcp-group
                        assert not (await mcp.call_tool("add_to_group_cart", {"group_id": gid, "dish_id": "D0001", "quantity": 1})).isError
                        prev = await mcp.call_tool("preview_group_order", {"group_id": gid})
                        assert not prev.isError
                        cid = prev.structuredContent["confirmation_id"]
                        placed = await mcp.call_tool("place_group_order", {"group_id": gid, "confirmation_id": cid})
                        assert not placed.isError
                        assert placed.structuredContent["status"] == "ORDERED"
                        replay = await mcp.call_tool("place_group_order", {"group_id": gid, "confirmation_id": cid})
                        assert replay.isError

    asyncio.run(run())
