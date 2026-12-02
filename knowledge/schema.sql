CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS document_head (
 project text NOT NULL, source text NOT NULL, current_rev int NOT NULL DEFAULT 0,
 PRIMARY KEY(project,source)
);
CREATE TABLE IF NOT EXISTS revision (
 project text NOT NULL, source text NOT NULL, rev int NOT NULL CHECK(rev>0),
 owner text NOT NULL, approver text, body text NOT NULL, digest text NOT NULL,
 readers text[] NOT NULL, embedding vector(3) NOT NULL,
 state text NOT NULL DEFAULT 'proposed' CHECK(state IN ('proposed','approved','published','superseded','revoked')),
 fts tsvector GENERATED ALWAYS AS (to_tsvector('simple'::regconfig,source||' '||body)) STORED,
 PRIMARY KEY(project,source,rev),
 FOREIGN KEY(project,source) REFERENCES document_head(project,source),
 CHECK(approver IS NULL OR approver<>owner)
);
CREATE INDEX IF NOT EXISTS revision_fts ON revision USING gin(fts);
