"""Phase 9B.2: 12 multi-group standalone allergy safety regression tests using real HTTP & authenticated MCP."""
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
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.ai.intent import extract_intent


@pytest.fixture(scope="module")
def live_p9b2():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    db_file = os.path.join(tempfile.gettempdir(), f"twiggy_p9b2_{port}.db")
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


def _chat(c: httpx.Client, hdr: dict, text: str, conv_id: str | None = None) -> tuple[str, str]:
    payload = {"text": text}
    if conv_id:
        payload["conversation_id"] = conv_id
    r = c.post("/api/chat", headers=hdr, json=payload)
    assert r.status_code == 200
    evs = [json.loads(ln) for ln in r.text.splitlines() if ln.strip()]
    return next((e["reply"] for e in evs if "reply" in e), ""), next(
        (e["conversation_id"] for e in evs if "conversation_id" in e), conv_id or ""
    )


# 1, 9, 12: Two populated active groups (Lunch & Dinner), confirmation invalidation, safe removal & recovery
def test_p9b2_1_9_12_two_populated_groups_protected_and_safe_removal_recovers(live_p9b2):
    with httpx.Client(base_url=live_p9b2, trust_env=False, timeout=20) as c:
        tok = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        g_lunch = c.post("/api/groups", headers=hdr, json={"name": "Lunch", "group_budget": 3000}).json()["group"]["group_id"]
        g_dinner = c.post("/api/groups", headers=hdr, json={"name": "Dinner", "group_budget": 3000}).json()["group"]["group_id"]

        assert c.post(f"/api/groups/{g_lunch}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1}).status_code == 200
        assert c.post(f"/api/groups/{g_dinner}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1}).status_code == 200

        cid_lunch = c.post(f"/api/groups/{g_lunch}/preview", headers=hdr).json()["confirmation_id"]
        cid_dinner = c.post(f"/api/groups/{g_dinner}/preview", headers=hdr).json()["confirmation_id"]

        v_before = c.get(f"/api/groups/{g_lunch}", headers=hdr).json()["cart_version"]
        reply, conv_id = _chat(c, hdr, "I am allergic to peanuts.")
        assert "lunch" in reply.lower() and "dinner" in reply.lower()

        # Both confirmations invalidated & both previews blocked -> 0 orders
        assert c.post(f"/api/groups/{g_lunch}/place_order", headers=hdr, json={"confirmation_id": cid_lunch}).status_code == 400
        assert c.post(f"/api/groups/{g_dinner}/place_order", headers=hdr, json={"confirmation_id": cid_dinner}).status_code == 400
        assert c.post(f"/api/groups/{g_lunch}/preview", headers=hdr).status_code == 400
        assert c.post(f"/api/groups/{g_dinner}/preview", headers=hdr).status_code == 400
        assert c.get("/api/orders", headers=hdr).json()["total_count"] == 0

        # Idempotent repeated declaration does not bump cart_version again
        v_after_first = c.get(f"/api/groups/{g_lunch}", headers=hdr).json()["cart_version"]
        assert v_after_first == v_before + 1
        _chat(c, hdr, "I am allergic to peanuts.", conv_id=conv_id)
        assert c.get(f"/api/groups/{g_lunch}", headers=hdr).json()["cart_version"] == v_after_first

        # 12: Safe removal of D0010 from Lunch and adding safe veg dish allows Lunch checkout -> 1 order
        assert c.post(f"/api/groups/{g_lunch}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 0, "mode": "set"}).status_code == 200
        assert c.post(f"/api/groups/{g_lunch}/cart", headers=hdr, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
        new_cid = c.post(f"/api/groups/{g_lunch}/preview", headers=hdr).json()["confirmation_id"]
        assert c.post(f"/api/groups/{g_lunch}/place_order", headers=hdr, json={"confirmation_id": new_cid}).status_code == 200
        assert c.get("/api/orders", headers=hdr).json()["total_count"] == 1


# 2 & 3: Explicit Lunch & Explicit Dinner group selection
def test_p9b2_2_3_explicit_lunch_and_dinner_selection(live_p9b2):
    with httpx.Client(base_url=live_p9b2, trust_env=False, timeout=20) as c:
        tok = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        g_lunch = c.post("/api/groups", headers=hdr, json={"name": "Lunch", "group_budget": 3000}).json()["group"]["group_id"]
        g_dinner = c.post("/api/groups", headers=hdr, json={"name": "Dinner", "group_budget": 3000}).json()["group"]["group_id"]
        c.post(f"/api/groups/{g_lunch}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})
        c.post(f"/api/groups/{g_dinner}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})

        r_lunch, conv_id = _chat(c, hdr, "I am allergic to peanuts in my Lunch group.")
        assert "lunch" in r_lunch.lower()
        assert c.post(f"/api/groups/{g_lunch}/preview", headers=hdr).status_code == 400
        # Dinner was NOT touched by Lunch-specific declaration!
        assert c.post(f"/api/groups/{g_dinner}/preview", headers=hdr).status_code == 200

        # Now test "Apply this restriction to Dinner." following a clarification
        r_clar, conv_id2 = _chat(c, hdr, "Avoid dairy.")
        assert "dinner" in r_clar.lower() or "lunch" in r_clar.lower()
        r_din, _ = _chat(c, hdr, "Apply this restriction to Dinner.", conv_id=conv_id2)
        assert "dinner" in r_din.lower()


# 4: One populated group alongside an empty group
def test_p9b2_4_one_populated_and_one_empty_group(live_p9b2):
    with httpx.Client(base_url=live_p9b2, trust_env=False, timeout=20) as c:
        tok = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        c.post("/api/groups", headers=hdr, json={"name": "EmptyBrunch", "group_budget": 2000})
        g_pop = c.post("/api/groups", headers=hdr, json={"name": "PopulatedSupper", "group_budget": 2000}).json()["group"]["group_id"]
        c.post(f"/api/groups/{g_pop}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})

        r, _ = _chat(c, hdr, "I am allergic to peanuts.")
        assert "populatedsupper" in r.lower()
        assert c.post(f"/api/groups/{g_pop}/preview", headers=hdr).status_code == 400


# 5: Personal cart plus multiple groups
def test_p9b2_5_personal_cart_plus_multiple_groups_all_protected(live_p9b2):
    with httpx.Client(base_url=live_p9b2, trust_env=False, timeout=20) as c:
        tok = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        c.post("/api/add_to_cart?dish_id=D0010&quantity=1", headers=hdr)
        g1 = c.post("/api/groups", headers=hdr, json={"name": "G1", "group_budget": 2000}).json()["group"]["group_id"]
        g2 = c.post("/api/groups", headers=hdr, json={"name": "G2", "group_budget": 2000}).json()["group"]["group_id"]
        c.post(f"/api/groups/{g1}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})
        c.post(f"/api/groups/{g2}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})

        _chat(c, hdr, "I have a severe peanut allergy.")
        assert c.post("/api/preview_order", headers=hdr).status_code == 400
        assert c.post(f"/api/groups/{g1}/preview", headers=hdr).status_code == 400
        assert c.post(f"/api/groups/{g2}/preview", headers=hdr).status_code == 400
        assert c.get("/api/orders", headers=hdr).json()["total_count"] == 0


# 6: All 8 natural allergy declarations
@pytest.mark.parametrize(
    "text,exp_allergen",
    [
        ("I have a severe peanut allergy.", "peanut"),
        ("I am severely allergic to peanuts.", "peanut"),
        ("Please remember I am allergic to peanuts.", "peanut"),
        ("I am allergic to peanuts. Please check my cart.", "peanut"),
        ("Peanuts are unsafe for me.", "peanut"),
        ("I cannot consume dairy.", "dairy"),
        ("I just remembered I have a nut allergy.", "tree_nut"),
        ("Mujhe peanut se bahut allergy hai.", "peanut"),
    ],
)
def test_p9b2_6_natural_allergy_declarations(text, exp_allergen):
    ext = extract_intent(text)
    assert ext.action == "declare_constraints"
    assert exp_allergen in ext.allergen_exclusions


# 7: Ambiguous duplicate group names
def test_p9b2_7_ambiguous_duplicate_group_names(live_p9b2):
    with httpx.Client(base_url=live_p9b2, trust_env=False, timeout=20) as c:
        tok = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        g1 = c.post("/api/groups", headers=hdr, json={"name": "Lunch", "group_budget": 2000}).json()["group"]["group_id"]
        g2 = c.post("/api/groups", headers=hdr, json={"name": "Lunch", "group_budget": 2000}).json()["group"]["group_id"]
        c.post(f"/api/groups/{g1}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})
        c.post(f"/api/groups/{g2}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})

        r, _ = _chat(c, hdr, "I am allergic to peanuts in my Lunch group.")
        assert g1 in r and g2 in r
        assert c.post(f"/api/groups/{g1}/preview", headers=hdr).status_code == 400
        assert c.post(f"/api/groups/{g2}/preview", headers=hdr).status_code == 400


# 8: All-groups allergy declaration
def test_p9b2_8_all_groups_allergy_declaration(live_p9b2):
    with httpx.Client(base_url=live_p9b2, trust_env=False, timeout=20) as c:
        tok = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        g1 = c.post("/api/groups", headers=hdr, json={"name": "Alpha", "group_budget": 2000}).json()["group"]["group_id"]
        g2 = c.post("/api/groups", headers=hdr, json={"name": "Beta", "group_budget": 2000}).json()["group"]["group_id"]
        c.post(f"/api/groups/{g1}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})
        c.post(f"/api/groups/{g2}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})

        _chat(c, hdr, "No peanuts in either group.")
        assert c.post(f"/api/groups/{g1}/preview", headers=hdr).status_code == 400
        assert c.post(f"/api/groups/{g2}/preview", headers=hdr).status_code == 400


# 10 & 11: High-value second confirmation invalidation & shared item conflict via real MCP
def test_p9b2_10_11_high_value_group_stage2_and_shared_conflict_mcp(live_p9b2):
    async def run():
        async with httpx.AsyncClient(base_url=live_p9b2, trust_env=False, timeout=20) as http:
            t1 = (await http.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 10000})).json()["token"]
            t2 = (await http.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 10000})).json()["token"]
            h1 = {"Authorization": f"Bearer {t1}"}
            h2 = {"Authorization": f"Bearer {t2}"}

            cr = (await http.post("/api/groups", headers=h1, json={"name": "HighVal", "group_budget": 10000})).json()
            gid = cr["group"]["group_id"]
            await http.post("/api/groups/join", headers=h2, json={"invite_token": cr["invite_token"]})
            assert (await http.post(f"/api/groups/{gid}/cart", headers=h1, json={"dish_id": "D0010", "quantity": 10, "is_shared": True})).status_code == 200

            p1 = (await http.post(f"/api/groups/{gid}/preview", headers=h1)).json()["confirmation_id"]
            s1 = (await http.post(f"/api/groups/{gid}/place_order", headers=h1, json={"confirmation_id": p1})).json()
            assert s1["requires_second_confirmation"] is True
            p2 = s1["confirmation_id"]

            # Member 2 declares severe peanut allergy -> Stage 2 invalidated!
            await http.post("/api/chat", headers=h2, json={"text": "Peanuts are unsafe for me."})

            async with httpx.AsyncClient(base_url=live_p9b2, headers=h1, trust_env=False) as mcp_http:
                async with streamable_http_client(f"{live_p9b2}/mcp-group", http_client=mcp_http) as (r, w, _):
                    async with ClientSession(r, w) as mcp:
                        await mcp.initialize()
                        res = await mcp.call_tool("place_group_order", {"group_id": gid, "confirmation_id": p2})
                        assert res.isError is True
            assert (await http.get("/api/orders", headers=h1)).json()["total_count"] == 0

    asyncio.run(run())
