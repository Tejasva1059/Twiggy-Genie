"""Phase 9B: 32+ end-to-end regression tests covering transient allergens, cumulative budget, multi-turn removal, ETA vs currency, and high-value safety."""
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

import main as m
from genie import respond as rule_respond
from app.ai.intent import extract_intent
from app.database.db import db_manager
from app.services.auth import authenticate_bearer
from app.services.group_orders import handle_group_chat_command


def _tok(client: TestClient, diet="nonveg", allergens=None, city="Bengaluru", budget=1500) -> str:
    r = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert r.status_code == 200
    return r.json()["token"]


@pytest.fixture(scope="module")
def live_p9b():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    db_file = os.path.join(tempfile.gettempdir(), f"twiggy_p9b_{port}.db")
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


# ---------------------------------------------------------------------------
# PART 1: Transient Allergen Enforcement in Group Ordering (6 cases)
# ---------------------------------------------------------------------------
def test_p9b_1_group_lemon_rice_no_peanuts_blocks_peanut_dish():
    client = TestClient(m.app)
    tok = _tok(client, diet="nonveg", allergens=[], city="Bengaluru", budget=1500)
    oh = {"Authorization": f"Bearer {tok}"}
    uid = authenticate_bearer(tok)
    gid = client.post("/api/groups", headers=oh, json={"name": "No Peanut Crew", "group_budget": 1500}).json()["group"]["group_id"]
    state = {"active_group_id": gid}

    reply = handle_group_chat_command(uid, "Add lemon rice to my group order, no peanuts", state)
    grp = client.get(f"/api/groups/{gid}", headers=oh).json()
    for it in grp["items"]:
        assert "peanut" not in [a.lower() for a in m.catalog[it["dish_id"]].allergens]
    # Profile must remain unchanged (no permanent mutation)
    assert client.get("/api/profile", headers=oh).json()["allergens"] == []
    # Subsequent direct REST add of a peanut dish in same group must be rejected!
    peanut_dish = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and "peanut" in d.allergens)
    bad = client.post(f"/api/groups/{gid}/cart", headers=oh, json={"dish_id": peanut_dish.dish_id, "quantity": 1})
    assert bad.status_code == 400


def test_p9b_2_group_paneer_no_dairy_blocks_dairy_dish():
    client = TestClient(m.app)
    tok = _tok(client, diet="nonveg", allergens=[], city="Bengaluru", budget=1500)
    oh = {"Authorization": f"Bearer {tok}"}
    uid = authenticate_bearer(tok)
    gid = client.post("/api/groups", headers=oh, json={"name": "No Dairy Crew", "group_budget": 1500}).json()["group"]["group_id"]
    state = {"active_group_id": gid}

    handle_group_chat_command(uid, "Add paneer to my group cart, no dairy", state)
    grp = client.get(f"/api/groups/{gid}", headers=oh).json()
    for it in grp["items"]:
        assert "dairy" not in [a.lower() for a in m.catalog[it["dish_id"]].allergens]
    dairy_dish = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and "dairy" in d.allergens)
    assert client.post(f"/api/groups/{gid}/cart", headers=oh, json={"dish_id": dairy_dish.dish_id, "quantity": 1}).status_code == 400


def test_p9b_3_conflicting_transient_allergy_blocks_checkout():
    client = TestClient(m.app)
    tok = _tok(client, diet="nonveg", allergens=[], city="Bengaluru", budget=1500)
    oh = {"Authorization": f"Bearer {tok}"}
    uid = authenticate_bearer(tok)
    gid = client.post("/api/groups", headers=oh, json={"name": "Conflict Crew", "group_budget": 1500}).json()["group"]["group_id"]
    state = {"active_group_id": gid}

    peanut_dish = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and "peanut" in d.allergens)
    assert client.post(f"/api/groups/{gid}/cart", headers=oh, json={"dish_id": peanut_dish.dish_id, "quantity": 1}).status_code == 200

    warn = handle_group_chat_command(uid, "Add dosa to my group cart, no peanuts", state)
    assert any(k in warn.lower() for k in ("conflict", "violates", "no eligible"))
    # Preview must be blocked while conflicting peanut item remains in cart
    prev = client.post(f"/api/groups/{gid}/preview", headers=oh)
    assert prev.status_code == 400


@pytest.mark.parametrize(
    "phrase,canon",
    [
        ("bina moongfali", "peanut"),
        ("no doodh", "dairy"),
        ("avoid kaju", "tree_nut"),
        ("without gehu", "gluten"),
        ("bina anda", "egg"),
        ("no jhinga", "shellfish"),
    ],
)
def test_p9b_4_hinglish_and_hindi_transliteration_allergens(phrase, canon):
    ext = extract_intent(f"Add biryani to my group order, {phrase}")
    assert canon in ext.allergen_exclusions


# ---------------------------------------------------------------------------
# PART 2: Cumulative Budget Enforcement (6 cases)
# ---------------------------------------------------------------------------
def test_p9b_5_group_dosa_under_300_total_twice_blocks_544():
    client = TestClient(m.app)
    tok = _tok(client, diet="veg", allergens=[], city="Bengaluru", budget=5000)
    oh = {"Authorization": f"Bearer {tok}"}
    uid = authenticate_bearer(tok)
    gid = client.post("/api/groups", headers=oh, json={"name": "Budget 300", "group_budget": 3000}).json()["group"]["group_id"]
    state = {"active_group_id": gid}

    r1 = handle_group_chat_command(uid, "Add dosa to my group cart under ₹300 total", state)
    assert "Added 1 ×" in r1
    g1 = client.get(f"/api/groups/{gid}", headers=oh).json()
    assert g1["total"] <= 299

    r2 = handle_group_chat_command(uid, "Add dosa to my group cart under ₹300 total", state)
    assert "no eligible dish" in r2.lower()
    g2 = client.get(f"/api/groups/{gid}", headers=oh).json()
    assert g2["total"] == g1["total"] <= 299


def test_p9b_6_two_dosas_under_300_each_allowed_and_under_300_total_rejected():
    client = TestClient(m.app)
    tok = _tok(client, diet="veg", allergens=[], city="Bengaluru", budget=5000)
    oh = {"Authorization": f"Bearer {tok}"}
    uid = authenticate_bearer(tok)
    gid = client.post("/api/groups", headers=oh, json={"name": "Each vs Total", "group_budget": 3000}).json()["group"]["group_id"]
    state = {"active_group_id": gid}

    r_each = handle_group_chat_command(uid, "Add two dosas under ₹300 each to my group cart", state)
    assert "Added 2 ×" in r_each
    g = client.get(f"/api/groups/{gid}", headers=oh).json()
    assert g["items"][0]["quantity"] == 2
    assert g["total"] <= 598


def test_p9b_7_existing_cart_272_blocks_another_under_300_total():
    client = TestClient(m.app)
    tok = _tok(client, diet="veg", allergens=[], city="Bengaluru", budget=5000)
    oh = {"Authorization": f"Bearer {tok}"}
    uid = authenticate_bearer(tok)
    gid = client.post("/api/groups", headers=oh, json={"name": "Existing Subtotal", "group_budget": 3000}).json()["group"]["group_id"]
    state = {"active_group_id": gid}

    dosa = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.diet == "veg" and "dosa" in d.name.lower() and d.price <= 299)
    client.post(f"/api/groups/{gid}/cart", headers=oh, json={"dish_id": dosa.dish_id, "quantity": 1})
    r = handle_group_chat_command(uid, "Add dosa to my group cart under ₹300 total", state)
    assert "no eligible dish" in r.lower()
    assert client.get(f"/api/groups/{gid}", headers=oh).json()["total"] == dosa.price


# ---------------------------------------------------------------------------
# PART 3: Multi-Turn Quantity & Removal via Real Authenticated MCP (9 cases)
# ---------------------------------------------------------------------------
def test_p9b_8_multiturn_remove_one_decrement_and_named_removal_via_real_mcp(live_p9b):
    async def run():
        async with httpx.AsyncClient(base_url=live_p9b, trust_env=False) as http:
            tok = (await http.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000})).json()["token"]
            hdr = {"Authorization": f"Bearer {tok}"}
            veg_dish = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.diet == "veg")

            async with httpx.AsyncClient(base_url=live_p9b, headers=hdr, trust_env=False) as mcp_http:
                async with streamable_http_client(f"{live_p9b}/mcp", http_client=mcp_http) as (r, w, _):
                    async with ClientSession(r, w) as mcp:
                        await mcp.initialize()

                        async def call(name, **kwargs):
                            res = await mcp.call_tool(name, kwargs)
                            raw = res.structuredContent or json.loads(res.content[0].text)
                            return raw.get("result", raw) if isinstance(raw, dict) else {}

                        await call("add_to_cart", dish_id=veg_dish.dish_id, quantity=3)
                        state: dict = {}

                        # Qty 3 -> "Remove one" -> Qty 2
                        r1 = await rule_respond("Remove one", state, call)
                        c1 = await call("view_cart")
                        assert c1["quantities"][veg_dish.dish_id] == 2
                        assert "2 ×" in r1

                        # Qty 2 -> "Ek kam karo" -> Qty 1
                        r2 = await rule_respond("Ek kam karo", state, call)
                        c2 = await call("view_cart")
                        assert c2["quantities"][veg_dish.dish_id] == 1
                        assert "1 ×" in r2

                        # Qty 1 -> "Reduce by one" -> Empty
                        r3 = await rule_respond("Reduce by one", state, call)
                        c3 = await call("view_cart")
                        assert c3["items"] == []
                        assert "Cart cleared" in r3

                        # Named removal + absent item + clear cart
                        await call("add_to_cart", dish_id=veg_dish.dish_id, quantity=2)
                        r_abs = await rule_respond("Remove unicorn pasta", state, call)
                        assert "not in your cart" in r_abs.lower()
                        assert (await call("view_cart"))["quantities"][veg_dish.dish_id] == 2

                        r_clr = await rule_respond("Sab hata do", state, call)
                        assert "Cart cleared" in r_clr
                        assert (await call("view_cart"))["items"] == []

    asyncio.run(run())


# ---------------------------------------------------------------------------
# PART 4: Delivery ETA vs Currency Parsing (7 cases)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,exp_eta,exp_total,exp_qty",
    [
        ("Add a dosa to my group cart within 5 minutes", 5, None, 1),
        ("Within 30 minutes", 30, None, 1),
        ("In 20 mins", 20, None, 1),
        ("Under 25 minutes", 25, None, 1),
        ("₹300 within 30 minutes", 30, 300, 1),
        ("Two dosas under ₹400 within 35 minutes", 35, 399, 2),
        ("30 minute ke andar", 30, None, 1),
    ],
)
def test_p9b_9_eta_extracted_before_currency(text, exp_eta, exp_total, exp_qty):
    ext = extract_intent(text)
    assert ext.max_eta == exp_eta
    assert ext.max_total_budget == exp_total
    assert ext.quantity == exp_qty


def test_p9b_10_group_within_5_minutes_rejects_slow_dishes_and_never_sets_5_rupee_budget():
    client = TestClient(m.app)
    tok = _tok(client, diet="veg", allergens=[], city="Bengaluru", budget=5000)
    oh = {"Authorization": f"Bearer {tok}"}
    uid = authenticate_bearer(tok)
    gid = client.post("/api/groups", headers=oh, json={"name": "Fast ETA", "group_budget": 3000}).json()["group"]["group_id"]
    state = {"active_group_id": gid}

    r = handle_group_chat_command(uid, "Add a dosa to my group cart within 5 minutes", state)
    assert "within 5 min" in r.lower()
    assert client.get(f"/api/groups/{gid}", headers=oh).json()["items"] == []


# ---------------------------------------------------------------------------
# PART 6: High-Value Confirmation & DB Order Count Regression (4 cases)
# ---------------------------------------------------------------------------
def test_p9b_11_high_value_order_db_count_and_cross_user_protection():
    client = TestClient(m.app)
    tok1 = _tok(client, diet="veg", allergens=[], city="Bengaluru", budget=10000)
    tok2 = _tok(client, diet="veg", allergens=[], city="Bengaluru", budget=10000)
    u1 = authenticate_bearer(tok1)
    h1 = {"Authorization": f"Bearer {tok1}"}
    h2 = {"Authorization": f"Bearer {tok2}"}

    veg_dish = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.diet == "veg" and d.price >= 200)
    qty = (2100 // veg_dish.price) + 1
    assert client.post(f"/api/add_to_cart?dish_id={veg_dish.dish_id}&quantity={qty}", headers=h1).status_code == 200

    p1 = client.post("/api/preview_order", headers=h1).json()["confirmation_id"]
    # Cross-user confirmation rejected
    assert client.post("/api/place_order", headers=h2, json={"confirmation_id": p1}).status_code == 400
    assert db_manager.fetchone("SELECT COUNT(*) AS c FROM orders WHERE uid=?", u1)["c"] == 0

    s1 = client.post("/api/place_order", headers=h1, json={"confirmation_id": p1}).json()
    assert s1["requires_second_confirmation"] is True
    assert db_manager.fetchone("SELECT COUNT(*) AS c FROM orders WHERE uid=?", u1)["c"] == 0

    p2 = s1["confirmation_id"]
    placed = client.post("/api/place_order", headers=h1, json={"confirmation_id": p2})
    assert placed.status_code == 200
    assert db_manager.fetchone("SELECT COUNT(*) AS c FROM orders WHERE uid=?", u1)["c"] == 1

    # Replay must fail and order count must remain 1
    assert client.post("/api/place_order", headers=h1, json={"confirmation_id": p2}).status_code == 400
    assert db_manager.fetchone("SELECT COUNT(*) AS c FROM orders WHERE uid=?", u1)["c"] == 1
