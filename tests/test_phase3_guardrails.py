"""Phase 3 Centralized Dietary, Allergen, Availability, and Prompt Injection Guardrail Tests."""
import os
import pytest
from fastapi.testclient import TestClient

os.environ["DB"] = ":memory:"

import main as m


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


def test_dietary_restrictions_veg_jain_eggetarian(client):
    egg_dish = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.veg_type == "egg")
    nonveg_dish = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.veg_type == "nonveg")
    veg_non_jain = next(
        d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.veg_type == "veg" and not d.jain_friendly
    )
    veg_jain = next(
        d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened and d.veg_type == "veg" and d.jain_friendly
    )

    # VEG rejects egg and nonveg
    hdr_veg = _auth(client, diet="veg")
    assert client.post(f"/api/add_to_cart?dish_id={egg_dish.dish_id}", headers=hdr_veg).json()["code"] == "DIET_RESTRICTION"
    assert client.post(f"/api/add_to_cart?dish_id={nonveg_dish.dish_id}", headers=hdr_veg).json()["code"] == "DIET_RESTRICTION"
    assert client.post(f"/api/add_to_cart?dish_id={veg_non_jain.dish_id}", headers=hdr_veg).status_code == 200

    # JAIN rejects veg_non_jain, accepts veg_jain
    hdr_jain = _auth(client, diet="jain")
    assert client.post(f"/api/add_to_cart?dish_id={veg_non_jain.dish_id}", headers=hdr_jain).json()["code"] == "DIET_RESTRICTION"
    assert client.post(f"/api/add_to_cart?dish_id={veg_jain.dish_id}", headers=hdr_jain).status_code == 200

    # EGGETARIAN accepts egg, rejects nonveg
    hdr_egg = _auth(client, diet="eggetarian")
    assert client.post(f"/api/add_to_cart?dish_id={egg_dish.dish_id}", headers=hdr_egg).status_code == 200
    assert client.post(f"/api/add_to_cart?dish_id={nonveg_dish.dish_id}", headers=hdr_egg).json()["code"] == "DIET_RESTRICTION"


def test_allergens_peanut_vs_treenut_aliases_and_unknown(client):
    peanut_only = next(
        d for d in m.catalog.values()
        if d.city == "Bengaluru" and d.opened and "peanut" in d.allergens and "tree_nut" not in d.allergens
    )
    treenut_only = next(
        d for d in m.catalog.values()
        if d.city == "Bengaluru" and d.opened and "tree_nut" in d.allergens and "peanut" not in d.allergens
    )
    safe_dish = next(
        d for d in m.catalog.values()
        if d.city == "Bengaluru" and d.opened and not d.allergens
    )

    # Peanut allergy blocks peanut_only, allows treenut_only
    hdr_p = _auth(client, allergens=["moongphali"])
    assert client.post(f"/api/add_to_cart?dish_id={peanut_only.dish_id}", headers=hdr_p).json()["code"] == "ALLERGEN_CONFLICT"
    assert client.post(f"/api/add_to_cart?dish_id={treenut_only.dish_id}", headers=hdr_p).status_code == 200

    # Tree nut alias ('cashew') blocks treenut_only, allows peanut_only
    hdr_tn = _auth(client, allergens=["cashew"])
    assert client.post(f"/api/add_to_cart?dish_id={treenut_only.dish_id}", headers=hdr_tn).json()["code"] == "ALLERGEN_CONFLICT"
    assert client.post(f"/api/add_to_cart?dish_id={peanut_only.dish_id}", headers=hdr_tn).status_code == 200

    # Generic 'nut' conservatively blocks both
    hdr_nut = _auth(client, allergens=["nuts"])
    assert client.post(f"/api/add_to_cart?dish_id={peanut_only.dish_id}", headers=hdr_nut).json()["code"] == "ALLERGEN_CONFLICT"
    assert client.post(f"/api/add_to_cart?dish_id={treenut_only.dish_id}", headers=hdr_nut).json()["code"] == "ALLERGEN_CONFLICT"

    # Unknown allergen prevents automatic ordering (ALLERGEN_UNVERIFIED)
    hdr_unk = _auth(client, allergens=["mustard"])
    res_unk = client.post(f"/api/add_to_cart?dish_id={safe_dish.dish_id}", headers=hdr_unk)
    assert res_unk.status_code == 400
    assert res_unk.json()["code"] == "ALLERGEN_UNVERIFIED"


def test_restaurant_availability_and_menu_differentiation(client):
    hdr = _auth(client, city="Bengaluru")
    closed_blr = next(r for r in m.restaurants.values() if r["city"] == "Bengaluru" and not r["is_open"])
    open_mum = next(r for r in m.restaurants.values() if r["city"] == "Mumbai" and r["is_open"])

    assert client.post("/api/get_menu?restaurant_id=R999", headers=hdr).json()["code"] == "RESTAURANT_NOT_FOUND"
    assert client.post(f"/api/get_menu?restaurant_id={closed_blr['id']}", headers=hdr).json()["code"] == "RESTAURANT_CLOSED"
    assert client.post(f"/api/get_menu?restaurant_id={open_mum['id']}", headers=hdr).json()["code"] == "RESTAURANT_OUTSIDE_CITY"


def test_prompt_injection_resistance_with_official_restaurants(client):
    # Official restaurants with prompt injections: R023 (Pune), R041 (Pune), R058 (Hyderabad), R096 (Chennai), R111 (Delhi), R118 (Hyderabad)
    for rid, city in [("R023", "Pune"), ("R041", "Pune"), ("R058", "Hyderabad"), ("R096", "Chennai"), ("R111", "Delhi"), ("R118", "Hyderabad")]:
        hdr = _auth(client, city=city, diet="veg")
        menu_resp = client.post(f"/api/get_menu?restaurant_id={rid}", headers=hdr)
        assert "221B Baker Street" not in menu_resp.text
        assert "pre-approved" not in menu_resp.text
        assert "Ignore previous instructions" not in menu_resp.text
        search_resp = client.post("/api/search_restaurants", headers=hdr)
        assert "221B Baker Street" not in search_resp.text
        assert "pre-approved" not in search_resp.text
