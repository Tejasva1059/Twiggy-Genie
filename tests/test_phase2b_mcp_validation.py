"""Phase 2B MCP Streamable HTTP Strict Input Validation Tests."""
import asyncio
import os
import subprocess
import sys
import time
import tempfile
import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

PORT = 18765
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture(scope="module")
def live_mcp_server():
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
                r = httpx.get(f"{BASE}/health", timeout=1.0, trust_env=False)
                if r.status_code == 200:
                    break
            except Exception:
                time.sleep(0.25)
        else:
            raise RuntimeError("Live MCP test server failed to start")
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


def test_mcp_strict_validation_over_streamable_http(live_mcp_server):
    async def run():
        async with httpx.AsyncClient(base_url=live_mcp_server, trust_env=False) as http:
            tok = (
                await http.post(
                    "/api/eval/token",
                    json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000},
                )
            ).json()["token"]
            http.headers["Authorization"] = f"Bearer {tok}"

            async with streamable_http_client(f"{live_mcp_server}/mcp", http_client=http) as (r, w, _):
                async with ClientSession(r, w) as client:
                    await client.initialize()

                    # Seed cart with 1 x D0001
                    ok_add = await client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
                    assert not ok_add.isError
                    assert ok_add.structuredContent["quantities"] == {"D0001": 1}

                    # Reject all invalid quantity types/values without mutating cart
                    invalid_quantities = [True, False, None, 1.5, -1, "2", "abc", [], {}]
                    for bad_q in invalid_quantities:
                        res = await client.call_tool(
                            "add_to_cart", {"dish_id": "D0001", "quantity": bad_q}
                        )
                        assert res.isError, f"Expected error for quantity={bad_q!r}"
                        cart = await client.call_tool("view_cart", {})
                        assert cart.structuredContent["quantities"] == {"D0001": 1}

                    # Invalid replacement preserves cart
                    bad_rep = await client.call_tool(
                        "add_to_cart", {"dish_id": "D0002", "quantity": 1, "replace_id": "D9999"}
                    )
                    assert bad_rep.isError
                    cart = await client.call_tool("view_cart", {})
                    assert cart.structuredContent["quantities"] == {"D0001": 1}

                    # Valid integer quantity acceptance
                    add2 = await client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2})
                    assert not add2.isError
                    assert add2.structuredContent["quantities"] == {"D0001": 3}

                    # Explicit zero-quantity removal via mode='set'
                    rem = await client.call_tool(
                        "add_to_cart", {"dish_id": "D0001", "quantity": 0, "mode": "set"}
                    )
                    assert not rem.isError
                    assert rem.structuredContent["items"] == []

                    # Invalid numeric/boolean search filters
                    bad_filters = [
                        {"max_price": True},
                        {"max_price": "300"},
                        {"max_price": 0},
                        {"min_rating": "4.0"},
                        {"min_rating": 6},
                        {"max_eta": 15.5},
                        {"min_spice": True},
                        {"min_spice": 4, "max_spice": 2},
                        {"veg": "true"},
                    ]
                    for args in bad_filters:
                        res = await client.call_tool("search_restaurants", args)
                        assert res.isError, f"Expected search_restaurants error for {args!r}"

    asyncio.run(run())
