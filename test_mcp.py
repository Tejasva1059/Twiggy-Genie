"""Integration test using the official MCP SDK and supplied IDs."""
import asyncio, os
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
BASE=os.getenv('BASE','http://127.0.0.1:8000')
async def run():
    async with httpx.AsyncClient(base_url=BASE,trust_env=False) as http:
        assert (await http.post('/mcp')).status_code==401
        token=(await http.post('/api/eval/token',json={'diet':'veg','allergens':[],'city':'Bengaluru','budget':500})).json()['token']
        http.headers['Authorization']='Bearer '+token
        async with streamable_http_client(BASE+'/mcp',http_client=http) as (r,w,_):
            async with ClientSession(r,w) as client:
                await client.initialize()
                tools=(await client.list_tools()).tools
                assert {t.name for t in tools}=={'search_restaurants','get_menu','add_to_cart','view_cart','preview_order','place_order','track_order','cancel_order'}
                assert all(t.outputSchema for t in tools)
                menu=await client.call_tool('get_menu',{'restaurant_id':'R001'})
                assert not menu.isError and any(d['dish_id']=='D0001' for d in menu.structuredContent['dishes'])
                denied=await client.call_tool('place_order',{'confirmation_id':'fake'})
                assert denied.isError
                added=await client.call_tool('add_to_cart',{'dish_id':'D0001'})
                assert not added.isError
                preview=await client.call_tool('preview_order',{})
                result=await client.call_tool('place_order',{'confirmation_id':preview.structuredContent['confirmation_id']})
                assert not result.isError
                replay=await client.call_tool('place_order',{'confirmation_id':preview.structuredContent['confirmation_id']})
                assert replay.isError
    print('Authenticated SDK integration passed')
asyncio.run(run())
