# Engineering Knowledge MCP

Public synthetic-only validation lab. Never upload corporate documents, tokens, or real project identifiers. Not production-ready.

## Run
```sh
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q
```

Core tests cover lifecycle, roles, exact IDs, PT/EN retrieval, provenance, conflicting evidence, access denial and revocation. HTTP tests start the actual local MCP server, initialize an SDK session, list/call tools, reject invalid credentials and compare two identities.

The ranking uses hashed token features and lexical gating, not semantic embeddings. Storage and audit are in memory. Static bearer tokens are strictly a local test double, not OAuth. The HTTP adapter is single-project. Conflict evidence can be truncated at top_k. Inert text tests do not prove agent prompt-injection resistance.

Next: transactional PostgreSQL/pgvector, structural ingestion, independent retrieval evaluation, corporate OAuth and real Codex experiments. No corporate deployment without approval.
