"""Phase 4 High-Value Threshold Boundary Tests (₹1999, ₹2000, ₹2001) without modifying official dataset."""
import asyncio
import os
import main as m
from app.models.domain import Dish
from app.services import catalog as cat_mod


def test_high_value_threshold_boundaries_1999_2000_2001():
    async def run():
        m.create(m.Profile(city="Bengaluru", diet="nonveg", allergens=[], budget=5000))
        uid_val = m.db.execute("SELECT max(id) FROM users").fetchone()[0]
        m.uid.set(uid_val)

        base_dish = next(d for d in m.catalog.values() if d.city == "Bengaluru" and d.opened)
        temp_ids = []
        try:
            for idx, price in enumerate((1999, 2000, 2001)):
                did = f"TEMP_BOUNDARY_{price}"
                temp_ids.append(did)
                d = base_dish.model_copy(update={"dish_id": did, "price": price, "name": f"Boundary {price}"})
                cat_mod.catalog[did] = d
                cat_mod.dish_name_tokens[did] = frozenset({"boundary"})

                await m.add_to_cart(did, quantity=1, mode="set")
                prev = await m.preview_order()
                if price <= 2000:
                    assert prev.requires_second_confirmation is False
                    res = await m.place_order(prev.confirmation_id)
                    assert isinstance(res, m.Order)
                else:
                    assert prev.requires_second_confirmation is True
                    s1 = await m.place_order(prev.confirmation_id)
                    assert isinstance(s1, m.Cart) and s1.requires_second_confirmation is True
                    s2 = await m.place_order(s1.confirmation_id)
                    assert isinstance(s2, m.Order)
        finally:
            for did in temp_ids:
                cat_mod.catalog.pop(did, None)
                cat_mod.dish_name_tokens.pop(did, None)

    asyncio.run(run())
