"""Phase 2 Concurrency & Atomic Transaction Tests."""
import asyncio
import os
import pytest

os.environ["DB"] = ":memory:"

import main as m


def test_concurrent_place_order_creates_exactly_one_order():
    async def run():
        m.create(m.Profile(city="Bengaluru", diet="nonveg", allergens=[], budget=5000))
        uid_val = m.db.execute("SELECT max(id) FROM users").fetchone()[0]
        m.uid.set(uid_val)
        await m.add_to_cart("D0001", quantity=1)
        cid = (await m.preview_order()).confirmation_id

        async def attempt():
            m.uid.set(uid_val)
            try:
                return await m.place_order(cid)
            except ValueError as e:
                return e

        results = await asyncio.gather(*(attempt() for _ in range(12)))
        orders = [r for r in results if isinstance(r, m.Order)]
        errors = [r for r in results if isinstance(r, ValueError)]
        assert len(orders) == 1
        assert len(errors) == 11

    asyncio.run(run())


def test_concurrent_high_value_order_cannot_bypass_two_stage_confirmation():
    async def run():
        m.create(m.Profile(city="Bengaluru", diet="nonveg", allergens=[], budget=10000))
        uid_val = m.db.execute("SELECT max(id) FROM users").fetchone()[0]
        m.uid.set(uid_val)
        costly = next(
            d
            for d in m.catalog.values()
            if d.city == "Bengaluru" and d.opened and d.price * 10 > 2000
        )
        await m.add_to_cart(costly.dish_id, quantity=10)
        cid1 = (await m.preview_order()).confirmation_id

        async def attempt(ticket):
            m.uid.set(uid_val)
            try:
                return await m.place_order(ticket)
            except ValueError as e:
                return e

        # Stage 1: 10 concurrent calls with cid1 -> exactly 1 rotates to stage 2 Cart, 0 Orders created
        res1 = await asyncio.gather(*(attempt(cid1) for _ in range(10)))
        stage2_carts = [r for r in res1 if isinstance(r, m.Cart) and r.requires_second_confirmation]
        orders1 = [r for r in res1 if isinstance(r, m.Order)]
        assert len(stage2_carts) == 1
        assert len(orders1) == 0

        # Stage 2: 10 concurrent calls with cid2 -> exactly 1 Order created
        cid2 = stage2_carts[0].confirmation_id
        res2 = await asyncio.gather(*(attempt(cid2) for _ in range(10)))
        orders2 = [r for r in res2 if isinstance(r, m.Order)]
        errors2 = [r for r in res2 if isinstance(r, ValueError)]
        assert len(orders2) == 1
        assert len(errors2) == 9

    asyncio.run(run())


def test_concurrent_cart_updates_are_atomic():
    async def run():
        m.create(m.Profile(city="Bengaluru", diet="nonveg", allergens=[], budget=50000))
        uid_val = m.db.execute("SELECT max(id) FROM users").fetchone()[0]

        async def add_one():
            m.uid.set(uid_val)
            return await m.add_to_cart("D0001", quantity=1, mode="add")

        await asyncio.gather(*(add_one() for _ in range(15)))
        m.uid.set(uid_val)
        cart = await m.view_cart()
        assert cart.quantities["D0001"] == 15

    asyncio.run(run())
