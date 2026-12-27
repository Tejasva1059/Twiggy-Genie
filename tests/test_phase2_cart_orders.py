"""Phase 2 Cart, Order, Confirmation, and Health Tests."""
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
        "budget": 5000,
    } | overrides
    tok = client.post("/api/eval/token", json=payload).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def test_health_and_ready(client):
    assert client.get("/health").status_code == 200
    ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["restaurants"] == 120
    assert ready.json()["dishes"] == 3000


def test_cart_validation_and_replace_id_preserves_cart(client):
    hdr = _auth(client)
    assert client.post("/api/add_to_cart?dish_id=D0001", headers=hdr).status_code == 200

    # Invalid replace_id returns 404/400 (not 500) and preserves cart
    bad_rep = client.post(
        "/api/add_to_cart?dish_id=D0002&replace_id=D9999", headers=hdr
    )
    assert bad_rep.status_code == 404
    not_in_cart = client.post(
        "/api/add_to_cart?dish_id=D0002&replace_id=D0002", headers=hdr
    )
    assert not_in_cart.status_code == 400

    # Unknown dish, negative, boolean, fractional, excessive quantity
    assert client.post("/api/add_to_cart?dish_id=D9999", headers=hdr).status_code == 404
    assert client.post("/api/add_to_cart?dish_id=D0001&quantity=-1", headers=hdr).status_code == 400
    assert client.post("/api/add_to_cart?dish_id=D0001&quantity=0&mode=add", headers=hdr).status_code == 400
    assert client.post("/api/add_to_cart?dish_id=D0001&quantity=100", headers=hdr).status_code == 400
    assert client.post("/api/add_to_cart?dish_id=D0001&quantity=true", headers=hdr).status_code == 422
    assert client.post("/api/add_to_cart?dish_id=D0001&quantity=1.5", headers=hdr).status_code == 422

    # Original cart still intact
    cart = client.post("/api/view_cart", headers=hdr).json()
    assert cart["quantities"] == {"D0001": 1}


def test_order_confirmation_expiry_replay_and_cart_edit(client):
    hdr = _auth(client)
    client.post("/api/add_to_cart?dish_id=D0001", headers=hdr)
    cid = client.post("/api/preview_order", headers=hdr).json()["confirmation_id"]

    # Cart edit invalidates confirmation
    client.post("/api/add_to_cart?dish_id=D0001&quantity=1", headers=hdr)
    assert client.post("/api/place_order", headers=hdr, json={"confirmation_id": cid}).status_code == 400

    # Expired confirmation rejected
    cid2 = client.post("/api/preview_order", headers=hdr).json()["confirmation_id"]
    with db_manager.transaction() as conn:
        conn.execute("UPDATE users SET expiry=?", (time.time() - 5,))
    assert client.post("/api/place_order", headers=hdr, json={"confirmation_id": cid2}).status_code == 400

    # Valid placement & replay rejection
    cid3 = client.post("/api/preview_order", headers=hdr).json()["confirmation_id"]
    ord_resp = client.post("/api/place_order", headers=hdr, json={"confirmation_id": cid3})
    assert ord_resp.status_code == 200
    assert "order_id" in ord_resp.json()
    assert client.post("/api/place_order", headers=hdr, json={"confirmation_id": cid3}).status_code == 400
