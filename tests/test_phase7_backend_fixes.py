"""Phase 7 & 7B backend fixes: runtime ranking, DELIVERED-only preferences, recommendation consistency, and frontend serving."""
import time
import main as m
from fastapi.testclient import TestClient
from app.ai.conversation import build_gemini_contents
from app.database.db import db_manager


def test_recommendation_ranking_and_delivered_only_preference_memory():
    client = TestClient(m.app)
    tok = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 600},
    ).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}

    # 1. search_restaurants integrates rank_eligible_dishes and returns recommendation_reason
    res = client.post("/api/search_restaurants?query=paneer", headers=h)
    assert res.status_code == 200
    data = res.json()
    assert data["restaurants"]
    first_dish = data["restaurants"][0]["matches"][0]
    assert first_dish["recommendation_reason"].startswith("Recommended because")
    assert first_dish["diet"] in ("veg", "jain")
    assert "peanut" not in first_dish["allergens"]

    # 2. Newly PLACED order must NOT appear in derived_from_history
    did = first_dish["dish_id"]
    assert client.post(f"/api/add_to_cart?dish_id={did}&quantity=1", headers=h).status_code == 200
    cid = client.post("/api/preview_order", headers=h).json()["confirmation_id"]
    order = client.post("/api/place_order", headers=h, json={"confirmation_id": cid}).json()
    oid = order["order_id"]

    prefs_placed = client.get("/api/preferences", headers=h).json()
    assert prefs_placed["derived_from_history"] == {}

    # 3. Intermediate statuses (ACCEPTED=15s, PREPARING=30s, OUT_FOR_DELIVERY=45s) also excluded
    for age in (16, 31, 46):
        with db_manager.transaction() as conn:
            conn.execute("UPDATE orders SET created=? WHERE id=?", (time.time() - age, oid))
        assert client.get("/api/preferences", headers=h).json()["derived_from_history"] == {}

    # 4. Once DELIVERED (>= 60s, cancelled=0), derived_from_history includes it
    with db_manager.transaction() as conn:
        conn.execute("UPDATE orders SET created=? WHERE id=?", (time.time() - 65, oid))
    prefs_delivered = client.get("/api/preferences", headers=h).json()
    assert prefs_delivered["derived_from_history"].get("order_count") == 1

    # 5. Cancelled orders are excluded even if old
    with db_manager.transaction() as conn:
        conn.execute("UPDATE orders SET cancelled=1 WHERE id=?", (oid,))
    assert client.get("/api/preferences", headers=h).json()["derived_from_history"] == {}

    # Restore non-cancelled DELIVERED state and test DELETE /api/preferences
    with db_manager.transaction() as conn:
        conn.execute("UPDATE orders SET cancelled=0 WHERE id=?", (oid,))
    assert client.delete("/api/preferences", headers=h).json()["cleared"] is True
    prefs_after = client.get("/api/preferences", headers=h).json()
    assert prefs_after["derived_from_history"] == {}
    assert prefs_after["favourite_cuisines"] == []


def test_last_recommended_exposes_up_to_10_for_last_one_reference():
    state = {
        "last_recommended_dishes": [
            {"index": i, "dish_id": f"D000{i}", "name": f"Dish {i}", "price": 100 + i, "restaurant_id": "R001"}
            for i in range(1, 9)
        ]
    }
    contents = build_gemini_contents(state, "Add the last one", "veg, Bengaluru, ₹500")
    text = contents[-1].parts[0].text
    assert "#8:D0008" in text
    assert "#2:D0002" in text


def test_frontend_dist_serving_does_not_intercept_api_or_health():
    client = TestClient(m.app)
    home = client.get("/")
    assert home.status_code == 200
    assert "Twiggy Genie" in home.text
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200
    assert client.post("/mcp").status_code == 401
