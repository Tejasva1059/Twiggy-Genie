"""Regression checks using the existing disposable server and real chat transport."""
import httpx
import pytest
from test_phase9b3_group_intent_patch import live_p9b3, _chat


@pytest.mark.parametrize('label', ['Veg Squad', 'Friday Order', 'Friends 🥗', 'Peanuts', 'two IDs'])
def test_group_references_preserve_safety(live_p9b3, label):
    with httpx.Client(base_url=live_p9b3, trust_env=False, timeout=20) as c:
        token = c.post('/api/eval/token', json={
            'diet': 'veg', 'allergens': [], 'city': 'Bengaluru', 'budget': 500
        }).json()['token']
        headers = {'Authorization': 'Bearer ' + token}
        c.headers.update(headers)
        ids, tickets = [], []
        for name in [label, 'Dinner']:
            gid = c.post('/api/groups', json={'name': name, 'group_budget': 1000}).json()['group']['group_id']
            ids.append(gid)
            url = '/api/groups/' + gid
            c.post(url + '/cart', json={'dish_id':'D0010','quantity':1}).raise_for_status()
            tickets.append(c.post(url + '/preview').json()['confirmation_id'])
        if label == 'two IDs':
            message = f'No peanuts in both groups {ids[0]} and {ids[1]}'
        else:
            message = f'I am allergic to peanuts in my {label} group.'
        _chat(c, headers, message)
        for idx, gid in enumerate(ids):
            url = '/api/groups/' + gid
            if idx == 0 or label == 'two IDs':
                assert c.post(url + '/place_order', json={'confirmation_id': tickets[idx]}).status_code == 400
                assert c.post(url + '/preview').status_code == 400
            else:
                assert c.post(url + '/preview').status_code == 200
        assert c.get('/api/orders').json()['total_count'] == 0
