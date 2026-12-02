"""Security and lifecycle regression controls; synthetic data only."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import product
from threading import Barrier
from hashlib import sha256
import pytest
from knowledge.core import Principal, Revision
from knowledge.demo import build

def proposed(rev, source='REQ-001', project='demo', readers=('alice',), text=None, **kwargs):
    return Revision(project,source,rev,'section-1',text or f'approval revision {rev}', 'researcher',frozenset(readers),'demo','synthetic://fixture',**kwargs)

def approve(k,r):
    key=k.submit('researcher',r)
    k.approve('reviewer',key)
    return key

def publish(k,r):
    key=approve(k,r)
    k.publish('publisher',key)
    return key

@pytest.mark.parametrize('actor,source,allowed',[(a,s,(s in {'REQ-001','ADR-002'} if a=='alice' else s in {'REQ-001','REQ-003'} if a=='bob' else False)) for a,s in product(['alice','bob','unknown','researcher','reviewer','publisher'],['REQ-001','ADR-002','REQ-003','UNKNOWN'])])
def test_direct_access_matrix(actor,source,allowed):
    k=build()
    result=k.get(actor,'demo',source,1,'section-1')
    assert (result['status']=='ok')==allowed
    assert bool(result['evidence'])==allowed
    if allowed:
        e=result['evidence'][0]
        assert e['source_id']==source and e['hash']==sha256(e['excerpt'].encode()).hexdigest()

def test_same_id_two_projects():
    k=build()
    for actor in ('researcher','reviewer','publisher','bob'):
        p=k.principals[actor]
        k.principals[actor]=replace(p,projects=p.projects|{'second'})
    publish(k,proposed(1,project='second',readers=('bob',),text='unique second project sentinel'))
    assert k.get('alice','second','REQ-001',1,'section-1')['status']=='access_not_confirmed'
    assert k.search('alice','second','sentinel')['status']=='access_not_confirmed'
    assert not k.search('bob','demo','sentinel')['evidence']
    assert k.search('bob','second','sentinel')['evidence'][0]['project_id']=='second'
    assert k.get('bob','demo','REQ-001',1,'section-1')['evidence'][0]['excerpt']!='unique second project sentinel'

@pytest.mark.parametrize('seed',range(12))
def test_parallel_publication_no_rollback(seed):
    k=build()
    keys=[approve(k,proposed(r)) for r in range(2,8)]
    # Deterministic permutations; actual thread scheduling may differ.
    keys=keys[seed%6:]+keys[:seed%6]
    if seed%2: keys.reverse()
    barrier=Barrier(len(keys))
    def attempt(key):
        barrier.wait(timeout=5)
        try: k.publish('publisher',key)
        except PermissionError: return False
        return True
    with ThreadPoolExecutor(max_workers=len(keys)) as pool:
        results=list(pool.map(attempt,keys))
    assert any(results)
    assert k.get('alice','demo','REQ-001',7,'section-1')['status']=='ok'
    for revision in range(1,7):
        assert not k.get('alice','demo','REQ-001',revision,'section-1')['evidence']
    k.revoke('publisher',('demo','REQ-001',7))
    assert not k.search('alice','demo','REQ-001')['evidence']

def test_concurrent_readers_acl_and_trace_ids():
    k=build()
    def query(i):
        actor='alice' if i%2==0 else 'bob'
        allowed={'REQ-001','ADR-002'} if actor=='alice' else {'REQ-001','REQ-003'}
        result=k.search(actor,'demo','REQ-001 ADR-002 REQ-003',top_k=20)
        assert {e['source_id'] for e in result['evidence']}==allowed
        return result['trace_id']
    with ThreadPoolExecutor(max_workers=12) as pool:
        ids=list(pool.map(query,range(200)))
    assert len(set(ids))==200

@pytest.mark.parametrize('mode',['identity_removed','role_removed','project_removed','revision_revoked','revision_replaced'])
def test_revalidate_after_search(mode):
    k=build()
    e=k.search('alice','demo','REQ-001')['evidence'][0]
    if mode=='identity_removed': del k.principals['alice']
    elif mode=='role_removed': k.principals['alice']=Principal('alice',frozenset(),frozenset({'demo'}))
    elif mode=='project_removed': k.principals['alice']=Principal('alice',frozenset({'read'}),frozenset())
    elif mode=='revision_revoked': k.revoke('publisher',('demo','REQ-001',1))
    else: publish(k,proposed(2,readers=('bob',)))
    assert k.get('alice','demo',e['source_id'],e['revision'],e['locator'])['status']=='access_not_confirmed'
    assert not k.search('alice','demo','REQ-001')['evidence']

def test_duplicate_submissions_concurrently():
    k=build()
    r=proposed(2)
    with ThreadPoolExecutor(max_workers=8) as pool:
        keys=list(pool.map(lambda _:k.submit('researcher',r),range(64)))
    assert len(set(keys))==1
    assert sum(event==('submit','researcher',keys[0]) for event in k.audit)==1

def test_revoke_pending_cannot_publish():
    k=build()
    key=approve(k,proposed(2))
    k.revoke('publisher',key)
    with pytest.raises(PermissionError): k.publish('publisher',key)

def test_known_conflict_survives_top_k():
    k=build()
    publish(k,proposed(2,conflicts=('ADR-002',)))
    result=k.search('alice','demo','REQ-001',top_k=1)
    assert result['status']=='conflict'
    assert len(result['evidence'])==1

def test_no_secret_query_in_audit():
    k=build()
    k.search('alice','demo','private_query_sentinel_not_to_log')
    assert 'private_query_sentinel_not_to_log' not in repr(k.audit)
