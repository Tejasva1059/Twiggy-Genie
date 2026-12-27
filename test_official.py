import os, asyncio
os.environ['DB']=':memory:'
import main as m
async def run():
    assert len(m.restaurants)==120 and len(m.catalog)==3000
    m.create(m.Profile(city='Bengaluru',diet='nonveg',allergens=[],budget=5000,latitude=13.04221,longitude=77.61355))
    m.uid.set(1)
    menu=await m.get_menu('R001')
    d=next(x for x in menu.dishes if x.dish_id=='D0001')
    assert d.name=='Mysore Masala Dosa' and d.eta==d.prep
    await m.add_to_cart('D0001')
    ticket=(await m.preview_order()).confirmation_id
    order=await m.place_order(ticket)
    assert order.cart.items[0].dish_id=='D0001'
    try: await m.place_order(ticket)
    except ValueError: pass
    else: raise AssertionError('ticket reused')
    m.create(m.Profile(city='Mumbai',diet='veg',allergens=['peanut'],budget=5000))
    m.uid.set(2)
    bad=next(d for d in m.catalog.values() if d.city=='Mumbai' and d.opened and 'peanut' in d.allergens)
    try: await m.add_to_cart(bad.dish_id)
    except ValueError: pass
    else: raise AssertionError('allergen accepted')
    closed=next(d for d in m.catalog.values() if d.city=='Mumbai' and not d.opened)
    try: await m.add_to_cart(closed.dish_id)
    except ValueError: pass
    else: raise AssertionError('closed restaurant accepted')
    try: await m.track_order(order.order_id)
    except ValueError: pass
    else: raise AssertionError('cross-user order accessible')
    m.uid.set(1)
    costly=next(d for d in m.catalog.values() if d.city=='Bengaluru' and d.opened and d.diet in ('veg','jain') and d.price*10>2000)
    await m.add_to_cart(costly.dish_id,quantity=10)
    first=(await m.preview_order()).confirmation_id
    second=await m.place_order(first)
    assert isinstance(second,m.Cart) and second.confirmation_id and second.requires_second_confirmation
    final=await m.place_order(second.confirmation_id)
    assert isinstance(final,m.Order)
    print('Official IDs, ETA, allergens, closed restaurant, ownership and two-stage confirmation: passed')
asyncio.run(run())
