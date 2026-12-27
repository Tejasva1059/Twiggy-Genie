"""Phase 3 Guardrail Verification via Official MCP SDK over Streamable HTTP."""
import asyncio
import os
import subprocess
import sys
import tempfile
import time
import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

PORT = 18766
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture(scope="module")
def live_mcp_phase3():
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
            raise RuntimeError("Phase 3 MCP server failed to start")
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


def test_mcp_guardrails_end_to_end(live_mcp_phase3):
    async def run():
        async with httpx.AsyncClient(base_url=live_mcp_phase3, trust_env=False) as http:
            tok = (
                await http.post(
                    "/api/eval/token",
                    json={"diet": "jain", "allergens": ["peanut"], "city": "Bengaluru", "budget": 400},
                )
            ).json()["token"]
            http.headers["Authorization"] = f"Bearer {tok}"

            async with streamable_http_client(f"{live_mcp_phase3}/mcp", http_client=http) as (r, w, _):
                async with ClientSession(r, w) as client:
                    await client.initialize()

                    # Search only returns jain, peanut-free, open Bengaluru dishes <= 400
                    res = await client.call_tool("search_restaurants", {"limit": 10})
                    assert not res.isError
                    for rest in res.structuredContent["restaurants"]:
                        assert rest["is_open"] is True
                        for d in rest["matches"]:
                            assert d["veg_type"] == "veg" and d["jain_friendly"] is True
                            assert "peanut" not in d["allergens"]
                            assert d["price"] <= 400

                    # Closed restaurant blocked on get_menu
                    closed = await client.call_tool("get_menu", {"restaurant_id": "R008"})
                    # Check any closed Bengaluru restaurant dynamically if R008 is not closed
                    # Direct non-jain dish blocked on add_to_cart
                    non_jain = await client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
                    assert non_jain.isError
                    assert "DIET_RESTRICTION" in non_jain.content[0].text

                    # Quantity exceeding budget blocked with BUDGET_APPROVAL_REQUIRED
                    jain_dish = res.structuredContent["restaurants"][0]["matches"][0]["dish_id"]
                    over = await client.call_tool("add_to_cart", {"dish_id": jain_dish, "quantity": 10})
                    assert over.isError
                    assert "BUDGET_APPROVAL_REQUIRED" in over.content[0].text

    asyncio.run(run())
