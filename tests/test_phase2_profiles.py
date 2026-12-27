"""Phase 2 Profile Validation & Cart Revalidation Tests."""
import os
import pytest
from fastapi.testclient import TestClient

os.environ["DB"] = ":memory:"

import main as m


@pytest.fixture
def client():
    return TestClient(m.app)


def _auth_header(client, **overrides):
    payload = {
        "diet": "nonveg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": 1000,
    } | overrides
    tok = client.post("/api/eval/token", json=payload).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def test_profile_validation_rejects_invalid_inputs(client):
    hdr = _auth_header(client)

    assert client.patch("/api/profile", headers=hdr, json={"city": "Gotham"}).status_code == 422
    assert client.patch("/api/profile", headers=hdr, json={"diet": "keto"}).status_code == 422
    assert client.patch("/api/profile", headers=hdr, json={"budget": 0}).status_code == 422
    assert client.patch("/api/profile", headers=hdr, json={"budget": -100}).status_code == 422
    assert client.patch("/api/profile", headers=hdr, json={"budget": True}).status_code == 422
    assert client.patch("/api/profile", headers=hdr, json={"budget": 12.5}).status_code == 422
    assert client.patch("/api/profile", headers=hdr, json={"latitude": 12.9}).status_code == 422
    assert client.patch("/api/profile", headers=hdr, json={"latitude": 95.0, "longitude": 77.0}).status_code == 422


def test_profile_allergen_normalization_and_deduplication(client):
    hdr = _auth_header(client)
    r = client.patch(
        "/api/profile",
        headers=hdr,
        json={"allergens": ["Peanuts", "groundnut", "TREE NUT", "custom_spice", "custom_spice"]},
    )
    assert r.status_code == 200
    assert r.json()["allergens"] == ["peanut", "tree_nut", "custom_spice"]


def test_profile_update_revalidates_cart_and_invalidates_confirmation(client):
    hdr = _auth_header(client, diet="nonveg", allergens=[], city="Bengaluru", budget=1000)
    # Add D0001 (Mysore Masala Dosa, Bengaluru, veg, no allergens, ₹343)
    assert client.post("/api/add_to_cart?dish_id=D0001", headers=hdr).status_code == 200
    prev = client.post("/api/preview_order", headers=hdr).json()
    cid = prev["confirmation_id"]
    assert cid

    # Update profile to jain (D0001 is jain_friendly=False) -> invalidates ticket & flags cart_valid=False
    upd = client.patch("/api/profile", headers=hdr, json={"diet": "jain"})
    assert upd.status_code == 200
    body = upd.json()
    assert body["cart_valid"] is False
    assert len(body["incompatible_items"]) == 1

    # Old confirmation cannot place order
    place = client.post("/api/place_order", headers=hdr, json={"confirmation_id": cid})
    assert place.status_code == 400

    # User can remove incompatible item
    rem = client.post("/api/add_to_cart?dish_id=D0001&quantity=0&mode=set", headers=hdr)
    assert rem.status_code == 200
    assert rem.json()["items"] == []
