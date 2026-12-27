"""Phase 4 Complete MCP Streamable HTTP Compatibility, Budget Scope, and Concurrency Tests."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

PORT = 18768
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture(scope="module")
def live_mcp_phase4():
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
            raise RuntimeError("Phase 4 MCP server failed to start")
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


def test_mcp_d0001_to_d0002_budget_scope_and_approval_flow(live_mcp_phase4):
    async def run():
        async with httpx.AsyncClient(base_url=live_mcp_phase4, trust_env=False) as http:
            # Budget 200 nonveg user so D0001 & D0002 are both diet-eligible
            tok = (
                await http.post(
                    "/api/eval/token",
                    json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 200},
                )
            ).json()["token"]
            tok2 = (
                await http.post(
                    "/api/eval/token",
                    json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 200},
                )
            ).json()["token"]
            http.headers["Authorization"] = f"Bearer {tok}"

            async with streamable_http_client(f"{live_mcp_phase4}/mcp", http_client=http) as (r, w, _):
                async with ClientSession(r, w) as client:
                    await client.initialize()

                    # Propose D0001 x 2 (total 686 > 200)
                    err_res = await client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2})
                    assert err_res.isError
                    raw_txt = err_res.content[0].text
                    err_data = json.loads(raw_txt[raw_txt.index("{"):])
                    assert err_data["code"] == "BUDGET_APPROVAL_REQUIRED"
                    assert err_data["proposed_final_total"] == 686
                    assert err_data["proposed_items"] == {"D0001": 2}
                    approval_id = err_data["budget_approval_id"]

                    # Approve via MCP add_to_cart(budget_approval_id=...)
                    approved = await client.call_tool(
                        "add_to_cart", {"budget_approval_id": approval_id}
                    )
                    assert not approved.isError
                    assert approved.structuredContent["quantities"] == {"D0001": 2}
                    assert approved.structuredContent["total"] == 686

                    # Replay of same approval_id is rejected
                    replay = await client.call_tool(
                        "add_to_cart", {"budget_approval_id": approval_id}
                    )
                    assert replay.isError

                    # Attempt to substitute/add DIFFERENT dish D0002 (x2 = 572 > 200) MUST BE REJECTED!
                    sub_err = await client.call_tool(
                        "add_to_cart",
                        {"dish_id": "D0002", "quantity": 2, "mode": "set", "replace_id": "D0001"},
                    )
                    assert sub_err.isError
                    sub_txt = sub_err.content[0].text
                    assert json.loads(sub_txt[sub_txt.index("{"):])["code"] == "BUDGET_APPROVAL_REQUIRED"

                    # Cart must still have D0001 x 2
                    vc = await client.call_tool("view_cart", {})
                    assert vc.structuredContent["quantities"] == {"D0001": 2}
                    assert vc.structuredContent["default_budget"] == 200

                    # Safe quantity reduction of approved item (2 -> 1) IS permitted
                    red = await client.call_tool(
                        "add_to_cart", {"dish_id": "D0001", "quantity": 1, "mode": "set"}
                    )
                    assert not red.isError
                    assert red.structuredContent["quantities"] == {"D0001": 1}

                    # Clear cart via MCP add_to_cart(clear=True)
                    clr = await client.call_tool("add_to_cart", {"clear": True})
                    assert not clr.isError
                    assert clr.structuredContent["items"] == []

            # Cross-user approval test
            http2 = httpx.AsyncClient(
                base_url=live_mcp_phase4,
                trust_env=False,
                headers={"Authorization": f"Bearer {tok2}"},
            )
            async with http2:
                async with streamable_http_client(f"{live_mcp_phase4}/mcp", http_client=http2) as (r, w, _):
                    async with ClientSession(r, w) as c2:
                        await c2.initialize()
                        cross = await c2.call_tool("add_to_cart", {"budget_approval_id": approval_id})
                        assert cross.isError

    asyncio.run(run())


def test_mcp_all_eight_tools_auth_constraints_and_concurrency(live_mcp_phase4):
    async def run():
        # Missing & malformed tokens rejected with 401
        async with httpx.AsyncClient(base_url=live_mcp_phase4, trust_env=False) as unauth:
            assert (await unauth.post("/mcp")).status_code == 401
            unauth.headers["Authorization"] = "Bearer invalid_token_123"
            assert (await unauth.post("/mcp")).status_code == 401

        async def user_flow(city: str):
            async with httpx.AsyncClient(base_url=live_mcp_phase4, trust_env=False) as http:
                tok = (
                    await http.post(
                        "/api/eval/token",
                        json={"diet": "nonveg", "allergens": [], "city": city, "budget": 1000},
                    )
                ).json()["token"]
                http.headers["Authorization"] = f"Bearer {tok}"

                async with streamable_http_client(f"{live_mcp_phase4}/mcp", http_client=http) as (r, w, _):
                    async with ClientSession(r, w) as client:
                        await client.initialize()
                        tools = {t.name for t in (await client.list_tools()).tools}
                        assert tools == {
                            "search_restaurants",
                            "get_menu",
                            "add_to_cart",
                            "view_cart",
                            "preview_order",
                            "place_order",
                            "track_order",
                            "cancel_order",
                        }

                        # Search with persistent constraints: veg + avoid peanut + max_order_total=350
                        s = await client.call_tool(
                            "search_restaurants",
                            {
                                "veg": True,
                                "avoid": "peanut",
                                "max_order_total": 350,
                                "persist_order_constraints": True,
                                "limit": 5,
                            },
                        )
                        assert not s.isError
                        dish = s.structuredContent["restaurants"][0]["matches"][0]
                        rid = dish["restaurant_id"]
                        did = dish["dish_id"]

                        m_res = await client.call_tool("get_menu", {"restaurant_id": rid})
                        assert not m_res.isError

                        added = await client.call_tool("add_to_cart", {"dish_id": did, "quantity": 1})
                        assert not added.isError

                        prev = await client.call_tool("preview_order", {})
                        assert not prev.isError
                        cid = prev.structuredContent["confirmation_id"]
                        assert prev.structuredContent["requires_confirmation"] is True

                        placed = await client.call_tool("place_order", {"confirmation_id": cid})
                        assert not placed.isError
                        placed_data = placed.structuredContent.get("result", placed.structuredContent)
                        oid = placed_data["order_id"]

                        trk = await client.call_tool("track_order", {"order_id": oid})
                        assert not trk.isError
                        assert trk.structuredContent["cancellable"] is True

                        cnl = await client.call_tool("cancel_order", {"order_id": oid})
                        assert not cnl.isError
                        assert cnl.structuredContent["status"] == "CANCELLED"

                        # Duplicate cancel rejected
                        cnl2 = await client.call_tool("cancel_order", {"order_id": oid})
                        assert cnl2.isError

        # Run 3 independent users concurrently
        await asyncio.gather(
            user_flow("Bengaluru"),
            user_flow("Mumbai"),
            user_flow("Chennai"),
        )

    asyncio.run(run())
