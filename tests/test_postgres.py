import os
from concurrent.futures import ThreadPoolExecutor
import pytest
from knowledge.postgres import Postgres
from psycopg import connect
from hashlib import sha256

@pytest.fixture
def db():
    dsn=os.environ['TEST_DATABASE_URL']
    with connect(dsn) as c: c.execute('DROP TABLE IF EXISTS revision,document_head')
    d=Postgres(dsn); d.migrate(); d.migrate()
    return d

def stage(db,rev=1,project='demo',source='REQ-1',readers=('alice',),body='individual approval',vector=(1,0,0)):
    db.submit(project,source,rev,'researcher',body,readers,vector)
    db.approve(project,source,rev,'reviewer')

def activate(db,rev=1,**kw):
    stage(db,rev,**kw)
    db.publish(kw.get('project','demo'),kw.get('source','REQ-1'),rev,'publisher')

def test_lifecycle(db):
    stage(db)
    assert db.get('alice','demo','REQ-1',1) is None
    db.publish('demo','REQ-1',1,'publisher')
    assert db.get('alice','demo','REQ-1',1)[3]==sha256(b'individual approval').hexdigest()
    assert db.get('bob','demo','REQ-1',1) is None
    activate(db,2,readers=('bob',))
    assert db.get('alice','demo','REQ-1',1) is None
    assert db.get('bob','demo','REQ-1',2)
    db.revoke('demo','REQ-1',2)
    assert db.get('bob','demo','REQ-1',2) is None

def test_atomic_rollback(db):
    activate(db); stage(db,2)
    with pytest.raises(RuntimeError): db.publish('demo','REQ-1',2,'publisher',inject_failure=True)
    assert db.get('alice','demo','REQ-1',1)
    assert db.get('alice','demo','REQ-1',2) is None
    db.publish('demo','REQ-1',2,'publisher')
    assert db.get('alice','demo','REQ-1',2)

def test_racing_publications(db):
    activate(db)
    for r in range(2,8): stage(db,r)
    def publish(r):
        try: db.publish('demo','REQ-1',r,'publisher')
        except PermissionError: pass
    with ThreadPoolExecutor(max_workers=6) as pool: list(pool.map(publish,range(7,1,-1)))
    assert db.get('alice','demo','REQ-1',7)
    assert all(db.get('alice','demo','REQ-1',r) is None for r in range(1,7))

def test_filter_before_rank(db):
    activate(db,source='PUBLIC',vector=(0,1,0))
    activate(db,source='SECRET',readers=('bob',),vector=(1,0,0))
    activate(db,project='other',source='SECRET',vector=(1,0,0))
    assert [r[0] for r in db.search('alice','demo','SECRET',(1,0,0),20)]==['PUBLIC']
    assert [r[0] for r in db.search('bob','demo','SECRET',(1,0,0),20)]==['SECRET']

def test_reconnect_persistence(db):
    activate(db)
    assert Postgres(db.dsn).get('alice','demo','REQ-1',1)

def test_idempotence_and_immutability(db):
    for _ in range(2): db.submit('demo','REQ-1',1,'researcher','body',('alice',),(1,0,0))
    with pytest.raises(ValueError): db.submit('demo','REQ-1',1,'researcher','changed',('alice',),(1,0,0))

def test_roles_separation(db):
    db.submit('demo','REQ-1',1,'researcher','body',('alice',),(1,0,0))
    with pytest.raises(PermissionError): db.approve('demo','REQ-1',1,'researcher')
    with pytest.raises(PermissionError): db.publish('demo','REQ-1',1,'publisher')
    db.approve('demo','REQ-1',1,'reviewer')
    with pytest.raises(PermissionError): db.publish('demo','REQ-1',1,'reviewer')

def test_sql_input(db):
    activate(db)
    assert db.get("alice' OR TRUE --",'demo','REQ-1',1) is None
    assert db.search('alice',"demo' OR TRUE --",'approval',(1,0,0))==[]
