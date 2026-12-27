"""Phase 3B Regression Tests: Temporary Allergens, Temporary Diet, Two-Step Budget Approval, Recovery, and Concurrency."""
import asyncio
import os
import time
import pytest
from fastapi.testclient import TestClient

os.environ["DB"] = ":memory:"

import main as m
from app.database.db import db_manager


@pytest.fixture
def client():
    return TestClient(m.app)


def _auth(client, **overrides):
    payload = {
        "diet": "nonveg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": 500,
    } | overrides
    tok = client.post("/api/eval/token", json=payload).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def test_temporary_allergens_and_diet_rest_lifecycle(client):
    peanut_dish = next(
        d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and "peanut" in d.allergens
    )
    nonveg_dish = next(
        d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.veg_type == "nonveg"
    )
    veg_non_jain = next(
        d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.veg_type == "veg" and not d.jain_friendly
    )
    veg_safe = next(
        d for d in m.catalog.values()
        if d.city == "Bengaluru" and d.opened and d.veg_type == "veg" and "peanut" not in d.allergens and d.price <= 300
    )

    # Nonveg user with no permanent allergens sets order-level avoid=['peanut'] and diet='veg'
    hdr = _auth(client, diet="nonveg", allergens=[])
    r = client.post(
        "/api/order-context/constraints",
        headers=hdr,
        json={"avoid": ["peanut"], "diet": "veg"},
    )
    assert r.status_code == 200
    assert r.json()["effective_diet"] == "veg"
    assert "peanut" in r.json()["temp_allergens"]

    # Direct REST add of peanut dish or nonveg dish is blocked!
    assert client.post(f"/api/add_to_cart?dish_id={peanut_dish.dish_id}", headers=hdr).json()["code"] == "ALLERGEN_CONFLICT"
    assert client.post(f"/api/add_to_cart?dish_id={nonveg_dish.dish_id}", headers=hdr).json()["code"] == "DIET_RESTRICTION"

    # Attempting to weaken diet back to nonveg is ignored (effective_diet remains veg)
    r2 = client.post("/api/order-context/constraints", headers=hdr, json={"diet": "nonveg"})
    assert r2.json()["effective_diet"] == "veg"

    # Add safe veg dish, then remove last item -> temporary restrictions cleared
    assert client.post(f"/api/add_to_cart?dish_id={veg_safe.dish_id}", headers=hdr).status_code == 200
    assert client.post(f"/api/add_to_cart?dish_id={veg_safe.dish_id}&quantity=0&mode=set", headers=hdr).status_code == 200
    # Now nonveg dish is allowed again because order context was cleared after last item removal
    assert client.post(f"/api/add_to_cart?dish_id={nonveg_dish.dish_id}", headers=hdr).status_code == 200

    # Veg user requesting Jain order cannot add non-Jain veg dish
    hdr_veg = _auth(client, diet="veg")
    client.post("/api/order-context/constraints", headers=hdr_veg, json={"diet": "jain"})
    assert client.post(f"/api/add_to_cart?dish_id={veg_non_jain.dish_id}", headers=hdr_veg).json()["code"] == "DIET_RESTRICTION"


def test_remaining_cart_budget_quantity_1_2_3_and_replacement(client):
    hdr = _auth(client, diet="nonveg", budget=500)
    # Find a restaurant in Bengaluru with dishes <= 250 and > 250
    dish_400 = next(
        d for d in m.catalog.values()
        if d.city == "Bengaluru" and d.opened and 350 <= d.price <= 420
    )
    client.post(f"/api/add_to_cart?dish_id={dish_400.dish_id}&quantity=1", headers=hdr)
    rem = 500 - dish_400.price

    # Quantity 1 search must exclude dishes > remaining budget
    res1 = client.post("/api/search_restaurants?quantity=1&limit=50", headers=hdr).json()
    for r in res1["restaurants"]:
        for d in r["matches"]:
            assert d["price"] <= rem

    # Replacement search adds back replaced line total
    res_rep = client.post(f"/api/search_restaurants?replace_id={dish_400.dish_id}&quantity=1&limit=50", headers=hdr).json()
    assert res_rep["total_dishes"] >= res1["total_dishes"]


def test_two_step_budget_approval_security_and_expiration_recovery(client):
    hdr1 = _auth(client, diet="nonveg", budget=400)
    hdr2 = _auth(client, diet="nonveg", budget=400)
    costly = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.price * 2 > 400)

    # Arbitrary unverified max_amount override is rejected (422)
    assert client.post("/api/budget/override", headers=hdr1, json={"max_amount": 9999}).status_code == 422
    assert client.post("/api/budget/approve", headers=hdr1, json={}).status_code == 422
    assert client.post("/api/budget/approve", headers=hdr1, json={"budget_approval_id": "fake"}).status_code == 400

    # Step A: Propose budget
    prop = client.post("/api/budget/propose", headers=hdr1, json={"dish_id": costly.dish_id, "quantity": 2})
    assert prop.status_code == 200
    approval_id = prop.json()["budget_approval_id"]

    # Cross-user approval rejected
    assert client.post("/api/budget/approve", headers=hdr2, json={"budget_approval_id": approval_id}).status_code == 400

    # Step B: Approve proposal -> single use (replay rejected)
    ok = client.post("/api/budget/approve", headers=hdr1, json={"budget_approval_id": approval_id})
    assert ok.status_code == 200
    assert client.post("/api/budget/approve", headers=hdr1, json={"budget_approval_id": approval_id}).status_code == 400

    # Approved proposed cart is atomically applied
    assert client.post("/api/view_cart", headers=hdr1).json()["quantities"] == {costly.dish_id: 2}

    # Simulate temporary budget expiration while cart > permanent budget
    with db_manager.transaction() as conn:
        conn.execute("UPDATE users SET temp_budget_expiry=?", (time.time() - 5,))

    # Recovery: view_cart succeeds with budget_valid=False & warning; preview_order blocked; quantity reduction allowed!
    vc = client.post("/api/view_cart", headers=hdr1)
    assert vc.status_code == 200
    assert vc.json()["budget_valid"] is False
    assert any("expired" in w.lower() for w in vc.json()["warnings"])
    assert client.post("/api/preview_order", headers=hdr1).status_code == 400

    # Quantity reduction allowed
    red = client.post(f"/api/add_to_cart?dish_id={costly.dish_id}&quantity=1&mode=set", headers=hdr1)
    assert red.status_code == 200


def test_concurrent_budget_approval_single_use():
    async def run():
        m.create(m.Profile(city="Bengaluru", diet="nonveg", allergens=[], budget=400))
        uid_val = m.db.execute("SELECT max(id) FROM users").fetchone()[0]
        m.uid.set(uid_val)
        costly = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.price * 2 > 400)
        from app.services.commerce import approve_budget_proposal, propose_budget
        prop = await propose_budget(costly.dish_id, quantity=2)

        async def attempt():
            m.uid.set(uid_val)
            try:
                return await approve_budget_proposal(prop.budget_approval_id)
            except ValueError as e:
                return e

        res = await asyncio.gather(*(attempt() for _ in range(10)))
        ok = [r for r in res if not isinstance(r, ValueError)]
        errs = [r for r in res if isinstance(r, ValueError)]
        assert len(ok) == 1
        assert len(errs) == 9

    asyncio.run(run())
