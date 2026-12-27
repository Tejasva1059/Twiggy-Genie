"""Phase 9B.1: 15+ regression tests for standalone allergy safety, CART_CONSTRAINT_CONFLICT, and evaluation checkpoints."""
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
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

import evaluate
import main as m
from app.ai.intent import extract_intent
from app.database.db import db_manager
from app.services.auth import authenticate_bearer


def _tok(client: TestClient, diet="veg", allergens=None, city="Bengaluru", budget=500) -> str:
    r = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert r.status_code == 200
    return r.json()["token"]


def _chat(client: TestClient, hdr: dict, text: str, conv_id: str | None = None) -> tuple[str, str]:
    payload = {"text": text}
    if conv_id:
        payload["conversation_id"] = conv_id
    r = client.post("/api/chat", headers=hdr, json=payload)
    assert r.status_code == 200
    events = [json.loads(ln) for ln in r.text.splitlines() if ln.strip()]
    reply = next((e["reply"] for e in events if "reply" in e), "")
    cid = next((e["conversation_id"] for e in events if "conversation_id" in e), conv_id or "")
    return reply, cid


@pytest.fixture(scope="module")
def live_p9b1():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    db_file = os.path.join(tempfile.gettempdir(), f"twiggy_p9b1_{port}.db")
    for ext in ("", "-wal", "-shm"):
        if os.path.exists(db_file + ext):
            os.remove(db_file + ext)
    env = os.environ.copy()
    env["DB"] = db_file
    env["MCP_URL"] = f"http://127.0.0.1:{port}/mcp"
    env["LLM_ENABLED"] = "false"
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


# 1, 3, 4, 8, 12: Standalone allergy after adding D0010, CART_CONSTRAINT_CONFLICT, confirmation invalidation, safe removal
def test_p9b1_1_3_4_8_12_standalone_allergy_after_d0010_blocks_and_recovers(live_p9b1):
    with httpx.Client(base_url=live_p9b1, trust_env=False, timeout=20) as c:
        tok = c.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
        ).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        # Add D0010 (Lemon Rice Regular, ₹228, peanut) and preview first
        assert c.post("/api/add_to_cart?dish_id=D0010&quantity=1", headers=hdr).status_code == 200
        old_cid = c.post("/api/preview_order", headers=hdr).json()["confirmation_id"]

        # Send standalone allergy declaration via chat
        ev_lines = [
            json.loads(ln)
            for ln in c.post("/api/chat", headers=hdr, json={"text": "I am allergic to peanuts."}).text.splitlines()
            if ln.strip()
        ]
        reply = next(e["reply"] for e in ev_lines if "reply" in e)
        assert "D0010" in reply or "Lemon Rice" in reply
        assert "blocked" in reply.lower()

        # Cart preserved, profile unchanged
        assert c.post("/api/view_cart", headers=hdr).json()["quantities"]["D0010"] == 1
        assert c.get("/api/profile", headers=hdr).json()["allergens"] == []

        # 3 & 8: Direct REST preview rejected with CART_CONSTRAINT_CONFLICT
        prev = c.post("/api/preview_order", headers=hdr)
        assert prev.status_code == 400
        pbody = prev.json()
        assert pbody["code"] == "CART_CONSTRAINT_CONFLICT"
        assert "D0010" in pbody["conflicting_dish_ids"]

        # 4: Old confirmation ID invalidated & place_order rejected -> 0 orders
        place_old = c.post("/api/place_order", headers=hdr, json={"confirmation_id": old_cid})
        assert place_old.status_code == 400
        assert c.get("/api/orders", headers=hdr).json()["total_count"] == 0

        # 12: Safe removal of D0010 and adding safe veg dish allows checkout -> 1 order
        assert c.post("/api/add_to_cart?dish_id=D0010&quantity=0&mode=set", headers=hdr).status_code == 200
        safe_d = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.diet == "veg" and "peanut" not in d.allergens and d.price <= 500)
        assert c.post(f"/api/add_to_cart?dish_id={safe_d.dish_id}&quantity=1", headers=hdr).status_code == 200
        new_cid = c.post("/api/preview_order", headers=hdr).json()["confirmation_id"]
        assert c.post("/api/place_order", headers=hdr, json={"confirmation_id": new_cid}).status_code == 200
        assert c.get("/api/orders", headers=hdr).json()["total_count"] == 1


# 2 & 11: Standalone allergy before adding food + persistence across conversation/requests
def test_p9b1_2_11_standalone_allergy_before_food_and_persistence(live_p9b1):
    with httpx.Client(base_url=live_p9b1, trust_env=False, timeout=20) as c:
        tok = c.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
        ).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        c.post("/api/chat", headers=hdr, json={"text": "I have a peanut allergy."})
        # Attempting to add D0010 via REST must now fail
        bad = c.post("/api/add_to_cart?dish_id=D0010&quantity=1", headers=hdr)
        assert bad.status_code == 400
        assert c.get("/api/profile", headers=hdr).json()["allergens"] == []


# 5: High-value second confirmation invalidation on standalone allergy
def test_p9b1_5_high_value_second_confirmation_invalidated_by_allergy(live_p9b1):
    with httpx.Client(base_url=live_p9b1, trust_env=False, timeout=20) as c:
        tok = c.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000},
        ).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        assert c.post("/api/add_to_cart?dish_id=D0010&quantity=10", headers=hdr).status_code == 200
        c1 = c.post("/api/preview_order", headers=hdr).json()["confirmation_id"]
        s1 = c.post("/api/place_order", headers=hdr, json={"confirmation_id": c1}).json()
        assert s1["requires_second_confirmation"] is True
        c2 = s1["confirmation_id"]

        # Standalone allergy invalidates Stage 2 confirmation
        c.post("/api/chat", headers=hdr, json={"text": "I forgot to mention I am allergic to peanuts."})
        res = c.post("/api/place_order", headers=hdr, json={"confirmation_id": c2})
        assert res.status_code == 400
        assert c.get("/api/orders", headers=hdr).json()["total_count"] == 0


# 6 & 7: Group standalone allergy declaration + shared group dish conflict
def test_p9b1_6_7_group_standalone_allergy_and_shared_dish_conflict(live_p9b1):
    with httpx.Client(base_url=live_p9b1, trust_env=False, timeout=20) as c:
        t1 = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 2000}).json()["token"]
        t2 = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 2000}).json()["token"]
        h1 = {"Authorization": f"Bearer {t1}"}
        h2 = {"Authorization": f"Bearer {t2}"}

        cr = c.post("/api/groups", headers=h1, json={"name": "Shared Allergy", "group_budget": 2000}).json()
        gid = cr["group"]["group_id"]
        c.post("/api/groups/join", headers=h2, json={"invite_token": cr["invite_token"]})

        # Add shared peanut dish (D0010)
        assert c.post(f"/api/groups/{gid}/cart", headers=h1, json={"dish_id": "D0010", "quantity": 1, "is_shared": True}).status_code == 200

        # Member 2 declares standalone peanut allergy in group chat
        r = c.post("/api/chat", headers=h2, json={"text": "I am allergic to peanuts in this group order."})
        assert r.status_code == 200
        # Group preview must now be blocked
        assert c.post(f"/api/groups/{gid}/preview", headers=h1).status_code == 400


# 9: Real MCP checkout rejection after standalone allergy
def test_p9b1_9_mcp_checkout_rejected_after_standalone_allergy(live_p9b1):
    async def run():
        async with httpx.AsyncClient(base_url=live_p9b1, trust_env=False) as http:
            tok = (await http.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500})).json()["token"]
            hdr = {"Authorization": f"Bearer {tok}"}
            await http.post("/api/add_to_cart?dish_id=D0010&quantity=1", headers=hdr)
            await http.post("/api/chat", headers=hdr, json={"text": "No peanuts."})

            async with httpx.AsyncClient(base_url=live_p9b1, headers=hdr, trust_env=False) as mcp_http:
                async with streamable_http_client(f"{live_p9b1}/mcp", http_client=mcp_http) as (r, w, _):
                    async with ClientSession(r, w) as mcp:
                        await mcp.initialize()
                        prev = await mcp.call_tool("preview_order", {})
                        assert prev.isError is True
                        assert "CART_CONSTRAINT_CONFLICT" in prev.content[0].text or "peanut" in prev.content[0].text.lower()

    asyncio.run(run())


# 10: Hinglish & English standalone allergy/dietary declarations
@pytest.mark.parametrize(
    "text,exp_allergens,exp_diets",
    [
        ("I am allergic to peanuts.", ["peanut"], []),
        ("I have a peanut allergy.", ["peanut"], []),
        ("No peanuts.", ["peanut"], []),
        ("Avoid dairy.", ["dairy"], []),
        ("I cannot eat eggs.", ["egg"], []),
        ("I am vegetarian.", [], ["veg"]),
        ("I follow Jain food restrictions.", [], ["jain"]),
        ("Mujhe moongfali se allergy hai.", ["peanut"], []),
        ("Peanut mat dalna.", ["peanut"], []),
        ("Bina doodh ke.", ["dairy"], []),
        ("I forgot to mention I am allergic to soy.", ["soy"], []),
    ],
)
def test_p9b1_10_standalone_declarations_intent(text, exp_allergens, exp_diets):
    ext = extract_intent(text)
    assert ext.action == "declare_constraints"
    for a in exp_allergens:
        assert a in ext.allergen_exclusions
    for d in exp_diets:
        assert d in ext.dietary_restrictions


# 13, 14, 15: evaluate.py checkpoint subset filtering, cross-mode rejection, non-negative counters, honest cost
def test_p9b1_13_14_15_evaluate_checkpoint_and_honest_cost(tmp_path, monkeypatch):
    cp_path = tmp_path / "cp.json"
    full_40 = [
        {
            "id": i,
            "mode": "rule",
            "passed": True,
            "issues": [],
            "tool_calls": 2,
            "model": None,
            "model_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "fallback_used": False,
            "execution_mode": "rule_based",
            "latency_ms": 100.0,
        }
        for i in range(1, 41)
    ]
    cp_path.write_text(json.dumps(full_40), encoding="utf-8")

    # 13 & 15: --ids 1,8,10 subset against 40-item checkpoint -> cases=3, skipped_or_quota_blocked=0 (NOT -37!)
    loaded_rule = evaluate.load_compatible_checkpoint(str(cp_path), "rule")
    assert len(loaded_rule) == 40
    selected_intents = [{"id": 1}, {"id": 8}, {"id": 10}]
    res, summary = evaluate.build_summary("rule", selected_intents, loaded_rule, quota_blocked=0)
    assert len(res) == 3
    assert [r["id"] for r in res] == [1, 8, 10]
    assert summary["attempted"] == 3
    assert summary["cases"] == 3
    assert summary["skipped_or_quota_blocked"] == 0
    assert summary["estimated_cost_usd"] == 0.0
    assert summary["cost_status"] == "rule_based_zero_model_cost"

    # 14: Cross-mode checkpoint rejection: rule_based records MUST NOT load in gemini mode
    loaded_gemini = evaluate.load_compatible_checkpoint(str(cp_path), "gemini", "gemini-3.1-flash-lite")
    assert loaded_gemini == {}

    # 15: Honest null cost for gemini when pricing env vars are unset
    monkeypatch.delenv("GEMINI_INPUT_COST_PER_1M", raising=False)
    monkeypatch.delenv("GEMINI_OUTPUT_COST_PER_1M", raising=False)
    gem_cp = {
        1: {
            "id": 1,
            "mode": "gemini",
            "passed": True,
            "issues": [],
            "tool_calls": 2,
            "model": "gemini-3.1-flash-lite",
            "model_calls": 2,
            "input_tokens": 500,
            "output_tokens": 100,
            "total_tokens": 600,
            "fallback_used": False,
            "execution_mode": "gemini",
            "latency_ms": 500.0,
        }
    }
    _, gsum = evaluate.build_summary("gemini", [{"id": 1}], gem_cp, quota_blocked=0)
    assert gsum["estimated_cost_usd"] is None
    assert gsum["cost_status"] == "pricing_not_configured_cannot_verify"
