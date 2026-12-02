"""Local synthetic integrated lab. Not a corporate identity or authorization service."""
from pathlib import Path
from uuid import uuid4
import re
from threading import Lock
from psycopg import connect
from sentence_transformers import SentenceTransformer
from .postgres import Postgres, DDL

MODEL='sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2'
REV='e8f8c211226b894fcb81acc59f3b34ba3efd5f42'
DIM=384
IDS=re.compile(r'\b[A-Z]{2,12}-[0-9]+\b',re.I)

class Encoder:
    def __init__(self):
        self.model=SentenceTransformer(MODEL,revision=REV,device='cpu')
        if self.model.get_sentence_embedding_dimension()!=DIM: raise RuntimeError('model_dimension')
        self.lock=Lock()
    def encode(self,text):
        with self.lock:
            return self.model.encode(text,normalize_embeddings=True).tolist()

class Integrated(Postgres):
    def __init__(self,dsn,encoder):
        super().__init__(dsn)
        self.encoder=encoder

    def migrate(self):
        with connect(self.dsn) as c:
            c.execute(DDL.replace('vector(3)','vector(384)'))
            c.execute("ALTER TABLE revision ADD COLUMN IF NOT EXISTS verified_at timestamptz")
            c.execute("CREATE TABLE IF NOT EXISTS model_config(singleton boolean PRIMARY KEY CHECK(singleton), model text NOT NULL, revision text NOT NULL, dimension int NOT NULL)")
            c.execute("INSERT INTO model_config VALUES (true,%s,%s,%s) ON CONFLICT DO NOTHING",(MODEL,REV,DIM))
            self._verify(c)

    def _verify(self,c):
        row=c.execute("SELECT model,revision,dimension FROM model_config WHERE singleton").fetchone()
        if row!=(MODEL,REV,DIM): raise RuntimeError('embedding_space_mismatch')
        typ=c.execute("SELECT format_type(atttypid,atttypmod) FROM pg_attribute WHERE attrelid='revision'::regclass AND attname='embedding'").fetchone()
        if typ!=('vector(384)',): raise RuntimeError('embedding_dimension_mismatch')

    def approve(self,project,source,rev,actor):
        with connect(self.dsn) as c:
            r=c.execute("UPDATE revision SET state='approved',approver=%s,verified_at=now() WHERE project=%s AND source=%s AND rev=%s AND state='proposed' AND owner<>%s RETURNING rev",(actor,project,source,rev,actor)).fetchone()
            if not r: raise PermissionError('invalid_approval')

    def add_synthetic(self,source,body,readers,rev=1):
        self.submit('demo',source,rev,'researcher',body,readers,self.encoder.encode(body))
        self.approve('demo',source,rev,'reviewer')
        self.publish('demo',source,rev,'publisher')

    @staticmethod
    def result(status,rows=()):
        return dict(status=status,trace_id=str(uuid4()),evidence=[dict(source_id=s,revision=r,excerpt=b,hash=h,approval_by=a,verified_at=t.isoformat(),project_id='demo',locator='section-1',origin='synthetic://fixture',approval='approved',scope='demo') for s,r,b,h,a,t in rows])

    def query(self,actor,project,query,top_k=5,scope=None):
        if type(top_k)!=int or not 1<=top_k<=20 or not query.strip() or len(query)>1000: raise ValueError('invalid_query')
        if actor not in {'alice','bob'} or project!='demo': return self.result('access_not_confirmed')
        if scope not in (None,'demo'): return self.result('insufficient_evidence')
        ids=sorted(set(x.upper() for x in IDS.findall(query)))
        # Explicit identifiers never fall back to unrelated semantic neighbors.
        with connect(self.dsn) as c:
            self._verify(c)
            if ids:
                rows=c.execute("""SELECT r.source,r.rev,r.body,r.digest,r.approver,r.verified_at
                    FROM revision r JOIN document_head h USING(project,source)
                    WHERE r.project=%s AND r.rev=h.current_rev AND r.state='published'
                    AND %s=ANY(r.readers) AND upper(r.source)=ANY(%s)
                    ORDER BY r.source LIMIT %s""",(project,actor,ids,top_k)).fetchall()
            else:
                v=self.encoder.encode(query)
                rows=c.execute("""WITH eligible AS MATERIALIZED (
                    SELECT r.* FROM revision r JOIN document_head h USING(project,source)
                    WHERE r.project=%s AND r.rev=h.current_rev AND r.state='published' AND %s=ANY(r.readers)
                ), scored AS (
                    SELECT *,1-(embedding <=> %s::vector) AS similarity,
                    ts_rank(fts,websearch_to_tsquery('simple',%s)) AS lexical FROM eligible
                ), dense AS (
                    SELECT source,row_number() OVER(ORDER BY similarity DESC,source) AS rank FROM scored WHERE similarity>=0.45
                ), lex AS (
                    SELECT source,row_number() OVER(ORDER BY lexical DESC,source) AS rank FROM scored WHERE lexical>0
                )
                SELECT s.source,s.rev,s.body,s.digest,s.approver,s.verified_at FROM scored s
                LEFT JOIN dense d USING(source) LEFT JOIN lex l USING(source)
                WHERE d.rank IS NOT NULL OR (l.rank IS NOT NULL AND s.similarity>=0.30)
                ORDER BY coalesce(1.0/(60+d.rank),0)+coalesce(1.0/(60+l.rank),0) DESC,s.source LIMIT %s
                """,(project,actor,str(v),query,top_k)).fetchall()
            return self.result('ok' if rows else 'insufficient_evidence',rows)

    def read(self,actor,source,revision,locator):
        if actor not in {'alice','bob'} or locator!='section-1': return self.result('access_not_confirmed')
        with connect(self.dsn) as c:
            self._verify(c)
            row=c.execute("""SELECT r.source,r.rev,r.body,r.digest,r.approver,r.verified_at
            FROM revision r JOIN document_head h USING(project,source) WHERE r.project='demo'
            AND r.source=%s AND r.rev=%s AND r.rev=h.current_rev AND r.state='published' AND %s=ANY(r.readers)""",(source,revision,actor)).fetchone()
            return self.result('ok',[row]) if row else self.result('access_not_confirmed')
