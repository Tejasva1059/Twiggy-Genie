"""Phase 5B Critical Confirmation Safety, Streaming, and State Machine Regression Tests."""
import asyncio
import os
import sqlite3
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
from app.ai.exceptions import AIQuotaError
from app.ai.provider import LLMProvider
from app.ai.safety import AgentState, build_pending_consent
from app.models.domain import Profile

PORT = 18770
BASE = f"http://127.0.0.1:{PORT}"


class FakeStreamProvider(LLMProvider):
    """Scripted streaming provider simulating incremental chunks and function calls."""

    def __init__(self, script):
        self.script = list(script)

    async def generate(self, contents, system_instruction, tools, usage):
        raise NotImplementedError

    async def generate_stream(self, contents, system_instruction, tools, usage):
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        usage.model_calls += 1
        for chunk in step:
            yield chunk


def _fc_chunk(name: str, args: dict):
    return SimpleNamespace(
        function_calls=[SimpleNamespace(name=name, args=args)],
        text=None,
        candidates=[SimpleNamespace(content=None)],
        usage_metadata=None,
    )


def _text_chunks(*parts: str):
    return [
        SimpleNamespace(function_calls=[], text=p, candidates=[], usage_metadata=None)
        for p in parts
    ]


@pytest.fixture(scope="module")
def live_mcp_phase5b():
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
            raise RuntimeError("Phase 5B server failed to start")
        yield BASE, db_path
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


def _order_count(db_path: str) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    finally:
        conn.close()


def test_critical_confirmation_bug_and_safety_boundaries(live_mcp_phase5b):
    base, db_path = live_mcp_phase5b

    async def run():
        async with httpx.AsyncClient(base_url=base, trust_env=False) as http:
            tok = (
                await http.post(
                    "/api/eval/token",
                    json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000},
                )
            ).json()["token"]
            http.headers["Authorization"] = f"Bearer {tok}"
            profile = Profile(diet="veg", allergens=[], city="Bengaluru", budget=5000)
            uid_val = 1

            async with streamable_http_client(f"{base}/mcp", http_client=http) as (r, w, _):
                async with ClientSession(r, w) as client:
                    await client.initialize()
                    events = []
                    emit = lambda k, v: events.append((k, v))
                    state = {}

                    # 1. CRITICAL BUG REPRO: Model calls preview_order, then outputs unrelated question
                    # "Would you like to see the delivery time?"
                    # Backend MUST override it with deterministic order summary + explicit placement question!
                    p1 = FakeStreamProvider([
                        [_fc_chunk("add_to_cart", {"dish_id": "D0001", "quantity": 1})],
                        [_fc_chunk("preview_order", {})],
                        _text_chunks("Would you like to see the delivery time?"),
                    ])
                    reply1, _ = await GenieAgent(p1).handle_message(
                        "Order Mysore Masala Dosa", state, client, profile, emit, user_id=uid_val
                    )
                    assert "Your order summary" in reply1
                    assert "Mysore Masala Dosa" in reply1
                    assert "Would you like me to place this order?" in reply1
                    assert "Would you like to see the delivery time?" not in reply1
                    assert state["pending_consent"]["prompt_delivered"] is False
                    assert state["pending_consent"]["acknowledged"] is False

                    # 2. Interrupted preview (prompt_delivered=False) + "Yes" MUST NOT place order!
                    initial_orders = _order_count(db_path)
                    state["pending_consent"]["prompt_delivered"] = False
                    p2 = FakeStreamProvider([_text_chunks("Please preview your cart first.")])
                    await GenieAgent(p2).handle_message("Yes", state, client, profile, emit, user_id=uid_val)
                    assert _order_count(db_path) == initial_orders

                    # 3. Wrong user_id on pending_consent + "Yes" MUST NOT place order!
                    state["pending_consent"] = build_pending_consent(
                        uid_val + 999, "999", "ORDER_CONFIRMATION", {"D0001": 1}, "fake", 1, 343, time.time() + 300
                    )
                    state["pending_consent"]["prompt_delivered"] = True
                    p3 = FakeStreamProvider([_text_chunks("No active confirmation.")])
                    await GenieAgent(p3).handle_message("Yes", state, client, profile, emit, user_id=uid_val)
                    assert _order_count(db_path) == initial_orders

                    # 4. Expired preview + "Yes" MUST NOT place order!
                    state["pending_consent"] = build_pending_consent(
                        uid_val, "1", "ORDER_CONFIRMATION", {"D0001": 1}, "fake", 1, 343, time.time() - 10
                    )
                    state["pending_consent"]["prompt_delivered"] = True
                    p4 = FakeStreamProvider([_text_chunks("Preview expired.")])
                    await GenieAgent(p4).handle_message("Yes", state, client, profile, emit, user_id=uid_val)
                    assert _order_count(db_path) == initial_orders

                    # 5. Re-preview -> conditional/ambiguous "Yes, what is the ETA?" MUST NOT place order!
                    p5 = FakeStreamProvider([
                        [_fc_chunk("preview_order", {})],
                        _text_chunks("ignored"),
                    ])
                    await GenieAgent(p5).handle_message("preview", state, client, profile, emit, user_id=uid_val)
                    p5b = FakeStreamProvider([_text_chunks("Delivery is 35 minutes.")])
                    await GenieAgent(p5b).handle_message("Yes, what is the ETA?", state, client, profile, emit, user_id=uid_val)
                    assert _order_count(db_path) == initial_orders

                    # 6. Genuine incremental streaming for non-confirmation browsing turns
                    events.clear()
                    p_stream = FakeStreamProvider([_text_chunks("Hello ", "from ", "Genie!")])
                    r_stream, _ = await GenieAgent(p_stream).handle_message(
                        "hi", state, client, profile, emit, user_id=uid_val
                    )
                    assert r_stream == "Hello from Genie!"
                    assert [v for k, v in events if k == "text_chunk"] == ["Hello ", "from ", "Genie!"]

                    # 7. High-value (>2000) two-stage confirmation & duplicate affirmative guard
                    p_hv = FakeStreamProvider([
                        [_fc_chunk("add_to_cart", {"dish_id": "D0001", "quantity": 7, "mode": "set"})],
                        [_fc_chunk("preview_order", {})],
                        _text_chunks("ignored"),
                    ])
                    r_hv, _ = await GenieAgent(p_hv).handle_message(
                        "Make it 7", state, client, profile, emit, user_id=uid_val
                    )
                    assert "Total: ₹2401" in r_hv
                    state["pending_consent"]["prompt_delivered"] = True
                    state["pending_consent"]["acknowledged"] = True

                    # Stage 1 YES -> 0 orders created yet!
                    r_s1, _ = await GenieAgent(FakeStreamProvider([])).handle_message(
                        "Yes",
                        state,
                        client,
                        profile,
                        emit,
                        user_id=uid_val,
                        prompt_id=state["pending_consent"]["prompt_id"],
                        conversation_id=state["pending_consent"]["conversation_id"],
                    )
                    assert "second explicit confirmation" in r_s1
                    assert _order_count(db_path) == initial_orders
                    state["pending_consent"]["prompt_delivered"] = True
                    state["pending_consent"]["acknowledged"] = True

                    # Stage 2 YES -> exactly 1 order created!
                    r_s2, _ = await GenieAgent(FakeStreamProvider([])).handle_message(
                        "Yes",
                        state,
                        client,
                        profile,
                        emit,
                        user_id=uid_val,
                        prompt_id=state["pending_consent"]["prompt_id"],
                        conversation_id=state["pending_consent"]["conversation_id"],
                    )
                    assert r_s2.startswith("Placed · ")
                    assert _order_count(db_path) == initial_orders + 1

                    # Duplicate YES after placement creates 0 more orders!
                    p_dup = FakeStreamProvider([_text_chunks("Your cart is empty.")])
                    await GenieAgent(p_dup).handle_message("Yes", state, client, profile, emit, user_id=uid_val)
                    assert _order_count(db_path) == initial_orders + 1

                    # 8. Unrelated/negated cancellation does NOT cancel order!
                    p_cnl = FakeStreamProvider([_text_chunks("Nothing cancelled.")])
                    await GenieAgent(p_cnl).handle_message("Don't cancel my order.", state, client, profile, emit, user_id=uid_val)
                    assert state["agent_state"] != AgentState.AWAITING_CANCELLATION_CONFIRMATION.value

    asyncio.run(run())
