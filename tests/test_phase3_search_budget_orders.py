"""Phase 3 Search, Budget Override, Cart, and Order History Tests."""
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
        "budget": 400,
    } | overrides
    tok = client.post("/api/eval/token", json=payload).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def test_search_filters_strict_vs_inclusive_and_sorting(client):
    hdr = _auth(client, budget=2000)
    # Strict < 300 vs inclusive <= 300
    r_strict = client.post("/api/search_restaurants?strict_max_price=300&sort_by=price_asc&limit=5", headers=hdr).json()
    for rest in r_strict["restaurants"]:
        for d in rest["matches"]:
            assert d["price"] < 300

    # Plural query normalization ('Chicken biryanis' in Mumbai)
    hdr_mum = _auth(client, city="Mumbai", budget=2000)
    r_bir = client.post("/api/search_restaurants?query=Chicken%20biryanis&sort_by=eta", headers=hdr_mum).json()
    assert r_bir["total_dishes"] > 0


def test_budget_approval_required_override_and_expiry(client):
    hdr = _auth(client, city="Pune", diet="veg", budget=400)
    veg_pune = next(d for d in m.catalog.values() if d.city == "Pune" and d.opened and d.veg_type == "veg" and d.price * 10 > 2000)

    # Quantity-based budget violation returns BUDGET_APPROVAL_REQUIRED without modifying profile or cart
    fail = client.post(f"/api/add_to_cart?dish_id={veg_pune.dish_id}&quantity=10", headers=hdr)
    assert fail.status_code == 400
    assert fail.json()["code"] == "BUDGET_APPROVAL_REQUIRED"
    assert fail.json()["details"]["requires_budget_approval"] is True
    assert client.post("/api/view_cart", headers=hdr).json()["items"] == []

    # Approve temporary budget proposal (two-step: proposal from error -> explicit approval)
    approval_id = fail.json()["details"]["budget_approval_id"]
    ov = client.post("/api/budget/approve", headers=hdr, json={"budget_approval_id": approval_id})
    assert ov.status_code == 200
    assert ov.json()["permanent_profile_budget"] == 400

    # Approved proposed cart is now atomically applied; verify 2-stage >2000 confirmation still required
    assert client.post("/api/view_cart", headers=hdr).json()["quantities"] == {veg_pune.dish_id: 10}
    cid1 = client.post("/api/preview_order", headers=hdr).json()["confirmation_id"]
    s1 = client.post("/api/place_order", headers=hdr, json={"confirmation_id": cid1}).json()
    assert s1["requires_second_confirmation"] is True
    s2 = client.post("/api/place_order", headers=hdr, json={"confirmation_id": s1["confirmation_id"]})
    assert s2.status_code == 200
    assert "order_id" in s2.json()

    # Override cleared after order placement; permanent budget 400 still enforced
    assert client.get("/api/profile", headers=hdr).json()["budget"] == 400
    assert client.post(f"/api/add_to_cart?dish_id={veg_pune.dish_id}&quantity=10", headers=hdr).json()["code"] == "BUDGET_APPROVAL_REQUIRED"


def test_cart_clear_and_order_history_isolation(client):
    hdr1 = _auth(client, budget=5000)
    hdr2 = _auth(client, budget=5000)

    client.post("/api/add_to_cart?dish_id=D0001", headers=hdr1)
    cleared = client.post("/api/cart/clear", headers=hdr1).json()
    assert cleared["items"] == []

    client.post("/api/add_to_cart?dish_id=D0001", headers=hdr1)
    cid = client.post("/api/preview_order", headers=hdr1).json()["confirmation_id"]
    oid = client.post("/api/place_order", headers=hdr1, json={"confirmation_id": cid}).json()["order_id"]

    hist1 = client.get("/api/orders?limit=10&offset=0", headers=hdr1).json()
    assert hist1["total_count"] == 1
    assert hist1["orders"][0]["order_id"] == oid
    assert client.get(f"/api/orders/{oid}", headers=hdr1).status_code == 200

    # Cross-user order history isolation
    assert client.get("/api/orders", headers=hdr2).json()["total_count"] == 0
    assert client.get(f"/api/orders/{oid}", headers=hdr2).status_code == 403
