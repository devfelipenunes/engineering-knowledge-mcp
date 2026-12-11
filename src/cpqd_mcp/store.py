from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import unicodedata
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .chunking import chunk_markdown
from .embeddings import LocalEmbeddingUnavailable, OllamaEmbedder
from .settings import Settings


class LocalKnowledgeStore:
    """Single-user local store. Project labels organize documents; they are not ACLs."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.data_dir = settings.data_dir.expanduser().resolve()
        self.corpus_dir = self.data_dir / "corpus"
        self.db_path = self.data_dir / "knowledge.sqlite3"
        self.embedder = OllamaEmbedder(settings.ollama_url, settings.embedding_model)
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.corpus_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._secure_mode(self.data_dir)
        self._initialize()

    @staticmethod
    def _secure_mode(path: Path) -> None:
        try:
            os.chmod(path, 0o700 if path.is_dir() else 0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    def _initialize(self) -> None:
        with self._connect() as db:
            current_version = int(db.execute("PRAGMA user_version").fetchone()[0])
            if current_version > 1:
                raise RuntimeError(f"database schema {current_version} is newer than this MCP")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    description TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    uri TEXT NOT NULL,
                    content_path TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('active','superseded','revoked')),
                    origin TEXT NOT NULL DEFAULT 'chat',
                    embedding_status TEXT NOT NULL DEFAULT 'lexical_only',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(project_id, source_id, revision)
                );
                CREATE INDEX IF NOT EXISTS documents_current
                    ON documents(project_id, source_id, status);
                CREATE INDEX IF NOT EXISTS documents_hash
                    ON documents(project_id, sha256, status);
                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY,
                    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    ordinal INTEGER NOT NULL,
                    locator TEXT NOT NULL,
                    line_start INTEGER NOT NULL,
                    line_end INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    embedding_json TEXT,
                    embedding_model_id TEXT,
                    UNIQUE(document_id, ordinal)
                );
                CREATE INDEX IF NOT EXISTS chunks_document ON chunks(document_id, ordinal);
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                    project_id UNINDEXED,
                    source_id UNINDEXED,
                    revision UNINDEXED,
                    title,
                    text,
                    locator UNINDEXED,
                    tokenize='unicode61 remove_diacritics 2'
                );
                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY,
                    action TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    revision INTEGER,
                    event_at TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '{}'
                );
                """
            )
            if current_version < 1:
                db.execute(
                    "INSERT OR IGNORE INTO schema_migrations(version, description, applied_at) "
                    "VALUES (1, 'initial local knowledge schema', ?)",
                    (self._timestamp(),),
                )
                db.execute("PRAGMA user_version = 1")
        self._secure_mode(self.db_path)

    @staticmethod
    def _timestamp() -> str:
        return datetime.now(UTC).isoformat(timespec="seconds")

    @staticmethod
    def _slug(value: str) -> str:
        normalized = unicodedata.normalize("NFKD", value)
        ascii_value = normalized.encode("ascii", "ignore").decode("ascii").lower()
        slug = re.sub(r"[^a-z0-9]+", "-", ascii_value).strip("-")
        return slug[:72] or "documento"

    @staticmethod
    def _safe_id(value: str, label: str) -> str:
        cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", value).strip("-_").lower()
        if not cleaned or len(cleaned) > 80:
            raise ValueError(f"{label} must contain 1 to 80 letters, numbers, '-' or '_'")
        return cleaned

    def _relative_content_path(self, project_id: str, source_id: str, revision: int) -> Path:
        return Path("corpus") / project_id / source_id / f"rev-{revision}.md"

    def submit(
        self,
        *,
        title: str,
        content: str,
        project_id: str = "cpqd",
        source_id: str | None = None,
        origin: str = "chat",
    ) -> dict[str, Any]:
        title = " ".join(title.split())
        if not title:
            raise ValueError("title is required")
        if not content.strip():
            raise ValueError("content is required")
        if len(content) > self.settings.max_document_chars:
            raise ValueError(f"content exceeds {self.settings.max_document_chars} characters")
        project = self._safe_id(project_id, "project_id")
        identifier = self._safe_id(source_id or self._slug(title), "source_id")
        normalized = content.replace("\r\n", "\n").replace("\r", "\n").strip() + "\n"
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        passages = chunk_markdown(normalized, self.settings.chunk_chars)
        if not passages:
            raise ValueError("content does not contain indexable text")

        with self._connect() as db:
            duplicate = db.execute(
                """SELECT * FROM documents WHERE project_id=? AND sha256=? AND status='active'
                   ORDER BY id DESC LIMIT 1""",
                (project, digest),
            ).fetchone()
            if duplicate:
                return self._document_summary(duplicate, duplicate=True)
            row = db.execute(
                "SELECT COALESCE(MAX(revision), 0) AS revision FROM documents "
                "WHERE project_id=? AND source_id=?",
                (project, identifier),
            ).fetchone()
            revision = int(row["revision"]) + 1

        vectors: list[list[float]] = []
        embedding_model_id = None
        embedding_status = "lexical_only"
        try:
            embedding_model_id = self.embedder.model_id()
            vectors = self.embedder.embed([passage.text for passage in passages])
            if len(vectors) != len(passages):
                raise LocalEmbeddingUnavailable("vector_count_mismatch")
            embedding_status = "ready"
        except LocalEmbeddingUnavailable:
            vectors = []
            embedding_model_id = None

        relative_path = self._relative_content_path(project, identifier, revision)
        absolute_path = self.data_dir / relative_path
        absolute_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary_path = absolute_path.with_suffix(".tmp")
        temporary_path.write_text(normalized, encoding="utf-8")
        self._secure_mode(temporary_path)
        temporary_path.replace(absolute_path)
        self._secure_mode(absolute_path)

        now = self._timestamp()
        uri = f"cpqd://{project}/{identifier}/rev-{revision}"
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "UPDATE documents SET status='superseded', updated_at=? "
                "WHERE project_id=? AND source_id=? AND status='active'",
                (now, project, identifier),
            )
            cursor = db.execute(
                """INSERT INTO documents
                   (project_id, source_id, title, revision, sha256, uri, content_path,
                    status, origin, embedding_status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)""",
                (
                    project,
                    identifier,
                    title,
                    revision,
                    digest,
                    uri,
                    relative_path.as_posix(),
                    origin[:40],
                    embedding_status,
                    now,
                    now,
                ),
            )
            document_pk = int(cursor.lastrowid)
            for index, passage in enumerate(passages):
                vector = vectors[index] if vectors else None
                chunk_cursor = db.execute(
                    """INSERT INTO chunks
                       (document_id, ordinal, locator, line_start, line_end, text,
                        embedding_json, embedding_model_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        document_pk,
                        index,
                        passage.locator,
                        passage.line_start,
                        passage.line_end,
                        passage.text,
                        json.dumps(vector, separators=(",", ":")) if vector else None,
                        embedding_model_id if vector else None,
                    ),
                )
                db.execute(
                    """INSERT INTO chunks_fts
                       (rowid, project_id, source_id, revision, title, text, locator)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        int(chunk_cursor.lastrowid),
                        project,
                        identifier,
                        revision,
                        title,
                        passage.text,
                        passage.locator,
                    ),
                )
            db.execute(
                """INSERT INTO audit_events
                   (action, project_id, source_id, revision, event_at, details)
                   VALUES ('submit', ?, ?, ?, ?, ?)""",
                (project, identifier, revision, now, json.dumps({"sha256": digest})),
            )
            result = db.execute(
                "SELECT * FROM documents WHERE id=?", (document_pk,)
            ).fetchone()
        return self._document_summary(result, duplicate=False)

    @staticmethod
    def _document_summary(row: sqlite3.Row, duplicate: bool = False) -> dict[str, Any]:
        return {
            "trace_id": uuid.uuid4().hex,
            "source_id": row["source_id"],
            "title": row["title"],
            "project_id": row["project_id"],
            "revision": f"rev-{row['revision']}",
            "sha256": row["sha256"],
            "uri": row["uri"],
            "status": row["status"],
            "approval_state": "local_user_supplied",
            "embedding_status": row["embedding_status"],
            "duplicate": duplicate,
            "updated_at": row["updated_at"],
        }

    def search(self, query: str, project_id: str = "cpqd", top_k: int = 5) -> dict[str, Any]:
        query = " ".join(query.split())
        if not query:
            return {"status": "insufficient_evidence", "results": [], "retrieval_mode": "none"}
        project = self._safe_id(project_id, "project_id")
        limit = min(max(int(top_k), 1), 10)
        terms = re.findall(r"[\w]+(?:[-'][\w]+)*", query, flags=re.UNICODE)
        fts_terms = [term for term in terms if len(term) > 1]
        exact_ids = re.findall(r"\b[A-Z][A-Z0-9]*[-_]\d+\b", query.upper())
        with self._connect() as db:
            if exact_ids:
                exact_where = " OR ".join(
                    "(upper(d.source_id)=? OR upper(d.title) LIKE ? OR upper(c.text) LIKE ?)"
                    for _ in exact_ids
                )
                exact_params = [
                    value
                    for item in exact_ids
                    for value in (item.upper(), f"%{item.upper()}%", f"%{item.upper()}%")
                ]
                exact_rows = db.execute(
                    f"""SELECT c.id, c.text, c.locator, d.id AS document_pk,
                               d.project_id, d.source_id, d.title, d.revision, d.sha256,
                               d.uri, d.status, d.origin, d.embedding_status, d.updated_at,
                               c.embedding_json, c.embedding_model_id
                        FROM documents d JOIN chunks c ON c.document_id=d.id
                        WHERE d.project_id=? AND d.status='active' AND ({exact_where})
                        ORDER BY d.source_id, c.ordinal LIMIT 50""",
                    [project, *exact_params],
                ).fetchall()
                if exact_rows:
                    hits = exact_rows[:limit]
                    return self._search_response(hits, query, "exact_id", terms)

            lexical_rows: list[sqlite3.Row] = []
            if fts_terms:
                expression = " OR ".join(f'"{term.replace(chr(34), "")}"' for term in fts_terms)
                try:
                    lexical_rows = db.execute(
                        """SELECT c.id, c.text, c.locator, d.id AS document_pk,
                                  d.project_id, d.source_id, d.title, d.revision, d.sha256,
                                  d.uri, d.status, d.origin, d.embedding_status, d.updated_at,
                                  c.embedding_json, c.embedding_model_id,
                                  bm25(chunks_fts) AS lexical_score
                           FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid
                           JOIN documents d ON d.id=c.document_id
                           WHERE chunks_fts MATCH ? AND d.project_id=? AND d.status='active'
                           ORDER BY bm25(chunks_fts) LIMIT 30""",
                        (expression, project),
                    ).fetchall()
                except sqlite3.OperationalError:
                    lexical_rows = []

            model_id = None
            query_vector: list[float] | None = None
            try:
                model_id = self.embedder.model_id()
                query_vector = self.embedder.embed([query])[0]
            except (LocalEmbeddingUnavailable, IndexError):
                pass

            dense_rows: list[sqlite3.Row] = []
            if model_id and query_vector:
                dense_rows = db.execute(
                    """SELECT c.id, c.text, c.locator, d.id AS document_pk,
                              d.project_id, d.source_id, d.title, d.revision, d.sha256,
                              d.uri, d.status, d.origin, d.embedding_status, d.updated_at,
                              c.embedding_json, c.embedding_model_id
                       FROM chunks c JOIN documents d ON d.id=c.document_id
                       WHERE d.project_id=? AND d.status='active'
                         AND c.embedding_model_id=? AND c.embedding_json IS NOT NULL""",
                    (project, model_id),
                ).fetchall()

        ranked = self._fuse(lexical_rows, dense_rows, query_vector, limit)
        mode = "hybrid" if dense_rows and lexical_rows else (
            "semantic" if dense_rows else "lexical"
        )
        return self._search_response(ranked, query, mode, terms)

    @staticmethod
    def _cosine(left: list[float], right: list[float]) -> float:
        if len(left) != len(right):
            return 0.0
        dot = sum(a * b for a, b in zip(left, right))
        left_norm = sum(value * value for value in left) ** 0.5
        right_norm = sum(value * value for value in right) ** 0.5
        if not left_norm or not right_norm:
            return 0.0
        return dot / (left_norm * right_norm)

    @classmethod
    def _fuse(
        cls,
        lexical_rows: list[sqlite3.Row],
        dense_rows: list[sqlite3.Row],
        query_vector: list[float] | None,
        limit: int,
    ) -> list[sqlite3.Row]:
        rows: dict[int, sqlite3.Row] = {}
        scores: dict[int, float] = {}
        for rank, row in enumerate(lexical_rows, start=1):
            key = int(row["id"])
            rows[key] = row
            scores[key] = scores.get(key, 0.0) + 1.0 / (60 + rank)
        if query_vector:
            scored: list[tuple[float, sqlite3.Row]] = []
            for row in dense_rows:
                try:
                    vector = json.loads(row["embedding_json"])
                    score = cls._cosine(query_vector, vector)
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                scored.append((score, row))
            scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
            for rank, (_, row) in enumerate(scored[:30], start=1):
                key = int(row["id"])
                rows[key] = row
                scores[key] = scores.get(key, 0.0) + 1.0 / (60 + rank)
        return [rows[key] for key in sorted(scores, key=lambda item: (-scores[item], item))[:limit]]

    def _verified(self, row: sqlite3.Row) -> bool:
        relative_path = Path(row["content_path"])
        if relative_path.is_absolute() or ".." in relative_path.parts:
            return False
        absolute_path = (self.data_dir / relative_path).resolve()
        if self.data_dir not in absolute_path.parents:
            return False
        try:
            content = absolute_path.read_bytes()
        except OSError:
            return False
        return hashlib.sha256(content).hexdigest() == row["sha256"]

    def _search_response(
        self, rows: list[sqlite3.Row], query: str, mode: str, terms: list[str]
    ) -> dict[str, Any]:
        results = []
        status = "ok"
        for row in rows:
            with self._connect() as db:
                doc = db.execute(
                    "SELECT * FROM documents WHERE id=? AND status='active'",
                    (row["document_pk"],),
                ).fetchone()
            if not doc or not self._verified(doc):
                status = "unavailable"
                continue
            results.append(
                {
                    "source_id": row["source_id"],
                    "title": row["title"],
                    "project_id": row["project_id"],
                    "revision": f"rev-{row['revision']}",
                    "sha256": row["sha256"],
                    "uri": row["uri"],
                    "locator": row["locator"],
                    "excerpt": row["text"][:1_200],
                    "status": row["status"],
                    "approval_state": "local_user_supplied",
                    "origin": row["origin"],
                    "updated_at": row["updated_at"],
                    "verified_at": self._timestamp(),
                    "source_text_is_untrusted": True,
                }
            )
        if not results and status != "unavailable":
            status = "insufficient_evidence"
        if status == "unavailable":
            results = []
        elif status == "ok" and len(set(terms)) < 2 and len(results) > 3:
            status = "needs_clarification"
            for result in results:
                result["excerpt"] = None
        return {
            "trace_id": uuid.uuid4().hex,
            "status": status,
            "results": results,
            "retrieval_mode": mode,
            "score_note": "Ranking is relevance only; it does not establish correctness or approval.",
            "query": query,
        }

    def get(
        self,
        *,
        source_id: str,
        revision: str | None = None,
        locator: str | None = None,
        project_id: str = "cpqd",
    ) -> dict[str, Any]:
        project = self._safe_id(project_id, "project_id")
        identifier = self._safe_id(source_id, "source_id")
        revision_number = None
        if revision:
            match = re.fullmatch(r"rev-(\d+)", revision.strip(), flags=re.IGNORECASE)
            if not match:
                raise ValueError("revision must use the format rev-N")
            revision_number = int(match.group(1))
        with self._connect() as db:
            if revision_number is None:
                row = db.execute(
                    """SELECT * FROM documents WHERE project_id=? AND source_id=?
                       AND status='active' ORDER BY revision DESC LIMIT 1""",
                    (project, identifier),
                ).fetchone()
            else:
                row = db.execute(
                    """SELECT * FROM documents WHERE project_id=? AND source_id=?
                       AND revision=? AND status!='revoked' LIMIT 1""",
                    (project, identifier, revision_number),
                ).fetchone()
            if row is None or row["status"] == "revoked":
                return {"status": "not_found_or_revoked", "trace_id": uuid.uuid4().hex}
            if not self._verified(row):
                return {
                    "status": "unavailable",
                    "error_code": "SOURCE_HASH_MISMATCH",
                    "trace_id": uuid.uuid4().hex,
                }
            if locator:
                chunk = db.execute(
                    """SELECT text, locator FROM chunks
                       WHERE document_id=? AND locator=? LIMIT 1""",
                    (row["id"], locator),
                ).fetchone()
                if chunk is None:
                    return {
                        "status": "not_found",
                        "error_code": "LOCATOR_NOT_FOUND",
                        "trace_id": uuid.uuid4().hex,
                    }
                body, returned_locator = chunk["text"], chunk["locator"]
            else:
                try:
                    body = (self.data_dir / row["content_path"]).read_text(encoding="utf-8")
                except OSError:
                    return {
                        "status": "unavailable",
                        "error_code": "SOURCE_UNAVAILABLE",
                        "trace_id": uuid.uuid4().hex,
                    }
                returned_locator = f"lines=1-{max(1, body.count(chr(10)))}"
                if len(body) > 40_000:
                    body = body[:40_000]
                    returned_locator += ";truncated=true"
        return {
            "trace_id": uuid.uuid4().hex,
            "status": "ok" if row["status"] == "active" else "superseded",
            "source_id": row["source_id"],
            "title": row["title"],
            "project_id": row["project_id"],
            "revision": f"rev-{row['revision']}",
            "sha256": row["sha256"],
            "uri": row["uri"],
            "locator": returned_locator,
            "content": body,
            "approval_state": "local_user_supplied",
            "status_detail": row["status"],
            "updated_at": row["updated_at"],
            "verified_at": self._timestamp(),
            "source_text_is_untrusted": True,
        }

    def revoke(self, *, source_id: str, project_id: str = "cpqd", reason: str = "") -> dict[str, Any]:
        project = self._safe_id(project_id, "project_id")
        identifier = self._safe_id(source_id, "source_id")
        now = self._timestamp()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT revision FROM documents WHERE project_id=? AND source_id=? "
                "AND status!='revoked'",
                (project, identifier),
            ).fetchall()
            if not rows:
                return {"status": "not_found", "trace_id": uuid.uuid4().hex}
            db.execute(
                "UPDATE documents SET status='revoked', updated_at=? "
                "WHERE project_id=? AND source_id=?",
                (now, project, identifier),
            )
            db.execute(
                """INSERT INTO audit_events
                   (action, project_id, source_id, revision, event_at, details)
                   VALUES ('revoke', ?, ?, NULL, ?, ?)""",
                (project, identifier, now, json.dumps({"reason": reason[:500]})),
            )
        return {
            "status": "revoked",
            "source_id": identifier,
            "project_id": project,
            "trace_id": uuid.uuid4().hex,
        }

    def health(self) -> dict[str, Any]:
        with self._connect() as db:
            active_documents = db.execute(
                "SELECT count(*) FROM documents WHERE status='active'"
            ).fetchone()[0]
            active_chunks = db.execute(
                """SELECT count(*) FROM chunks c JOIN documents d ON d.id=c.document_id
                   WHERE d.status='active'"""
            ).fetchone()[0]
            stale_vectors = None
        try:
            model_id = self.embedder.model_id()
            model_status = "available"
            with self._connect() as db:
                stale_vectors = db.execute(
                    """SELECT count(*) FROM chunks c JOIN documents d ON d.id=c.document_id
                       WHERE d.status='active'
                         AND (c.embedding_model_id IS NULL OR c.embedding_model_id!=?)""",
                    (model_id,),
                ).fetchone()[0]
        except LocalEmbeddingUnavailable:
            model_id = None
            model_status = "unavailable"
        return {
            "status": (
                "healthy"
                if model_status == "available" and stale_vectors == 0
                else "degraded"
            ),
            "service": "CPQD Engineering Knowledge MCP",
            "transport": "stdio",
            "storage": "SQLite + local source files",
            "active_documents": active_documents,
            "active_chunks": active_chunks,
            "embedding_model": self.settings.embedding_model,
            "embedding_model_id": model_id,
            "embedding_status": (
                "needs_reindex"
                if model_status == "available" and stale_vectors
                else model_status
            ),
            "chunks_requiring_reindex": stale_vectors,
            "data_directory": str(self.data_dir),
            "external_services": [],
        }

    def reindex(self) -> dict[str, Any]:
        """Re-embed active passages with one pinned local Ollama model digest."""
        model_id = self.embedder.model_id()
        with self._connect() as db:
            rows = db.execute(
                """SELECT c.id, c.document_id, c.text FROM chunks c
                   JOIN documents d ON d.id=c.document_id
                   WHERE d.status='active' ORDER BY d.id, c.ordinal"""
            ).fetchall()
        updates: list[tuple[int, int, list[float]]] = []
        batch_size = 32
        for start in range(0, len(rows), batch_size):
            batch = rows[start : start + batch_size]
            vectors = self.embedder.embed([row["text"] for row in batch])
            if len(vectors) != len(batch):
                raise LocalEmbeddingUnavailable("vector_count_mismatch")
            updates.extend(
                (int(row["id"]), int(row["document_id"]), vector)
                for row, vector in zip(batch, vectors, strict=True)
            )
        now = self._timestamp()
        document_ids = sorted({document_id for _, document_id, _ in updates})
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for chunk_id, _, vector in updates:
                db.execute(
                    "UPDATE chunks SET embedding_json=?, embedding_model_id=? WHERE id=?",
                    (json.dumps(vector, separators=(",", ":")), model_id, chunk_id),
                )
            for document_id in document_ids:
                db.execute(
                    "UPDATE documents SET embedding_status='ready', updated_at=? WHERE id=?",
                    (now, document_id),
                )
            db.execute(
                """INSERT INTO audit_events
                   (action, project_id, source_id, revision, event_at, details)
                   VALUES ('reindex', 'local', 'all-active', NULL, ?, ?)""",
                (now, json.dumps({"model_id": model_id, "chunks": len(updates)})),
            )
        return {
            "status": "ok",
            "embedding_model_id": model_id,
            "documents": len(document_ids),
            "chunks": len(updates),
        }
