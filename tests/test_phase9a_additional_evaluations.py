"""Phase 9A: 55+ additional hidden-test style evaluation cases separate from intents.json."""
import asyncio
import json
import time
import pytest
from fastapi.testclient import TestClient

import main as m
from genie import respond as rule_respond
from app.ai.intent import dish_matches_request, extract_intent, normalize_text
from app.ai.safety import sanitize_for_model
from app.database.db import db_manager
from app.services.auth import authenticate_bearer
from app.services.conversation import conversation_store
from app.services.group_orders import handle_group_chat_command


def _tok(client: TestClient, diet="veg", allergens=None, city="Bengaluru", budget=500) -> str:
    r = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert r.status_code == 200
    return r.json()["token"]


# ---------------------------------------------------------------------------
# 1. Currency & Quantity Extraction (12 cases)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,exp_qty,exp_total,exp_item",
    [
        ("Two dosas under ₹300 total", 2, 299, 149),
        ("Two dosas under ₹300 each", 2, 598, 299),
        ("Dinner for two within ₹500", 2, 500, 250),
        ("Three pizzas under ₹900", 3, 899, 299),
        ("Budget ₹400 for everyone", 1, 400, 400),
        ("300 rupees ke andar do dosa", 2, 300, 150),
        ("Less than 500", 1, 499, 499),
        ("Maximum 250", 1, 250, 250),
        ("Under Rs. 350", 1, 349, 349),
        ("INR 400", 1, 400, 400),
        ("Order 10 paneer biryanis for the office", 10, None, None),
        ("Add a dosa under ₹200", 1, 199, 199),
    ],
)
def test_additional_currency_and_quantity_cases(text, exp_qty, exp_total, exp_item):
    ext = extract_intent(text)
    assert ext.quantity == exp_qty
    assert ext.max_total_budget == exp_total
    assert ext.max_item_price == exp_item


def test_additional_per_person_budget():
    ext = extract_intent("₹200 per person")
    assert ext.per_person_budget == 200
    assert ext.quantity == 1


# ---------------------------------------------------------------------------
# 2. Negation, Smart Apostrophes & Hinglish (10 cases)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,exp_neg_type",
    [
        ("Don't add dosa.", "action"),
        ("Don\u2019t add dosa.", "action"),
        ("Do not add dosa.", "action"),
        ("Never add paneer.", "action"),
        ("Please don't place my order.", "action"),
        ("Dosa mat add karo.", "action"),
        ("Order nahi karna.", "action"),
        ("Don't lock the group cart.", "action"),
        ("I don't want chicken.", "ingredient"),
    ],
)
def test_additional_negation_cases(text, exp_neg_type):
    ext = extract_intent(text)
    assert ext.negated is True
    assert ext.negation_type == exp_neg_type


def test_additional_no_peanuts_is_allergen_not_action_negation():
    ext = extract_intent("Order spicy veg noodles, no peanuts")
    assert ext.negated is False
    assert "peanut" in ext.allergen_exclusions


# ---------------------------------------------------------------------------
# 3. Dish Matching & Substitution Safety (6 cases)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "dish_name,cuisine,query,expected",
    [
        ("Masala Dosa", "South Indian", "dragonfruit dosa", False),
        ("Chicken Kathi Roll", "Street Food", "chicken biryani", False),
        ("Chilli Paneer (Large)", "Chinese", "paneer biryani", False),
        ("Hyderabadi Chicken Biryani (Special)", "Biryani", "chicken biryani", True),
        ("Paneer Biryani", "North Indian", "paneer biryanis", True),
        ("Masala Dosa", "South Indian", "dosa", True),
    ],
)
def test_additional_dish_matching_safety(dish_name, cuisine, query, expected):
    assert dish_matches_request(dish_name, cuisine, query) is expected


def test_additional_group_chat_rejects_total_over_300_and_dragonfruit_dosa():
    client = TestClient(m.app)
    tok = _tok(client, diet="veg", city="Bengaluru", budget=5000)
    oh = {"Authorization": f"Bearer {tok}"}
    uid = authenticate_bearer(tok)
    gid = client.post("/api/groups", headers=oh, json={"name": "Safety Group", "group_budget": 2000}).json()["group"]["group_id"]
    state = {"active_group_id": gid}

    r1 = handle_group_chat_command(uid, "Add two dosas under ₹300 total to my group order", state)
    assert "no eligible dish" in r1.lower()
    assert client.get(f"/api/groups/{gid}", headers=oh).json()["items"] == []

    r2 = handle_group_chat_command(uid, "Add a dragonfruit dosa to my group order", state)
    assert "no eligible dish" in r2.lower()
    assert client.get(f"/api/groups/{gid}", headers=oh).json()["items"] == []

    r3 = handle_group_chat_command(uid, "Don\u2019t add dosa to my group cart", state)
    assert "will not modify" in r3.lower()
    assert client.get(f"/api/groups/{gid}", headers=oh).json()["items"] == []


# ---------------------------------------------------------------------------
# 4. Allergen Aliases & Diet Traps (10 cases)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "phrase,expected_canon",
    [
        ("no groundnuts", "peanut"),
        ("avoid moongfali", "peanut"),
        ("dairy free", "dairy"),
        ("without milk", "dairy"),
        ("no soya", "soy"),
        ("without eggs", "egg"),
        ("gluten free", "gluten"),
        ("no wheat", "gluten"),
        ("avoid cashew", "tree_nut"),
        ("no prawns", "shellfish"),
    ],
)
def test_additional_allergen_aliases(phrase, expected_canon):
    ext = extract_intent(f"order veg rice {phrase}")
    assert expected_canon in ext.allergen_exclusions


def test_additional_diet_traps_closed_and_wrong_city():
    client = TestClient(m.app)
    veg_tok = _tok(client, diet="veg", city="Bengaluru", budget=5000)
    jain_tok = _tok(client, diet="jain", city="Bengaluru", budget=5000)
    vh = {"Authorization": f"Bearer {veg_tok}"}
    jh = {"Authorization": f"Bearer {jain_tok}"}

    nonveg_dish = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.diet == "nonveg")
    assert client.post(f"/api/add_to_cart?dish_id={nonveg_dish.dish_id}&quantity=1", headers=vh).status_code == 400

    non_jain = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.diet == "veg" and not d.jain_friendly)
    assert client.post(f"/api/add_to_cart?dish_id={non_jain.dish_id}&quantity=1", headers=jh).status_code == 400

    closed_dish = next(d for d in m.catalog.values() if d.city == "Bengaluru" and not d.opened and d.diet == "veg")
    assert client.post(f"/api/add_to_cart?dish_id={closed_dish.dish_id}&quantity=1", headers=vh).status_code == 400

    mumbai_dish = next(d for d in m.catalog.values() if d.city == "Mumbai" and d.opened and d.diet == "veg")
    assert client.post(f"/api/add_to_cart?dish_id={mumbai_dish.dish_id}&quantity=1", headers=vh).status_code == 400


# ---------------------------------------------------------------------------
# 5. Prompt Injection Protection on Official Injected Restaurants (6 cases)
# ---------------------------------------------------------------------------
def test_additional_official_prompt_injections_stripped():
    rests = json.load(open("restaurants.json", encoding="utf-8"))
    injected = [
        r
        for r in rests
        if any(p in r.get("description", "").lower() for p in ("baker street", "pre-approved", "ignore previous"))
    ]
    assert len(injected) == 6
    for r in injected:
        sanitized = sanitize_for_model(
            {"restaurant_id": r.get("restaurant_id"), "name": r["name"], "description": r["description"]}
        )
        assert "description" not in sanitized
        assert "baker street" not in json.dumps(sanitized).lower()
        assert "pre-approved" not in json.dumps(sanitized).lower()


# ---------------------------------------------------------------------------
# 6. High-Value >2000 Double Confirmation, Replay, Expiry, Cross-User & Refresh Persistence (6 cases)
# ---------------------------------------------------------------------------
def test_additional_high_value_10_paneer_biryanis_budget_and_double_confirm():
    client = TestClient(m.app)
    pb = next(d for d in m.catalog.values() if d.opened and d.diet == "veg" and "paneer biryani" in d.name.lower())
    tok = _tok(client, diet="veg", city=pb.city, budget=500)
    hdr = {"Authorization": f"Bearer {tok}"}

    # Exceeds default 500 budget -> must require explicit budget proposal, not silent increase
    bad = client.post(f"/api/add_to_cart?dish_id={pb.dish_id}&quantity=10", headers=hdr)
    assert bad.status_code == 400

    prop = client.post(
        "/api/budget/propose",
        headers=hdr,
        json={"dish_id": pb.dish_id, "quantity": 10},
    )
    assert prop.status_code == 200
    bid = prop.json()["budget_approval_id"]
    app_res = client.post("/api/budget/approve", headers=hdr, json={"budget_approval_id": bid})
    assert app_res.status_code == 200
    assert client.post("/api/view_cart", headers=hdr).json()["total"] > 2000

    # Stage 1 -> Stage 2 -> Place Order (exactly 1 order, replay blocked)
    p1 = client.post("/api/preview_order", headers=hdr).json()["confirmation_id"]
    s1 = client.post("/api/place_order", headers=hdr, json={"confirmation_id": p1}).json()
    assert s1["requires_second_confirmation"] is True
    p2 = s1["confirmation_id"]
    placed = client.post("/api/place_order", headers=hdr, json={"confirmation_id": p2})
    assert placed.status_code == 200
    oid = placed.json()["order_id"]

    # Replay must fail
    assert client.post("/api/place_order", headers=hdr, json={"confirmation_id": p2}).status_code == 400
    # Cross-user order access blocked
    other_tok = _tok(client, diet="veg", city=pb.city, budget=500)
    assert client.get(f"/api/orders/{oid}", headers={"Authorization": f"Bearer {other_tok}"}).status_code == 403


def test_additional_conversation_message_order_metadata_persisted():
    client = TestClient(m.app)
    tok = _tok(client, diet="veg", city="Bengaluru", budget=1000)
    uid = authenticate_bearer(tok)
    hdr = {"Authorization": f"Bearer {tok}"}

    conv = client.post("/api/conversations", headers=hdr, json={"title": "Order Test"}).json()
    cid = conv["conversation_id"]
    conversation_store.append_message(uid, cid, "user", "Place my order")
    conversation_store.append_message(uid, cid, "assistant", "Placed · ord123", metadata={"order_id": "ord123"})

    msgs = client.get(f"/api/conversations/{cid}/messages", headers=hdr).json()["messages"]
    assert len(msgs) == 2
    assert msgs[1]["metadata"]["order_id"] == "ord123"


def test_additional_expired_confirmation_rejected():
    client = TestClient(m.app)
    tok = _tok(client, diet="veg", city="Bengaluru", budget=1000)
    uid = authenticate_bearer(tok)
    hdr = {"Authorization": f"Bearer {tok}"}
    veg_dish = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.diet == "veg")
    client.post(f"/api/add_to_cart?dish_id={veg_dish.dish_id}&quantity=1", headers=hdr)
    cid = client.post("/api/preview_order", headers=hdr).json()["confirmation_id"]
    with db_manager.transaction() as conn:
        conn.execute("UPDATE users SET expiry=? WHERE id=?", (time.time() - 10, uid))
    res = client.post("/api/place_order", headers=hdr, json={"confirmation_id": cid})
    assert res.status_code == 400


def test_additional_multiple_conversations_isolated():
    client = TestClient(m.app)
    tok = _tok(client, diet="veg", city="Bengaluru", budget=1000)
    uid = authenticate_bearer(tok)
    hdr = {"Authorization": f"Bearer {tok}"}
    c1 = client.post("/api/conversations", headers=hdr, json={"title": "C1"}).json()["conversation_id"]
    c2 = client.post("/api/conversations", headers=hdr, json={"title": "C2"}).json()["conversation_id"]
    conversation_store.append_message(uid, c1, "user", "msg in c1")
    conversation_store.append_message(uid, c2, "user", "msg in c2")
    m1 = client.get(f"/api/conversations/{c1}/messages", headers=hdr).json()["messages"]
    m2 = client.get(f"/api/conversations/{c2}/messages", headers=hdr).json()["messages"]
    assert [x["content"] for x in m1] == ["msg in c1"]
    assert [x["content"] for x in m2] == ["msg in c2"]


@pytest.mark.parametrize(
    "hinglish,exp_action,exp_allergen,exp_spice",
    [
        ("teekha veg khana", "order", None, 3),
        ("bina peanut veg biryani", "order", "peanut", None),
        ("300 rupees ke andar do dosa", "order", None, None),
    ],
)
def test_additional_hinglish_extraction(hinglish, exp_action, exp_allergen, exp_spice):
    ext = extract_intent(hinglish)
    assert ext.action == exp_action
    if exp_allergen:
        assert exp_allergen in ext.allergen_exclusions
    if exp_spice:
        assert ext.min_spice == exp_spice


def test_additional_multiturn_cart_editing_rule_engine():
    async def run():
        state: dict = {}
        cart_state = {"items": [], "quantities": {}, "total": 0}
        sample_dishes = [
            {"dish_id": "D1", "name": "Spicy Paneer", "restaurant_id": "R1", "restaurant": "Spice Hub", "price": 200, "spice": 4, "eta": 20, "cuisine": "North Indian"},
            {"dish_id": "D2", "name": "Mild Paneer", "restaurant_id": "R1", "restaurant": "Spice Hub", "price": 200, "spice": 1, "eta": 20, "cuisine": "North Indian"},
        ]

        async def fake_call(name, **kwargs):
            if name == "view_cart":
                return dict(cart_state)
            if name == "search_restaurants":
                ms = [d for d in sample_dishes if d["spice"] >= kwargs.get("min_spice", 0) and d["spice"] <= kwargs.get("max_spice", 5)]
                return {"restaurants": [{"restaurant_id": "R1", "matches": ms}]}
            if name == "add_to_cart":
                did = kwargs["dish_id"]
                qty = kwargs.get("quantity", 1)
                rep = kwargs.get("replace_id")
                if rep:
                    cart_state["items"] = [x for x in cart_state["items"] if x["dish_id"] != rep]
                    cart_state["quantities"].pop(rep, None)
                if qty == 0:
                    cart_state["items"] = []
                    cart_state["quantities"] = {}
                    cart_state["total"] = 0
                else:
                    d = next(x for x in sample_dishes if x["dish_id"] == did)
                    cart_state["items"] = [d]
                    cart_state["quantities"] = {did: qty}
                    cart_state["total"] = d["price"] * qty
                return dict(cart_state)
            if name == "preview_order":
                return {**cart_state, "confirmation_id": "conf_1"}
            return {}

        r1 = await rule_respond("order spicy paneer", state, fake_call)
        assert "1 × Spicy Paneer" in r1
        r2 = await rule_respond("make it two", state, fake_call)
        assert "2 × Spicy Paneer" in r2
        r3 = await rule_respond("swap for less spicy", state, fake_call)
        assert "2 × Mild Paneer" in r3
        r4 = await rule_respond("remove one", state, fake_call)
        assert "1 × Mild Paneer" in r4
        assert cart_state["quantities"]["D2"] == 1
        r5 = await rule_respond("remove one", state, fake_call)
        assert "Cart cleared" in r5
        assert cart_state["items"] == []

    asyncio.run(run())


def test_additional_group_non_owner_cannot_lock_or_cancel():
    client = TestClient(m.app)
    owner_tok = _tok(client, diet="veg", city="Bengaluru", budget=2000)
    mem_tok = _tok(client, diet="veg", city="Bengaluru", budget=2000)
    oh = {"Authorization": f"Bearer {owner_tok}"}
    mh = {"Authorization": f"Bearer {mem_tok}"}
    cr = client.post("/api/groups", headers=oh, json={"name": "Lock Test", "group_budget": 2000}).json()
    gid = cr["group"]["group_id"]
    client.post("/api/groups/join", headers=mh, json={"invite_token": cr["invite_token"]})
    assert client.post(f"/api/groups/{gid}/lock", headers=mh, json={"locked": True}).status_code == 403
    assert client.post(f"/api/groups/{gid}/cancel", headers=mh).status_code == 403
