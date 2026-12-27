"""Phase 5 Regression Test: Explicit Current-Order Spending Limit (INR 299 vs INR 343 D0001)."""
import os
import pytest
from fastapi.testclient import TestClient

os.environ["DB"] = ":memory:"

import main as m


def test_explicit_299_limit_blocks_343_d0001_and_allows_deliberate_revision():
    client = TestClient(m.app)
    tok = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
    ).json()["token"]
    hdr = {"Authorization": f"Bearer {tok}"}

    # Establish explicit current-order limit of INR 299
    c_resp = client.post(
        "/api/order-context/constraints",
        headers=hdr,
        json={"max_total": 299},
    )
    assert c_resp.status_code == 200
    assert c_resp.json()["temp_max_total"] == 299

    # Requesting D0001 (INR 343) must NOT issue a profile-budget proposal; it must fail with EXPLICIT_SPENDING_LIMIT_EXCEEDED
    add_fail = client.post("/api/add_to_cart?dish_id=D0001&quantity=1", headers=hdr)
    assert add_fail.status_code == 400
    assert add_fail.json()["code"] == "EXPLICIT_SPENDING_LIMIT_EXCEEDED"
    assert add_fail.json()["details"]["requires_limit_revision"] is True
    assert client.post("/api/view_cart", headers=hdr).json()["items"] == []

    # Propose budget for D0001 also blocked by explicit limit
    prop_fail = client.post("/api/budget/propose", headers=hdr, json={"dish_id": "D0001", "quantity": 1})
    assert prop_fail.status_code == 400
    assert prop_fail.json()["code"] == "EXPLICIT_SPENDING_LIMIT_EXCEEDED"

    # Deliberate, authenticated revision of explicit order spending limit to 400
    rev = client.post("/api/order-context/revise-limit", headers=hdr, json={"max_total": 400})
    assert rev.status_code == 200
    assert rev.json()["temp_max_total"] == 400

    # Now D0001 (INR 343 <= 400 <= 500) succeeds on add, preview, and place_order
    assert client.post("/api/add_to_cart?dish_id=D0001&quantity=1", headers=hdr).status_code == 200
    cid = client.post("/api/preview_order", headers=hdr).json()["confirmation_id"]
    placed = client.post("/api/place_order", headers=hdr, json={"confirmation_id": cid})
    assert placed.status_code == 200
    assert "order_id" in placed.json()
