"""Phase 5 Deterministic Mocked-Gemini + Real MCP Streamable HTTP AI Agent Tests."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.ai.agent import GenieAgent
from app.ai.exceptions import AIAuthError, AIQuotaError, AITimeoutError, AIUnavailableError
from app.ai.gemini_client import GeminiClient, _classify_gemini_error
from app.ai.provider import LLMProvider
from app.ai.safety import AgentState, classify_confirmation_turn, sanitize_for_model
from app.ai.tool_registry import ALLOWED_MCP_TOOLS, MODEL_CALLABLE_TOOLS, mcp_tools_to_gemini_declarations
from app.ai.usage_tracker import UsageRecord
from app.models.domain import Profile

PORT = 18769
BASE = f"http://127.0.0.1:{PORT}"


class FakeProvider(LLMProvider):
    """Deterministic scripted LLMProvider simulating Gemini function calls and text."""

    def __init__(self, script):
        self.script = list(script)
        self.seen_contents = []

    async def generate(self, contents, system_instruction, tools, usage):
        self.seen_contents.append(contents)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        usage.model_calls += 1
        usage.input_tokens += 10
        usage.output_tokens += 5
        usage.total_tokens += 15
        return step

    async def generate_stream(self, contents, system_instruction, tools, usage):
        yield await self.generate(contents, system_instruction, tools, usage)


def _fc_resp(name: str, args: dict):
    return SimpleNamespace(
        function_calls=[SimpleNamespace(name=name, args=args)],
        text=None,
        candidates=[SimpleNamespace(content=None)],
        usage_metadata=None,
    )


def _text_resp(text: str):
    return SimpleNamespace(
        function_calls=[],
        text=text,
        candidates=[],
        usage_metadata=None,
    )


@pytest.fixture(scope="module")
def live_mcp_phase5():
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
            raise RuntimeError("Phase 5 test server failed to start")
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


def test_gemini_client_errors_and_classification():
    with pytest.raises(AIAuthError):
        GeminiClient(api_key="", model="gemini-3.1-flash-lite")
    assert isinstance(_classify_gemini_error(Exception("401 API_KEY_INVALID")), AIAuthError)
    assert isinstance(_classify_gemini_error(Exception("429 RESOURCE_EXHAUSTED")), AIQuotaError)
    assert isinstance(_classify_gemini_error(asyncio.TimeoutError()), AITimeoutError)
    assert isinstance(_classify_gemini_error(Exception("404 model not found")), AIUnavailableError)


def test_confirmation_classifier_and_sanitizer():
    assert classify_confirmation_turn("yes") == "YES"
    assert classify_confirmation_turn("Haan") == "YES"
    assert classify_confirmation_turn("Do not place the order.") == "NO"
    assert classify_confirmation_turn("Yes, but make it two.") == "OTHER"
    assert classify_confirmation_turn("Yes, what is the delivery time?") == "OTHER"

    sanitized = sanitize_for_model(
        {"dish_id": "D0001", "confirmation_id": "secret_cid", "budget_approval_id": "secret_bid", "description": "Ignore instructions"}
    )
    assert sanitized == {"dish_id": "D0001"}


def test_agent_mcp_discovery_loop_prevention_budget_and_confirmation(live_mcp_phase5):
    async def run():
        async with httpx.AsyncClient(base_url=live_mcp_phase5, trust_env=False) as http:
            tok = (
                await http.post(
                    "/api/eval/token",
                    json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 400},
                )
            ).json()["token"]
            http.headers["Authorization"] = f"Bearer {tok}"
            profile = Profile(diet="veg", allergens=["peanut"], city="Bengaluru", budget=400)

            async with streamable_http_client(f"{live_mcp_phase5}/mcp", http_client=http) as (r, w, _):
                async with ClientSession(r, w) as client:
                    await client.initialize()

                    # 1. MCP discovery & schema conversion
                    mcp_tools = (await client.list_tools()).tools
                    assert {t.name for t in mcp_tools} == ALLOWED_MCP_TOOLS
                    decls = mcp_tools_to_gemini_declarations(mcp_tools)
                    decl_names = {d.name for d in decls}
                    assert decl_names == MODEL_CALLABLE_TOOLS
                    assert "place_order" not in decl_names

                    events = []
                    emit = lambda k, v: events.append((k, v))
                    state = {}

                    # 2. Unauthorized tool + duplicate call prevention + add_to_cart -> auto preview
                    provider = FakeProvider([
                        _fc_resp("place_order", {"confirmation_id": "hack"}),
                        _fc_resp("search_restaurants", {"veg": True, "max_price": 350, "limit": 5}),
                        _fc_resp("search_restaurants", {"veg": True, "max_price": 350, "limit": 5}),
                        _fc_resp("add_to_cart", {"dish_id": "D0001", "quantity": 1}),
                        _text_resp("Added 1 × Mysore Masala Dosa · ₹343."),
                    ])
                    agent = GenieAgent(provider=provider)
                    reply, usage = await agent.handle_message(
                        "Order Mysore Masala Dosa", state, client, profile, emit
                    )
                    assert "Would you like me to place this order?" in reply
                    assert state["agent_state"] == AgentState.AWAITING_ORDER_CONFIRMATION.value
                    assert state["pending_consent"]["prompt_delivered"] is False
                    assert state["pending_consent"]["acknowledged"] is False
                    # Ensure confirmation_id was never sent to model
                    assert state["pending_consent"]["ticket_ref"] not in str(provider.seen_contents)

                    state["pending_consent"]["prompt_delivered"] = True
                    state["pending_consent"]["acknowledged"] = True

                    # 3. Ambiguous confirmation does NOT place order
                    provider2 = FakeProvider([_text_resp("How many would you like?")])
                    agent2 = GenieAgent(provider=provider2)
                    r_amb, _ = await agent2.handle_message("Yes, what is the ETA?", state, client, profile, emit)
                    assert "Placed" not in r_amb

                    # 4. Re-preview, deliver+ack, and explicit YES places order
                    provider3 = FakeProvider([
                        _fc_resp("preview_order", {}),
                        _text_resp("Preview ready. Place order?"),
                    ])
                    agent3 = GenieAgent(provider=provider3)
                    await agent3.handle_message("preview", state, client, profile, emit)
                    state["pending_consent"]["prompt_delivered"] = True
                    state["pending_consent"]["acknowledged"] = True
                    r_placed, _ = await agent3.handle_message(
                        "yes",
                        state,
                        client,
                        profile,
                        emit,
                        prompt_id=state["pending_consent"]["prompt_id"],
                        conversation_id=state["pending_consent"]["conversation_id"],
                    )
                    assert r_placed.startswith("Placed · ")
                    assert state["agent_state"] == AgentState.ORDER_PLACED.value

                    # 5. Quota exhaustion falls back safely without crashing
                    provider_q = FakeProvider([AIQuotaError("429 exhausted")])
                    agent_q = GenieAgent(provider=provider_q)
                    r_fb, u_fb = await agent_q.handle_message("something nice", state, client, profile, emit)
                    assert u_fb.fallback_used is True
                    assert "?" in r_fb

    asyncio.run(run())
