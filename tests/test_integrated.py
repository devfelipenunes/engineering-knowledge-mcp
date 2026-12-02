import asyncio
import os
import socket
import subprocess
import sys
import time
import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from psycopg import connect
from knowledge.integrated import Integrated,Encoder

@pytest.fixture(scope='module')
def lab(tmp_path_factory):
    dsn=os.environ['TEST_DATABASE_URL']
    with connect(dsn) as c: c.execute('DROP TABLE IF EXISTS revision,document_head,model_config')
    db=Integrated(dsn,Encoder()); db.migrate()
    db.add_synthetic('REQ-101','Payment approval requires an authorized individual. Pagamentos exigem aprovação individual.',['alice','bob'])
    db.add_synthetic('ADR-102','Audit records identifiers and revisions. Auditoria registra identificadores e revisões.',['alice'])
    db.add_synthetic('REQ-103','Settlement is atomic. Liquidação atômica.',['bob'])
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    path=tmp_path_factory.mktemp('keys')/'public.pem'
    path.write_bytes(key.public_key().public_bytes(Encoding.PEM,PublicFormat.SubjectPublicKeyInfo))
    def token(actor='alice',**kw):
        now=int(time.time())
        return jwt.encode(dict(iss='https://issuer.invalid',aud='knowledge-lab',sub=actor,iat=now,nbf=now-1,exp=now+300,scope='knowledge:read')|kw,key,algorithm='RS256')
    with socket.socket() as s:
        s.bind(('127.0.0.1',0)); port=s.getsockname()[1]
    p=subprocess.Popen([sys.executable,'-m','knowledge.integrated_server'],env=dict(os.environ,LAB_PUBLIC_KEY=str(path),DEMO_PORT=str(port)))
    url=f'http://127.0.0.1:{port}/mcp'
    try:
        for _ in range(1200):
            if p.poll() is not None: pytest.fail('server exited')
            try:
                if httpx.get(url,timeout=.5).status_code<500: break
            except httpx.TransportError: pass
            time.sleep(.1)
        else: pytest.fail('server startup timeout')
        yield db,url,token
    finally:
        p.terminate()
        try: p.wait(timeout=5)
        except subprocess.TimeoutExpired: p.kill(); p.wait()

def invoke(url,token,tool,args):
    async def run():
        async with httpx.AsyncClient(headers={'Authorization':f'Bearer {token}'}) as http:
            async with streamable_http_client(url,http_client=http) as (read,write,_):
                async with ClientSession(read,write) as session:
                    await session.initialize()
                    result=await session.call_tool(tool,args)
                    assert not result.isError
                    return result.structuredContent
    return asyncio.run(run())

def query(lab,actor,q):
    _,url,token=lab
    return invoke(url,token(actor),'knowledge_search',{'query':q,'project_id':'demo'})

def test_exact_acl(lab):
    assert query(lab,'alice','ADR-102')['evidence'][0]['source_id']=='ADR-102'
    assert not query(lab,'bob','ADR-102')['evidence']
    assert not query(lab,'alice','REQ-999')['evidence']

def test_semantic_http(lab):
    result=query(lab,'bob','all-or-nothing settlement')
    assert any(e['source_id']=='REQ-103' for e in result['evidence'])
    assert all(e['verified_at'] and e['hash'] for e in result['evidence'])

def test_unrelated_abstains(lab):
    assert query(lab,'alice','quantum spectroscopy')['status']=='insufficient_evidence'

@pytest.mark.parametrize('claims',[{'aud':'wrong'},{'exp':1},{'scope':'admin'},{'sub':'unknown'},{'iss':'wrong'}])
def test_wire_jwt_rejection(lab,claims):
    _,url,token=lab
    response=httpx.post(url,headers={'Authorization':'Bearer '+token(**claims),'Accept':'application/json, text/event-stream'},json={'jsonrpc':'2.0','id':1,'method':'tools/list'})
    assert response.status_code==401

def test_revoke_and_replace_across_connections(lab):
    db,url,token=lab
    old=query(lab,'alice','REQ-101')['evidence'][0]
    db.add_synthetic('REQ-101','New approved payment rule.',['bob'],2)
    assert not invoke(url,token(),'knowledge_get',{'source_id':'REQ-101','revision':old['revision'],'locator':'section-1'})['evidence']
    assert not query(lab,'alice','REQ-101')['evidence']
    assert query(lab,'bob','REQ-101')['evidence'][0]['revision']==2
    db.revoke('demo','REQ-101',2)
    assert not query(lab,'bob','REQ-101')['evidence']
