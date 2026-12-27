"""Phase 3B Real MCP Streamable HTTP Tests: Temporary Allergen/Diet Persistence & Restart Survival."""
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

PORT = 18767
BASE = f"http://127.0.0.1:{PORT}"


def _start_server(db_path: str):
    env = os.environ.copy()
    env["DB"] = db_path
    env["MCP_URL"] = f"{BASE}/mcp"
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(PORT)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(40):
        try:
            if httpx.get(f"{BASE}/health", timeout=1.0, trust_env=False).status_code == 200:
                return proc
        except Exception:
            time.sleep(0.25)
    proc.terminate()
    raise RuntimeError("Phase 3B MCP server failed to start")


def test_mcp_temp_allergen_persistence_across_calls_and_restart():
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    proc = _start_server(db_path)
    try:
        async def step1():
            async with httpx.AsyncClient(base_url=BASE, trust_env=False) as http:
                tok = (
                    await http.post(
                        "/api/eval/token",
                        json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500},
                    )
                ).json()["token"]
                http.headers["Authorization"] = f"Bearer {tok}"

                async with streamable_http_client(f"{BASE}/mcp", http_client=http) as (r, w, _):
                    async with ClientSession(r, w) as client:
                        await client.initialize()
                        # Establish order-level peanut exclusion + veg diet via search_restaurants
                        s = await client.call_tool(
                            "search_restaurants",
                            {"avoid": "peanut", "veg": True, "persist_order_constraints": True},
                        )
                        assert not s.isError

                        # Direct add_to_cart of peanut dish D0010 must be blocked!
                        bad = await client.call_tool("add_to_cart", {"dish_id": "D0010", "quantity": 1})
                        assert bad.isError
                        assert "ALLERGEN_CONFLICT" in bad.content[0].text
                return tok

        token = asyncio.run(step1())
    finally:
        proc.terminate()
        proc.wait(timeout=5)

    # Restart server against the SAME SQLite DB -> temporary constraints must survive restart!
    proc2 = _start_server(db_path)
    try:
        async def step2():
            async with httpx.AsyncClient(base_url=BASE, trust_env=False) as http:
                http.headers["Authorization"] = f"Bearer {token}"
                async with streamable_http_client(f"{BASE}/mcp", http_client=http) as (r, w, _):
                    async with ClientSession(r, w) as client:
                        await client.initialize()
                        bad_after_restart = await client.call_tool(
                            "add_to_cart", {"dish_id": "D0010", "quantity": 1}
                        )
                        assert bad_after_restart.isError
                        assert "ALLERGEN_CONFLICT" in bad_after_restart.content[0].text

        asyncio.run(step2())
    finally:
        proc2.terminate()
        proc2.wait(timeout=5)
        for suffix in ("", "-wal", "-shm"):
            p = db_path + suffix
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
