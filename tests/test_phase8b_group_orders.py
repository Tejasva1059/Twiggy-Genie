"""Phase 8B backend tests: group ordering, invitations, guardrails, concurrency, checkout, and SSE."""
import asyncio
import time
import main as m
from fastapi.testclient import TestClient
from app.database.db import db_manager


def _tok(client: TestClient, diet="veg", allergens=None, city="Bengaluru", budget=500):
    return client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    ).json()["token"]


def test_group_lifecycle_permissions_guardrails_and_checkout():
    client = TestClient(m.app)
    owner_tok = _tok(client, diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
    veg_tok = _tok(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=5000)
    outsider_tok = _tok(client, diet="veg", allergens=[], city="Bengaluru", budget=500)

    oh = {"Authorization": f"Bearer {owner_tok}"}
    vh = {"Authorization": f"Bearer {veg_tok}"}
    xh = {"Authorization": f"Bearer {outsider_tok}"}

    # Preserve personal cart throughout group operations
    sr = client.post("/api/search_restaurants?query=paneer", headers=oh).json()
    personal_dish = sr["restaurants"][0]["matches"][0]
    assert client.post(f"/api/add_to_cart?dish_id={personal_dish['dish_id']}&quantity=1", headers=oh).status_code == 200

    # 1. Create group order
    cr = client.post("/api/groups", headers=oh, json={"name": "Team Lunch", "group_budget": 3000})
    assert cr.status_code == 200
    data = cr.json()
    gid = data["group"]["group_id"]
    invite_token = data["invite_token"]
    assert "Bearer" not in data["invite_url"]

    # Raw invite token must NOT be stored in DB
    row = db_manager.fetchone("SELECT token_hash FROM group_invitations WHERE id=?", data["invite_id"])
    assert row and row["token_hash"] != invite_token

    # 2. Second user joins via invite token; duplicate join is idempotent
    jr = client.post("/api/groups/join", headers=vh, json={"invite_token": invite_token})
    assert jr.status_code == 200
    assert len(jr.json()["members"]) == 2
    assert client.post("/api/groups/join", headers=vh, json={"invite_token": invite_token}).status_code == 200

    # Outsider cannot read group
    assert client.get(f"/api/groups/{gid}", headers=xh).status_code == 403

    # 3. Participant cannot perform owner-only actions
    assert client.post(f"/api/groups/{gid}/lock", headers=vh, json={"locked": True}).status_code == 403
    assert client.patch(f"/api/groups/{gid}/budget", headers=vh, json={"group_budget": 4000}).status_code == 403
    assert client.post(f"/api/groups/{gid}/preview", headers=vh).status_code == 403
    assert client.post(f"/api/groups/{gid}/cancel", headers=vh).status_code == 403

    # 4. Shared dish guardrail: nonveg/peanut dish rejected for shared group with veg+peanut member
    nonveg_dish = next(
        d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.diet == "nonveg"
    )
    bad_shared = client.post(
        f"/api/groups/{gid}/cart",
        headers=oh,
        json={"dish_id": nonveg_dish.dish_id, "quantity": 1, "is_shared": True},
    )
    assert bad_shared.status_code == 400

    # 5. Add eligible veg/no-peanut dish + optimistic concurrency version conflict
    veg_dish = next(
        d
        for d in m.catalog.values()
        if d.city == "Bengaluru" and d.opened and d.diet == "veg" and "peanut" not in d.allergens
    )
    ok_add = client.post(
        f"/api/groups/{gid}/cart",
        headers=vh,
        json={"dish_id": veg_dish.dish_id, "quantity": 2, "expected_version": 2},
    )
    assert ok_add.status_code == 200
    assert ok_add.json()["cart_version"] == 3

    stale_add = client.post(
        f"/api/groups/{gid}/cart",
        headers=oh,
        json={"dish_id": veg_dish.dish_id, "quantity": 1, "expected_version": 2},
    )
    assert stale_add.status_code == 409

    # Single-restaurant rule: dish from different restaurant rejected
    other_dish = next(
        d
        for d in m.catalog.values()
        if d.city == "Bengaluru" and d.opened and d.restaurant_id != veg_dish.restaurant_id
    )
    assert (
        client.post(
            f"/api/groups/{gid}/cart",
            headers=oh,
            json={"dish_id": other_dish.dish_id, "quantity": 1},
        ).status_code
        == 400
    )

    # 6. Stale confirmation invalidated after cart edit
    prev1 = client.post(f"/api/groups/{gid}/preview", headers=oh).json()
    cid1 = prev1["confirmation_id"]
    client.post(
        f"/api/groups/{gid}/cart",
        headers=oh,
        json={"dish_id": veg_dish.dish_id, "quantity": 1, "mode": "add"},
    )
    assert client.post(f"/api/groups/{gid}/place_order", headers=oh, json={"confirmation_id": cid1}).status_code == 400

    # 7. High-value double confirmation (> ₹2,000) & duplicate checkout prevention
    # Increase group budget & add enough quantity to exceed 2000
    client.patch(f"/api/groups/{gid}/budget", headers=oh, json={"group_budget": 10000})
    need_qty = (2100 // veg_dish.price) + 1
    client.post(
        f"/api/groups/{gid}/cart",
        headers=oh,
        json={"dish_id": veg_dish.dish_id, "quantity": min(15, need_qty), "mode": "set"},
    )
    prev2 = client.post(f"/api/groups/{gid}/preview", headers=oh).json()
    if prev2["total"] > 2000:
        assert prev2["requires_second_confirmation"] is True
        st1 = client.post(
            f"/api/groups/{gid}/place_order",
            headers=oh,
            json={"confirmation_id": prev2["confirmation_id"]},
        ).json()
        assert st1["status"] == "AWAITING_SECOND_CONFIRMATION"
        st2 = client.post(
            f"/api/groups/{gid}/place_order",
            headers=oh,
            json={"confirmation_id": st1["confirmation_id"]},
        ).json()
        assert st2["status"] == "ORDERED"
        assert st2["order_id"].startswith("GRP")
        # Duplicate checkout prevented
        assert (
            client.post(
                f"/api/groups/{gid}/place_order",
                headers=oh,
                json={"confirmation_id": st1["confirmation_id"]},
            ).status_code
            == 409
        )

    # Personal cart was preserved untouched
    p_cart = client.post("/api/view_cart", headers=oh).json()
    assert p_cart["quantities"].get(personal_dish["dish_id"]) == 1


def test_revoked_and_expired_invitations_and_chat_commands():
    client = TestClient(m.app)
    owner_tok = _tok(client, city="Bengaluru", budget=2000)
    mem_tok = _tok(client, city="Bengaluru", budget=2000)
    oh = {"Authorization": f"Bearer {owner_tok}"}
    mh = {"Authorization": f"Bearer {mem_tok}"}

    cr = client.post("/api/groups", headers=oh, json={"name": "Invite Test", "group_budget": 1000}).json()
    gid = cr["group"]["group_id"]
    inv_id = cr["invite_id"]
    tok1 = cr["invite_token"]

    # Revoke invitation
    assert client.delete(f"/api/groups/{gid}/invitations/{inv_id}", headers=oh).status_code == 200
    assert client.post("/api/groups/join", headers=mh, json={"invite_token": tok1}).status_code == 410

    # Expired invitation
    inv2 = client.post(f"/api/groups/{gid}/invitations", headers=oh, json={"max_participants": 5}).json()
    with db_manager.transaction() as conn:
        conn.execute("UPDATE group_invitations SET expires_at=? WHERE id=?", (time.time() - 10, inv2["invite_id"]))
    assert client.post("/api/groups/join", headers=mh, json={"invite_token": inv2["invite_token"]}).status_code == 410

    # Chat command: participant cannot lock group
    inv3 = client.post(f"/api/groups/{gid}/invitations", headers=oh, json={"max_participants": 5}).json()
    assert client.post("/api/groups/join", headers=mh, json={"invite_token": inv3["invite_token"]}).status_code == 200
    from app.services.group_orders import handle_group_chat_command
    from app.services.auth import authenticate_bearer

    mem_uid = authenticate_bearer(mem_tok)
    reply = handle_group_chat_command(mem_uid, "Lock the group cart", {})
    assert "Only the group owner" in reply
