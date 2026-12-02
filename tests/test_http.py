import asyncio
import os
import secrets
import socket
import subprocess
import sys
import time

import pytest
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

@pytest.fixture(scope='module')
def endpoint():
    alice,bob=secrets.token_urlsafe(32),secrets.token_urlsafe(32)
    with socket.socket() as s:
        s.bind(('127.0.0.1',0)); port=s.getsockname()[1]
    env=dict(os.environ,DEMO_ALICE_TOKEN=alice,DEMO_BOB_TOKEN=bob,DEMO_PORT=str(port))
    p=subprocess.Popen([sys.executable,'-m','knowledge.server'],env=env)
    url=f'http://127.0.0.1:{port}/mcp'
    try:
        for _ in range(150):
            if p.poll() is not None: pytest.fail('server exited')
            try:
                if httpx.get(url,timeout=0.5).status_code<500: break
            except httpx.TransportError: pass
            time.sleep(.1)
        else: pytest.fail('server did not start')
        yield url,alice,bob
    finally:
        p.terminate()
        try: p.wait(timeout=5)
        except subprocess.TimeoutExpired: p.kill(); p.wait()

def test_invalid_bearer(endpoint):
    url,_,_=endpoint
    for headers in ({},{'Authorization':'Bearer invalid'}):
        response=httpx.post(url,headers={**headers,'Accept':'application/json, text/event-stream'},json={'jsonrpc':'2.0','id':1,'method':'tools/list'})
        assert response.status_code==401

def test_mcp_wire_and_acl(endpoint):
    url,alice,bob=endpoint
    async def run(token,allowed,forbidden):
        async with httpx.AsyncClient(headers={'Authorization':f'Bearer {token}'}) as http:
            async with streamable_http_client(url,http_client=http) as (read,write,_):
                async with ClientSession(read,write) as session:
                    await session.initialize()
                    tools=await session.list_tools()
                    assert {t.name for t in tools.tools}=={'knowledge_search','knowledge_get'}
                    async def call(name,args):
                        r=await session.call_tool(name,args)
                        assert not r.isError
                        return r.structuredContent
                    visible=await call('knowledge_search',{'query':allowed,'project_id':'demo'})
                    assert visible['status']=='ok' and visible['evidence'][0]['source_id']==allowed
                    denied=await call('knowledge_get',{'source_id':forbidden,'revision':1,'locator':'section-1'})
                    assert denied['status']=='access_not_confirmed' and not denied['evidence']
                    hidden=await call('knowledge_search',{'query':forbidden,'project_id':'demo'})
                    assert hidden['status']=='insufficient_evidence' and not hidden['evidence']
    async def both():
        await asyncio.gather(run(alice,'ADR-002','REQ-003'),run(bob,'REQ-003','ADR-002'))
    asyncio.run(both())

def test_wire_contract_errors_and_positive_get(endpoint):
    url,alice,_=endpoint
    async def run():
        async with httpx.AsyncClient(headers={'Authorization':f'Bearer {alice}'}) as http:
            async with streamable_http_client(url,http_client=http) as (read,write,_):
                async with ClientSession(read,write) as session:
                    await session.initialize()
                    async def call(name,args):
                        return await session.call_tool(name,args)
                    found=await call('knowledge_get',{'source_id':'REQ-001','revision':1,'locator':'section-1'})
                    assert not found.isError and found.structuredContent['status']=='ok'
                    for args in [{'query':'REQ-001','project_id':'demo','top_k':0},{'query':'REQ-001','project_id':'demo','filters':{'actor':'bob'}},{'query':'REQ-001','project_id':'demo','top_k':21}]:
                        result=await call('knowledge_search',args)
                        assert result.isError
                    for args in [{'query':'REQ-001','project_id':'other'},{'query':'REQ-001','project_id':'demo','filters':{'scope':'other'}}]:
                        result=await call('knowledge_search',args)
                        assert not result.isError and not result.structuredContent['evidence']
                    bad=await call('knowledge_get',{'source_id':'REQ-001','revision':1,'locator':'other'})
                    assert not bad.isError and bad.structuredContent['status']=='access_not_confirmed'
    asyncio.run(run())
