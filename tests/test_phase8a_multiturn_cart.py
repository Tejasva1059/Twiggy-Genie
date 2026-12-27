"""Phase 8A backend regression tests for multi-turn MCP cart editing and safe replacements."""
import asyncio
import os
import socket
import subprocess
import sys
import tempfile
import time
import httpx
import pytest
from google.genai import types

from app.ai.agent import GenieAgent
from app.ai.provider import LLMProvider


class _MultiTurnCartMockProvider(LLMProvider):
    """Drives real MCP tool calls for multi-turn cart editing scenarios."""

    def _resp(self, part: types.Part) -> types.GenerateContentResponse:
        return types.GenerateContentResponse(
            candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))]
        )

    async def generate(self, contents, system_instruction, tools, usage):
        last_user = ""
        fr_name = None
        fr_data = None
        for c in reversed(contents):
            if c.role in ("user", "tool") and c.parts:
                for p in c.parts:
                    if getattr(p, "function_response", None):
                        if not fr_name:
                            fr_name = p.function_response.name
                            fr_data = p.function_response.response
                    if getattr(p, "text", None) and not last_user:
                        last_user = p.text.split("\nUser:")[-1].strip().lower()
                if fr_name and last_user:
                    break

        if not fr_name:
            if "make it three" in last_user or "remove one" in last_user or "remove the paneer" in last_user:
                return self._resp(types.Part.from_function_call(name="view_cart", args={}))
            if "replace" in last_user and "less spicy" in last_user:
                return self._resp(types.Part.from_function_call(name="view_cart", args={}))

        if fr_name == "view_cart" and isinstance(fr_data, dict):
            payload = fr_data.get("result", fr_data)
            items = payload.get("items") or []
            qtys = payload.get("quantities") or {}
            if not items:
                return self._resp(types.Part.from_text(text="Your cart is empty."))
            first = items[0]
            did = first["dish_id"]
            cur_q = int(qtys.get(did, 1))
            if "make it three" in last_user:
                return self._resp(
                    types.Part.from_function_call(
                        name="add_to_cart", args={"dish_id": did, "quantity": 3, "mode": "set"}
                    )
                )
            if "remove one" in last_user:
                return self._resp(
                    types.Part.from_function_call(
                        name="add_to_cart",
                        args={"dish_id": did, "quantity": max(0, cur_q - 1), "mode": "set"},
                    )
                )
            if "remove the paneer" in last_user:
                paneer_item = next((i for i in items if "paneer" in i["name"].lower()), first)
                return self._resp(
                    types.Part.from_function_call(
                        name="add_to_cart",
                        args={"dish_id": paneer_item["dish_id"], "quantity": 0, "mode": "set"},
                    )
                )
            if "replace" in last_user and "less spicy" in last_user:
                return self._resp(
                    types.Part.from_function_call(
                        name="search_restaurants",
                        args={
                            "max_spice": max(0, int(first.get("spice", 3)) - 1),
                            "replace_id": did,
                            "quantity": cur_q,
                        },
                    )
                )

        if fr_name == "search_restaurants" and isinstance(fr_data, dict):
            rests = fr_data.get("restaurants") or []
            if not rests or not rests[0].get("matches"):
                return self._resp(
                    types.Part.from_text(
                        text="No safe less-spicy replacement is available, so your original dish was kept."
                    )
                )
        return self._resp(types.Part.from_text(text="Cart updated via MCP."))

    async def generate_stream(self, contents, system_instruction, tools, usage):
        yield await self.generate(contents, system_instruction, tools, usage)


@pytest.fixture(scope="module")
def live_mcp_p8a():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    db_file = os.path.join(tempfile.gettempdir(), f"twiggy_p8a_{port}.db")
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


def test_multi_turn_cart_edits_via_real_mcp(live_mcp_p8a):
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async def run():
        async with httpx.AsyncClient(base_url=live_mcp_p8a, trust_env=False) as http:
            tok = (
                await http.post(
                    "/api/eval/token",
                    json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000},
                )
            ).json()["token"]
            h = {"Authorization": f"Bearer {tok}"}

            # Seed cart with a paneer dish (spice >= 1)
            sr = (await http.post("/api/search_restaurants?query=paneer", headers=h)).json()
            paneer_dish = sr["restaurants"][0]["matches"][0]
            did = paneer_dish["dish_id"]
            await http.post(f"/api/add_to_cart?dish_id={did}&quantity=1", headers=h)

            agent = GenieAgent(provider=_MultiTurnCartMockProvider())
            state: dict = {}
            events: list[tuple[str, object]] = []

            async with httpx.AsyncClient(trust_env=False, headers=h) as mcp_http:
                async with streamable_http_client(f"{live_mcp_p8a}/mcp", http_client=mcp_http) as (r, w, _):
                    async with ClientSession(r, w) as mcp:
                        await mcp.initialize()
                        prof = (await http.get("/api/profile", headers=h)).json()
                        from app.models.domain import Profile
                        p_obj = Profile.model_validate(prof)

                        # 1. Make it three
                        await agent.handle_message("Make it three", state, mcp, p_obj, lambda k, v: events.append((k, v)), user_id=1, conversation_id="c1")
                        cart1 = (await http.post("/api/view_cart", headers=h)).json()
                        assert cart1["quantities"][did] == 3

                        # 2. Remove one -> quantity becomes 2
                        await agent.handle_message("Remove one", state, mcp, p_obj, lambda k, v: events.append((k, v)), user_id=1, conversation_id="c1")
                        cart2 = (await http.post("/api/view_cart", headers=h)).json()
                        assert cart2["quantities"][did] == 2

                        # 3. Remove the paneer -> cart becomes empty
                        await agent.handle_message("Remove the paneer", state, mcp, p_obj, lambda k, v: events.append((k, v)), user_id=1, conversation_id="c1")
                        cart3 = (await http.post("/api/view_cart", headers=h)).json()
                        assert cart3["items"] == []

                        # 4. Safe replacement failure preserves original dish (spice=0 item cannot be replaced with <0)
                        sr0 = (await http.post("/api/search_restaurants?max_spice=0", headers=h)).json()
                        if sr0["restaurants"]:
                            mild_id = sr0["restaurants"][0]["matches"][0]["dish_id"]
                            await http.post(f"/api/add_to_cart?dish_id={mild_id}&quantity=2", headers=h)
                            reply, _ = await agent.handle_message(
                                "Replace it with something less spicy",
                                state,
                                mcp,
                                p_obj,
                                lambda k, v: events.append((k, v)),
                                user_id=1,
                                conversation_id="c1",
                            )
                            cart4 = (await http.post("/api/view_cart", headers=h)).json()
                            assert cart4["quantities"][mild_id] == 2
                            assert "kept" in reply.lower() or "no safe" in reply.lower()

    asyncio.run(run())
