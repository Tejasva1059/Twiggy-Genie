"""Run from the Phase 9C.2 root with python -m pytest -q tests/test_cart_intent_regressions.py.

Uses the project's existing scripted provider and authenticated local MCP fixture.
No live model requests. Each scenario gets a fresh account and checks persisted state.
"""
import asyncio

import pytest

from test_phase9c2_safe_delegated_ordering import (
    _ScriptedProvider, _fc, _run_turns, _txt, live_p9c2,
)

PROFILE = dict(diet="veg", city="Bengaluru", allergens=[], budget=5000)


@pytest.mark.parametrize("request_text,proposal,allowed", [
    pytest.param("Don't order anything, just list options",
                 dict(mode="set", dish_id="D0001"), [{}], id="negated-set"),
    pytest.param("Order pizza under ₹100",
                 dict(items=[dict(dish_id="D0001", quantity=1)]), [{}], id="wrong-batch"),
    pytest.param("Order one Mysore Masala Dosa",
                 dict(dish_id="D0001", quantity=3), [{}, {"D0001": 1}], id="quantity"),
    pytest.param("Order Mysore Masala Dosa within 11 minutes",
                 dict(dish_id="D0001"), [{}], id="travel-time"),
    pytest.param("Order pizza under ₹100",
                 dict(dish_id="D0001"), [{}], id="single-rejection-control"),
    pytest.param("Order one Mysore Masala Dosa",
                 dict(dish_id="D0001", quantity=1), [{"D0001": 1}], id="valid-control"),
])
def test_model_cart_arguments(live_p9c2, request_text, proposal, allowed):
    model = _ScriptedProvider([_fc("add_to_cart", **proposal), _txt("Done")])
    turns, orders = asyncio.run(_run_turns(live_p9c2, PROFILE, [(request_text, model)]))
    reply, usage, cart, state = turns[0]
    assert orders == 0
    assert cart["quantities"] in allowed, (cart, reply)
    if cart["items"]:
        assert state["pending_consent"]["action_type"] == "ORDER_CONFIRMATION"


def test_second_option_must_match_original_list(live_p9c2):
    search = _ScriptedProvider([_fc("search_restaurants", query="paneer"), _txt("Options")])
    wrong_pick = _ScriptedProvider([_fc("add_to_cart", dish_id="D0001"), _txt("Done")])
    turns, orders = asyncio.run(_run_turns(live_p9c2, PROFILE, [
        ("Show me paneer", search), ("Add the second one", wrong_pick),
    ]))
    assert orders == 0
    assert turns[0][2]["items"] == []
    options = turns[0][3]["last_recommended_dishes"]
    assert len(options) >= 2
    second = options[1]["dish_id"]
    assert second != "D0001"
    assert turns[1][2]["quantities"] in [{}, {second: 1}], (second, turns[1][2])
