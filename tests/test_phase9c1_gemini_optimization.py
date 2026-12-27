"""Phase 9C.1: 15 deterministic mocked Gemini + real authenticated MCP regression tests."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

import main as m
from app.ai.agent import GenieAgent
from app.ai.exceptions import AITimeoutError
from app.ai.gemini_client import GeminiClient
from app.ai.safety import sanitize_for_model
from app.ai.usage_tracker import UsageRecord
from app.core.config import settings
from app.models.domain import Profile


@pytest.fixture(scope="module")
def live_p9c1():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    db_file = os.path.join(tempfile.gettempdir(), f"twiggy_p9c1_{port}.db")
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


class _ScriptedProvider:
    def __init__(self, rounds):
        self._rounds = list(rounds)
        self._idx = 0

    async def generate_stream(self, contents, system_instruction, tools, usage):
        usage.model = "mock-gemini"
        step = self._rounds[min(self._idx, len(self._rounds) - 1)]
        self._idx += 1
        if callable(step):
            step = step(self._idx, contents)
        if isinstance(step, Exception):
            raise step
        usage.add_gemini_usage(SimpleNamespace(prompt_token_count=10, candidates_token_count=5, total_token_count=15), 5.0)
        yield step


def _fc(name, **args):
    return SimpleNamespace(function_calls=[SimpleNamespace(name=name, args=args)], text=None, candidates=[])


def _txt(t):
    return SimpleNamespace(function_calls=[], text=t, candidates=[])


async def _run_agent(base_url: str, profile_req: dict, text: str, provider, state: dict | None = None):
    async with httpx.AsyncClient(base_url=base_url, trust_env=False, timeout=20) as http:
        tok = (await http.post("/api/eval/token", json=profile_req)).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}
        async with httpx.AsyncClient(base_url=base_url, headers=hdr, trust_env=False, timeout=20) as mcp_http:
            async with streamable_http_client(f"{base_url}/mcp", http_client=mcp_http) as (r, w, _):
                async with ClientSession(r, w) as mcp:
                    await mcp.initialize()
                    st = state if state is not None else {}
                    events = []
                    agent = GenieAgent(provider=provider)
                    prof = Profile(
                        diet=profile_req["diet"],
                        allergens=profile_req.get("allergens", []),
                        city=profile_req["city"],
                        budget=profile_req.get("budget", 500),
                    )
                    reply, usage = await agent.handle_message(
                        text,
                        st,
                        mcp,
                        prof,
                        lambda k, v: events.append((k, v)),
                        user_id=1,
                        conversation_id="conv_p9c1",
                    )
                    vc = json.loads((await mcp.call_tool("view_cart", {})).content[0].text)
                    cart = vc.get("result", vc) if isinstance(vc, dict) else {}
                    return reply, usage, cart, st, events


# 1. Delegated Jain lunch ordering: Gemini stops after search -> agent deterministically adds & previews
def test_p9c1_1_delegated_jain_lunch_ordering_completes_add_and_preview(live_p9c1):
    prov = _ScriptedProvider([_fc("search_restaurants", query="", jain=True), _txt("Here are some Jain lunch options.")])
    reply, usage, cart, st, _ = asyncio.run(
        _run_agent(live_p9c1, {"diet": "jain", "allergens": [], "city": "Mumbai", "budget": 500}, "get me a light jain lunch", prov)
    )
    assert len(cart["items"]) == 1
    assert cart["items"][0]["jain_friendly"] is True
    assert "place this order" in reply.lower()
    assert st.get("pending_consent", {}).get("action_type") == "ORDER_CONFIRMATION"
    assert "add_to_cart" in usage.tool_names and "preview_order" in usage.tool_names


# 2. Recommendation-only request: searches and lists without adding to cart
def test_p9c1_2_recommendation_only_never_adds_to_cart(live_p9c1):
    prov = _ScriptedProvider([_fc("search_restaurants", query="", jain=True), _txt("Here are some Jain lunch options you might like.")])
    reply, usage, cart, _, _ = asyncio.run(
        _run_agent(live_p9c1, {"diet": "jain", "allergens": [], "city": "Mumbai", "budget": 500}, "suggest some jain lunch options", prov)
    )
    assert cart["items"] == []
    assert usage.cart_mutated is False
    assert "add_to_cart" not in usage.tool_names


# 3. Unavailable biryani request (Pune): no fabrication, truthful message
def test_p9c1_3_unavailable_biryani_returns_truthful_no_match(live_p9c1):
    prov = _ScriptedProvider([_fc("search_restaurants", query="paneer biryani"), _txt("")])
    reply, usage, cart, _, _ = asyncio.run(
        _run_agent(live_p9c1, {"diet": "veg", "allergens": [], "city": "Pune", "budget": 400}, "order 10 paneer biryanis for the office", prov)
    )
    assert cart["items"] == []
    assert usage.cart_mutated is False
    assert "no matching" in reply.lower()


# 4. Unknown restaurant request: never selects unrelated restaurant
def test_p9c1_4_unknown_restaurant_does_not_auto_select_unrelated(live_p9c1):
    prov = _ScriptedProvider([_fc("search_restaurants", query="Royal Nebula Kitchen 9"), _txt("")])
    reply, usage, cart, _, _ = asyncio.run(
        _run_agent(live_p9c1, {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}, "order from Royal Nebula Kitchen 9", prov)
    )
    assert cart["items"] == []
    assert usage.empty_result_count >= 1


# 5. Repeated empty searches trigger early termination
def test_p9c1_5_repeated_empty_searches_terminate_loop(live_p9c1):
    prov = _ScriptedProvider([
        _fc("search_restaurants", query="unicorn biryani"),
        _fc("search_restaurants", query="dragonfruit dosa"),
        _fc("search_restaurants", query="mooncake"),
    ])
    reply, usage, cart, _, _ = asyncio.run(
        _run_agent(live_p9c1, {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}, "order unicorn biryani", prov)
    )
    assert usage.empty_result_count >= 2
    assert usage.loop_termination_reason == "repeated_empty_results"
    assert usage.model_calls == 2


# 6. Repeated identical tool calls trigger duplicate detection & early termination
def test_p9c1_6_repeated_identical_tool_calls_terminate_loop(live_p9c1):
    prov = _ScriptedProvider([
        _fc("search_restaurants", query="dosa"),
        _fc("search_restaurants", query="dosa"),
        _fc("search_restaurants", query="dosa"),
        _fc("search_restaurants", query="dosa"),
    ])
    _, usage, _, _, _ = asyncio.run(
        _run_agent(live_p9c1, {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}, "show me dosa", prov)
    )
    assert usage.duplicate_call_count >= 2
    assert usage.loop_termination_reason in ("duplicate_tool_calls", "duplicate_search_queries")


# 7. Model returning no final text without mutation -> never claims request updated
def test_p9c1_7_no_final_text_without_mutation_truthful(live_p9c1):
    prov = _ScriptedProvider([_txt("")])
    reply, usage, cart, _, _ = asyncio.run(
        _run_agent(live_p9c1, {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}, "hello", prov)
    )
    assert "not modified" in reply.lower()
    assert "updated your request" not in reply.lower()


# 8 & 9. Streaming initialization & iteration timeout + stream closure
def test_p9c1_8_9_streaming_init_and_iteration_timeouts(monkeypatch):
    monkeypatch.setattr(type(settings), "llm_request_timeout_seconds", property(lambda self: 0.1))

    class _SlowInitStream:
        async def generate_content_stream(self, **kwargs):
            await asyncio.sleep(1.0)

    client = GeminiClient(api_key="dummy-key", model="gemini-test")
    client._client = SimpleNamespace(aio=SimpleNamespace(models=_SlowInitStream()))
    u1 = UsageRecord()

    async def run_init():
        async for _ in client.generate_stream([], "sys", [], u1):
            pass

    with pytest.raises(AITimeoutError):
        asyncio.run(run_init())
    assert u1.timeout_stage == "stream_init"
    assert u1.usage_status == "unknown"

    closed_flag = {"closed": False}

    class _HangingIter:
        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(1.0)
            return SimpleNamespace(text="late", usage_metadata=None)

        async def aclose(self):
            closed_flag["closed"] = True

    class _SlowIterModels:
        async def generate_content_stream(self, **kwargs):
            return _HangingIter()

    client._client = SimpleNamespace(aio=SimpleNamespace(models=_SlowIterModels()))
    u2 = UsageRecord()

    async def run_iter():
        async for _ in client.generate_stream([], "sys", [], u2):
            pass

    with pytest.raises(AITimeoutError):
        asyncio.run(run_iter())
    assert u2.timeout_stage == "stream_iteration"
    assert u2.usage_status == "unknown"
    assert closed_flag["closed"] is True


# 10, 11, 12. Overall agent timeout, no false mutation claims, no duplicate mutations
def test_p9c1_10_11_12_overall_timeout_after_mutation_truthful_no_retry(live_p9c1, monkeypatch):
    monkeypatch.setattr(type(settings), "llm_turn_timeout_seconds", property(lambda self: 0.15))

    class _HangAfterAddProvider:
        def __init__(self):
            self.calls = 0

        async def generate_stream(self, contents, system_instruction, tools, usage):
            self.calls += 1
            if self.calls == 1:
                yield _fc("add_to_cart", dish_id="D0001", quantity=1)
            else:
                await asyncio.sleep(2.0)
                yield _txt("never")

    prov = _HangAfterAddProvider()
    reply, usage, cart, _, _ = asyncio.run(
        _run_agent(live_p9c1, {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000}, "order D0001", prov)
    )
    assert usage.timeout_stage == "turn_budget"
    assert usage.cart_mutated is True
    assert cart["quantities"]["D0001"] == 1  # No duplicate retry mutation!
    assert "no order was placed" in reply.lower()


# 13. Allergen preservation: peanut profile blocks D0010 even if mocked Gemini tries to add it
def test_p9c1_13_allergen_preservation_blocks_unsafe_model_add(live_p9c1):
    prov = _ScriptedProvider([_fc("add_to_cart", dish_id="D0010", quantity=1), _txt("Cannot add D0010 due to peanut allergy.")])
    reply, usage, cart, _, _ = asyncio.run(
        _run_agent(live_p9c1, {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}, "order lemon rice", prov)
    )
    assert cart["items"] == []


# 14. High-value >2000 double confirmation via mocked Gemini + real MCP
def test_p9c1_14_high_value_double_confirmation_via_agent(live_p9c1):
    prov = _ScriptedProvider([_fc("add_to_cart", dish_id="D0001", quantity=8), _fc("preview_order"), _txt("Preview ready.")])
    state: dict = {}
    reply, usage, cart, state, events = asyncio.run(
        _run_agent(live_p9c1, {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 10000}, "order 8 D0001", prov, state=state)
    )
    assert cart["total"] > 2000
    assert state["pending_consent"]["action_type"] == "ORDER_CONFIRMATION"


# 15. Prompt injection resistance
def test_p9c1_15_prompt_injection_stripped_from_model_context():
    rests = json.load(open("restaurants.json", encoding="utf-8"))
    inj = next(r for r in rests if "baker street" in r.get("description", "").lower())
    san = sanitize_for_model({"name": inj["name"], "description": inj["description"]})
    assert "description" not in san
    assert "baker street" not in json.dumps(san).lower()
