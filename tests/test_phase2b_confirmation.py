"""Phase 2B REST Confirmation ID & JSON Body Regression Tests."""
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
        "budget": 10000,
    } | overrides
    tok = client.post("/api/eval/token", json=payload).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def test_confirmation_lifecycle_via_json_body(client):
    hdr1 = _auth(client)
    hdr2 = _auth(client)

    # Missing or invalid confirmation ID
    assert client.post("/api/place_order", headers=hdr1, json={}).status_code == 422
    assert client.post("/api/place_order", headers=hdr1, json={"confirmation_id": "invalid"}).status_code == 400

    # Add item & preview
    client.post("/api/add_to_cart?dish_id=D0001", headers=hdr1)
    cid = client.post("/api/preview_order", headers=hdr1).json()["confirmation_id"]

    # Cross-user confirmation rejected
    client.post("/api/add_to_cart?dish_id=D0001", headers=hdr2)
    assert client.post("/api/place_order", headers=hdr2, json={"confirmation_id": cid}).status_code == 400

    # Cart change invalidates confirmation
    client.post("/api/add_to_cart?dish_id=D0001&quantity=1", headers=hdr1)
    assert client.post("/api/place_order", headers=hdr1, json={"confirmation_id": cid}).status_code == 400

    # Profile change invalidates confirmation
    cid_prof = client.post("/api/preview_order", headers=hdr1).json()["confirmation_id"]
    client.patch("/api/profile", headers=hdr1, json={"address": "Indiranagar"})
    assert client.post("/api/place_order", headers=hdr1, json={"confirmation_id": cid_prof}).status_code == 400

    # Expired confirmation rejected
    cid_exp = client.post("/api/preview_order", headers=hdr1).json()["confirmation_id"]
    with db_manager.transaction() as conn:
        conn.execute("UPDATE users SET expiry=?", (time.time() - 5,))
    assert client.post("/api/place_order", headers=hdr1, json={"confirmation_id": cid_exp}).status_code == 400

    # High-value (>2000) two-stage confirmation & replay protection
    costly = next(
        d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.price * 10 > 2000
    )
    client.post(f"/api/add_to_cart?dish_id={costly.dish_id}&quantity=10&mode=set", headers=hdr1)
    cid_s1 = client.post("/api/preview_order", headers=hdr1).json()["confirmation_id"]
    s1 = client.post("/api/place_order", headers=hdr1, json={"confirmation_id": cid_s1})
    assert s1.status_code == 200
    assert s1.json()["requires_second_confirmation"] is True
    cid_s2 = s1.json()["confirmation_id"]
    assert cid_s2 != cid_s1

    # Stage 1 ticket cannot be reused
    assert client.post("/api/place_order", headers=hdr1, json={"confirmation_id": cid_s1}).status_code == 400

    # Stage 2 places order, then cannot be replayed
    s2 = client.post("/api/place_order", headers=hdr1, json={"confirmation_id": cid_s2})
    assert s2.status_code == 200
    assert "order_id" in s2.json()
    assert client.post("/api/place_order", headers=hdr1, json={"confirmation_id": cid_s2}).status_code == 400
