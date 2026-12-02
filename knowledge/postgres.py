"""Experimental persistent adapter; caller identity must be authenticated externally.
All SQL is parameterized. This is not yet wired to the HTTP server.
"""
from pathlib import Path
from psycopg.types.json import Jsonb
from psycopg import connect
from hashlib import sha256

DDL=Path(__file__).with_name('schema.sql').read_text()

class Postgres:
    def __init__(self,dsn): self.dsn=dsn

    def migrate(self):
        with connect(self.dsn) as c:
            c.execute(DDL)

    def submit(self,project,source,rev,owner,body,readers,embedding):
        with connect(self.dsn) as c:
            c.execute("INSERT INTO document_head(project,source) VALUES (%s,%s) ON CONFLICT DO NOTHING",(project,source))
            c.execute("SELECT current_rev FROM document_head WHERE project=%s AND source=%s FOR UPDATE",(project,source))
            row=c.execute("""INSERT INTO revision(project,source,rev,owner,body,digest,readers,embedding)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s::vector) ON CONFLICT DO NOTHING RETURNING rev""",(project,source,rev,owner,body,sha256(body.encode()).hexdigest(),list(sorted(set(readers))),str(list(embedding)))).fetchone()
            if not row:
                stored=c.execute("SELECT owner,body,readers,embedding::text FROM revision WHERE project=%s AND source=%s AND rev=%s",(project,source,rev)).fetchone()
                import json
                if stored[:3]!=(owner,body,list(sorted(set(readers)))) or json.loads(stored[3])!=list(embedding): raise ValueError('immutable_revision')

    def approve(self,project,source,rev,actor):
        with connect(self.dsn) as c:
            r=c.execute("UPDATE revision SET state='approved',approver=%s WHERE project=%s AND source=%s AND rev=%s AND state='proposed' AND owner<>%s RETURNING rev",(actor,project,source,rev,actor)).fetchone()
            if not r: raise PermissionError('invalid_approval')

    def publish(self,project,source,rev,actor,*,inject_failure=False):
        with connect(self.dsn) as c:
            head=c.execute("SELECT current_rev FROM document_head WHERE project=%s AND source=%s FOR UPDATE",(project,source)).fetchone()
            if not head or rev<=head[0]: raise PermissionError('invalid_publication')
            r=c.execute("UPDATE revision SET state='published' WHERE project=%s AND source=%s AND rev=%s AND state='approved' AND owner<>%s AND approver<>%s RETURNING rev",(project,source,rev,actor,actor)).fetchone()
            if not r: raise PermissionError('invalid_publication')
            c.execute("UPDATE revision SET state='superseded' WHERE project=%s AND source=%s AND rev=%s AND state='published'",(project,source,head[0]))
            if inject_failure: raise RuntimeError('injected transaction failure')
            c.execute("UPDATE document_head SET current_rev=%s WHERE project=%s AND source=%s",(rev,project,source))

    def revoke(self,project,source,rev):
        with connect(self.dsn) as c:
            c.execute("SELECT current_rev FROM document_head WHERE project=%s AND source=%s FOR UPDATE",(project,source))
            c.execute("UPDATE revision SET state='revoked' WHERE project=%s AND source=%s AND rev=%s",(project,source,rev))

    def get(self,actor,project,source,rev):
        with connect(self.dsn) as c:
            return c.execute("""SELECT r.source,r.rev,r.body,r.digest FROM revision r JOIN document_head h USING(project,source)
            WHERE r.project=%s AND r.source=%s AND r.rev=%s AND r.rev=h.current_rev AND r.state='published' AND %s=ANY(r.readers)""",(project,source,rev,actor)).fetchone()

    def search(self,actor,project,query,embedding,limit=5):
        if not 1<=limit<=20: raise ValueError('invalid_limit')
        with connect(self.dsn) as c:
            return c.execute("""WITH eligible AS MATERIALIZED (
              SELECT r.* FROM revision r JOIN document_head h USING(project,source)
              WHERE r.project=%s AND r.rev=h.current_rev AND r.state='published' AND %s=ANY(r.readers)
            ), lexical AS (
              SELECT source, row_number() OVER(ORDER BY ts_rank(fts,websearch_to_tsquery('simple',%s)) DESC, source) AS rank
              FROM eligible WHERE fts @@ websearch_to_tsquery('simple',%s)
            ), dense AS (
              SELECT source,row_number() OVER(ORDER BY embedding <=> %s::vector,source) AS rank FROM eligible
            ) SELECT e.source,e.rev,e.body,e.digest FROM eligible e LEFT JOIN lexical l USING(source) LEFT JOIN dense d USING(source)
            ORDER BY (lower(e.source)=lower(%s)) DESC,
              coalesce(1.0/(60+l.rank),0)+coalesce(1.0/(60+d.rank),0) DESC,e.source LIMIT %s
            """,(project,actor,query,query,str(list(embedding)),query,limit)).fetchall()
