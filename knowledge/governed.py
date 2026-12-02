"""Persisted administrative workflow with fixed lab identities.
Separate tables; no corporate ACL authority or RLS. No unrestricted remote ingestion.
"""
from hashlib import sha256
from uuid import uuid4
from psycopg import connect
from .integrated import Integrated,MODEL,REV,DIM,IDS
from .ingestion import parse

SCHEMA="""
CREATE TABLE IF NOT EXISTS lab_source (
 project text NOT NULL, source text NOT NULL, head int NOT NULL DEFAULT 0,
 PRIMARY KEY(project,source)
);
CREATE TABLE IF NOT EXISTS lab_revision (
 project text NOT NULL, source text NOT NULL, rev int NOT NULL CHECK(rev>0),
 original bytea NOT NULL, original_hash text NOT NULL, parser text NOT NULL,
 origin text NOT NULL, owner text NOT NULL, scope text NOT NULL, readers text[] NOT NULL,
 conflicts text[] NOT NULL DEFAULT '{}', state text NOT NULL DEFAULT 'proposed',
 approver text, verified_at timestamptz,
 PRIMARY KEY(project,source,rev), FOREIGN KEY(project,source) REFERENCES lab_source,
 CHECK(state IN ('proposed','approved','published','revoked','superseded'))
);
CREATE TABLE IF NOT EXISTS lab_chunk (
 project text NOT NULL, source text NOT NULL, rev int NOT NULL, locator text NOT NULL,
 body text NOT NULL, digest text NOT NULL, embedding vector(384) NOT NULL,
 fts tsvector GENERATED ALWAYS AS (to_tsvector('simple'::regconfig,body)) STORED,
 PRIMARY KEY(project,source,rev,locator), FOREIGN KEY(project,source,rev) REFERENCES lab_revision
);
CREATE TABLE IF NOT EXISTS lab_audit (
 id bigserial PRIMARY KEY, at timestamptz DEFAULT now(), actor text NOT NULL,
 event text NOT NULL, project text NOT NULL, source text NOT NULL, rev int NOT NULL
);
"""
ROLES={'researcher':'submit','reviewer':'approve','publisher':'publish','alice':'read','bob':'read'}

class Governed(Integrated):
    def migrate(self):
        super().migrate()
        with connect(self.dsn) as c: c.execute(SCHEMA)
    def permit(self,actor,project,role):
        if project!='demo' or ROLES.get(actor)!=role: raise PermissionError('access_not_confirmed')
    def audit(self,c,actor,event,project,source,rev):
        c.execute("INSERT INTO lab_audit(actor,event,project,source,rev) VALUES (%s,%s,%s,%s,%s)",(actor,event,project,source,rev))
    def lock(self,c,project,source):
        return c.execute("SELECT head FROM lab_source WHERE project=%s AND source=%s FOR UPDATE",(project,source)).fetchone()
    def ingest(self,actor,project,source,rev,filename,raw,readers,origin='synthetic://fixture',scope='demo',conflicts=()):
        self.permit(actor,project,'submit')
        if origin!='synthetic://fixture' or scope!='demo' or type(rev)!=int or rev<1 or not IDS.fullmatch(source) or source!=source.upper() or not set(readers)<= {'alice','bob'} or not readers:
            raise ValueError('invalid_metadata')
        if any(not IDS.fullmatch(x) or x==source for x in conflicts): raise ValueError('invalid_conflict')
        parsed=parse(filename,raw)
        vectors=[self.encoder.encode(x.text) for x in parsed.chunks]
        readers=sorted(set(readers)); conflicts=sorted(set(conflicts))
        with connect(self.dsn) as c:
            self._verify(c)
            c.execute("INSERT INTO lab_source(project,source) VALUES (%s,%s) ON CONFLICT DO NOTHING",(project,source))
            self.lock(c,project,source)
            old=c.execute("SELECT original_hash,parser,readers,origin,scope,conflicts FROM lab_revision WHERE project=%s AND source=%s AND rev=%s",(project,source,rev)).fetchone()
            if old:
                if old!=(parsed.digest,parsed.parser,readers,origin,scope,conflicts): raise ValueError('immutable_revision')
                return
            c.execute("""INSERT INTO lab_revision(project,source,rev,original,original_hash,parser,origin,owner,scope,readers,conflicts)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(project,source,rev,raw,parsed.digest,parsed.parser,origin,actor,scope,readers,conflicts))
            for chunk,vec in zip(parsed.chunks,vectors):
                c.execute("INSERT INTO lab_chunk(project,source,rev,locator,body,digest,embedding) VALUES (%s,%s,%s,%s,%s,%s,%s::vector)",(project,source,rev,chunk.locator,chunk.text,sha256(chunk.text.encode()).hexdigest(),str(vec)))
            self.audit(c,actor,'submit',project,source,rev)

    def approve(self,project,source,rev,actor):
        self.permit(actor,project,'approve')
        with connect(self.dsn) as c:
            self.lock(c,project,source)
            row=c.execute("UPDATE lab_revision SET state='approved',approver=%s,verified_at=now() WHERE project=%s AND source=%s AND rev=%s AND state='proposed' AND owner<>%s RETURNING rev",(actor,project,source,rev,actor)).fetchone()
            if not row: raise PermissionError('invalid_approval')
            self.audit(c,actor,'approve',project,source,rev)

    def publish(self,project,source,rev,actor,*,inject_failure=False):
        self.permit(actor,project,'publish')
        with connect(self.dsn) as c:
            head=self.lock(c,project,source)
            if not head or rev<=head[0]: raise PermissionError('invalid_publication')
            row=c.execute("UPDATE lab_revision SET state='published' WHERE project=%s AND source=%s AND rev=%s AND state='approved' AND approver<>%s AND owner<>%s RETURNING rev",(project,source,rev,actor,actor)).fetchone()
            if not row: raise PermissionError('invalid_publication')
            c.execute("UPDATE lab_revision SET state='superseded' WHERE project=%s AND source=%s AND rev=%s AND state='published'",(project,source,head[0]))
            if inject_failure: raise RuntimeError('injected_failure')
            c.execute("UPDATE lab_source SET head=%s WHERE project=%s AND source=%s",(rev,project,source))
            self.audit(c,actor,'publish',project,source,rev)

    def revoke(self,project,source,rev,actor):
        self.permit(actor,project,'publish')
        with connect(self.dsn) as c:
            self.lock(c,project,source)
            row=c.execute("UPDATE lab_revision SET state='revoked' WHERE project=%s AND source=%s AND rev=%s AND state<>'revoked' RETURNING rev",(project,source,rev)).fetchone()
            if row: self.audit(c,actor,'revoke',project,source,rev)

    @staticmethod
    def result(status,rows=()):
        return dict(status=status,trace_id=str(uuid4()),evidence=[dict(source_id=s,revision=r,locator=l,excerpt=b,hash=h,original_hash=o,origin=origin,approval_by=a,verified_at=t.isoformat(),project_id='demo',scope=scope,approval='approved') for s,r,l,b,h,o,origin,a,t,scope in rows])

    def query(self,actor,project,query,top_k=5,scope=None):
        if type(top_k)!=int or not 1<=top_k<=20 or not query.strip() or len(query)>1000: raise ValueError('invalid_query')
        try: self.permit(actor,project,'read')
        except PermissionError: return self.result('access_not_confirmed')
        if scope not in (None,'demo'): return self.result('insufficient_evidence')
        ids=sorted(set(x.upper() for x in IDS.findall(query)))
        # Embed query outside transaction. Filter eligibility in one SQL snapshot.
        v=self.encoder.encode(query) if not ids else [0.0]*DIM
        with connect(self.dsn) as c:
            self._verify(c)
            rows=c.execute("""WITH eligible AS MATERIALIZED (
              SELECT r.source,r.rev,k.locator,k.body,k.digest,r.original_hash,r.origin,r.approver,r.verified_at,r.scope,r.conflicts,k.embedding,k.fts
              FROM lab_revision r JOIN lab_source s USING(project,source) JOIN lab_chunk k USING(project,source,rev)
              WHERE r.project=%s AND r.rev=s.head AND r.state='published' AND %s=ANY(r.readers)
            ), scored AS (
              SELECT *,CASE WHEN %s THEN 0 ELSE 1-(embedding <=> %s::vector) END AS similarity,
              ts_rank(fts,websearch_to_tsquery('simple',%s)) AS lexical FROM eligible
            ), dense AS (
              SELECT source,locator,row_number() OVER(ORDER BY similarity DESC,source,locator) AS rank FROM scored WHERE similarity>=0.45
            ), lex AS (
              SELECT source,locator,row_number() OVER(ORDER BY lexical DESC,source,locator) AS rank FROM scored WHERE lexical>0
            ), hits AS (
              SELECT s.* FROM scored s LEFT JOIN dense d USING(source,locator) LEFT JOIN lex l USING(source,locator)
              WHERE CASE WHEN %s THEN upper(s.source)=ANY(%s) ELSE d.rank IS NOT NULL OR (l.rank IS NOT NULL AND s.similarity>=0.30) END
              ORDER BY coalesce(1.0/(60+d.rank),0)+coalesce(1.0/(60+l.rank),0) DESC,s.source,s.locator LIMIT %s
            )
            SELECT h.source,h.rev,h.locator,h.body,h.digest,h.original_hash,h.origin,h.approver,h.verified_at,h.scope,
              EXISTS(SELECT 1 FROM eligible e WHERE e.source=ANY(h.conflicts) OR h.source=ANY(e.conflicts)) FROM hits h
            """,(project,actor,bool(ids),str(v),query,bool(ids),ids,top_k)).fetchall()
            return self.result('conflict' if any(r[-1] for r in rows) else 'ok' if rows else 'insufficient_evidence',[r[:-1] for r in rows])

    def read(self,actor,source,revision,locator):
        try: self.permit(actor,'demo','read')
        except PermissionError: return self.result('access_not_confirmed')
        with connect(self.dsn) as c:
            self._verify(c)
            row=c.execute("""SELECT r.source,r.rev,k.locator,k.body,k.digest,r.original_hash,r.origin,r.approver,r.verified_at,r.scope
            FROM lab_revision r JOIN lab_source s USING(project,source) JOIN lab_chunk k USING(project,source,rev)
            WHERE r.project='demo' AND r.source=%s AND r.rev=%s AND r.rev=s.head AND r.state='published' AND k.locator=%s AND %s=ANY(r.readers)""",(source,revision,locator,actor)).fetchone()
            return self.result('ok',[row]) if row else self.result('access_not_confirmed')
