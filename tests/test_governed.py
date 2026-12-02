import os
from hashlib import sha256
import pytest
from psycopg import connect
from knowledge.governed import Governed
from knowledge.integrated import Encoder

@pytest.fixture(scope='module')
def encoder():return Encoder()

@pytest.fixture
def db(encoder):
    dsn=os.environ['TEST_DATABASE_URL']
    with connect(dsn) as c:c.execute('DROP TABLE IF EXISTS lab_audit,lab_chunk,lab_revision,lab_source,revision,document_head,model_config')
    db=Governed(dsn,encoder);db.migrate();return db

def submit(db,rev=1,source='REQ-201',readers=('alice',),raw=b'# Policy\nExternal requests require a five second timeout.',**kw):
    db.ingest('researcher','demo',source,rev,'policy.md',raw,readers,**kw)
def activate(db,rev=1,source='REQ-201',**kw):
    submit(db,rev,source,**kw);db.approve('demo',source,rev,'reviewer');db.publish('demo',source,rev,'publisher')

def test_persisted_provenance(db):
    raw=b'# Policy\nExternal requests require a five second timeout.'
    submit(db,raw=raw)
    assert not db.query('alice','demo','REQ-201')['evidence']
    db.approve('demo','REQ-201',1,'reviewer')
    assert not db.query('alice','demo','REQ-201')['evidence']
    db.publish('demo','REQ-201',1,'publisher')
    e=db.query('alice','demo','REQ-201')['evidence'][0]
    assert e['original_hash']==sha256(raw).hexdigest() and e['hash']==sha256(e['excerpt'].encode()).hexdigest()
    assert db.read('alice','REQ-201',1,e['locator'])['evidence'][0]==e
    assert not db.read('bob','REQ-201',1,e['locator'])['evidence']
    with connect(db.dsn) as c:
        assert bytes(c.execute("SELECT original FROM lab_revision").fetchone()[0])==raw
        assert c.execute("SELECT event FROM lab_audit ORDER BY id").fetchall()==[('submit',),('approve',),('publish',)]

def test_immutable_and_idempotent(db):
    submit(db);submit(db)
    with pytest.raises(ValueError,match='immutable'):submit(db,raw=b'Changed')
    with connect(db.dsn) as c:assert c.execute("SELECT count(*) FROM lab_audit").fetchone()[0]==1

def test_atomic_and_revoke(db):
    activate(db);submit(db,2,readers=('bob',));db.approve('demo','REQ-201',2,'reviewer')
    with pytest.raises(RuntimeError):db.publish('demo','REQ-201',2,'publisher',inject_failure=True)
    assert db.query('alice','demo','REQ-201')['evidence'][0]['revision']==1
    db.publish('demo','REQ-201',2,'publisher')
    assert not db.query('alice','demo','REQ-201')['evidence']
    assert db.query('bob','demo','REQ-201')['evidence'][0]['revision']==2
    db.revoke('demo','REQ-201',2,'publisher')
    assert not db.query('bob','demo','REQ-201')['evidence']

def test_roles(db):
    with pytest.raises(PermissionError):db.ingest('alice','demo','REQ-201',1,'p.md',b'x',['alice'])
    submit(db)
    with pytest.raises(PermissionError):db.approve('demo','REQ-201',1,'researcher')
    with pytest.raises(PermissionError):db.publish('demo','REQ-201',1,'reviewer')
    with pytest.raises(PermissionError):db.revoke('demo','REQ-201',1,'alice')

def test_conflict_visible_only(db):
    activate(db,source='REQ-201',conflicts=('ADR-202',))
    activate(db,source='ADR-202',readers=('alice','bob'))
    assert db.query('alice','demo','REQ-201')['status']=='conflict'
    assert db.query('bob','demo','ADR-202')['status']=='ok'
    db.revoke('demo','ADR-202',1,'publisher')
    assert db.query('alice','demo','REQ-201')['status']=='ok'
