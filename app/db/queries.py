# Raw SQL as module-level string constants.
# Named parameters use %(name)s syntax (psycopg2).
# No f-strings. No string concatenation. Every query is parameterized.
#
# EXTENSION POINT: Add new queries here when adding database tables.
# Follow the pattern: one constant per SQL statement, UPPER_SNAKE_CASE name.
# Use %(param_name)s for all user-supplied values — never interpolate directly.

# ─── API Keys ─────────────────────────────────────────────────────────────────

CREATE_API_KEY = """
    INSERT INTO api_keys (id, key_hash, lookup_hash, name, tenant_id, role, created_at)
    VALUES (%(id)s, %(key_hash)s, %(lookup_hash)s, %(name)s, %(tenant_id)s, %(role)s, NOW())
    RETURNING id, name, tenant_id, role, created_at
"""

# lookup_hash is sha256(plaintext_key) — deterministic, O(1) lookup.
# key_hash is bcrypt(plaintext_key) — stored for compliance/migration compat.
GET_API_KEY_BY_LOOKUP_HASH = """
    SELECT id, key_hash, lookup_hash, name, tenant_id, role, created_at, last_used_at, revoked_at
    FROM api_keys
    WHERE lookup_hash = %(lookup_hash)s AND revoked_at IS NULL
"""

# Written at most once a minute per key, so reads do not become a write per request.
UPDATE_API_KEY_LAST_USED = """
    UPDATE api_keys SET last_used_at = NOW()
    WHERE id = %(id)s
      AND (last_used_at IS NULL OR last_used_at < NOW() - INTERVAL '1 minute')
"""

# tenant_id NULL means "any tenant" and is reserved for operators.
REVOKE_API_KEY = """
    UPDATE api_keys SET revoked_at = NOW()
    WHERE id = %(id)s
      AND revoked_at IS NULL
      AND (%(tenant_id)s::text IS NULL OR tenant_id = %(tenant_id)s)
    RETURNING id
"""

LIST_API_KEYS = """
    SELECT id, name, tenant_id, role, created_at, last_used_at, revoked_at
    FROM api_keys
    WHERE tenant_id = %(tenant_id)s
    ORDER BY created_at DESC
"""

# ─── Sessions ─────────────────────────────────────────────────────────────────

# Creates the session on its first turn. Also locks the row until commit, so two concurrent
# turns in one session cannot interleave their messages.
RECORD_SESSION_TURN = """
    INSERT INTO agent_sessions (
        id, session_id, tenant_id, created_at, last_active_at, message_count
    )
    VALUES (%(id)s, %(session_id)s, %(tenant_id)s, NOW(), NOW(), %(new_messages)s)
    ON CONFLICT (session_id, tenant_id) DO UPDATE
    SET last_active_at = NOW(),
        message_count = agent_sessions.message_count + EXCLUDED.message_count
"""

GET_SESSION = """
    SELECT message_count, created_at, last_active_at
    FROM agent_sessions
    WHERE session_id = %(session_id)s AND tenant_id = %(tenant_id)s
"""

# ─── Messages ─────────────────────────────────────────────────────────────────
# session_id is chosen by the client, so it is only unique within a tenant.
# Every query on this table must filter by tenant_id as well.

INSERT_MESSAGE = """
    INSERT INTO agent_messages (id, session_id, tenant_id, role, content, metadata, created_at)
    VALUES (
        %(id)s, %(session_id)s, %(tenant_id)s, %(role)s, %(content)s, %(metadata)s,
        clock_timestamp()
    )
"""

# Both queries return the newest messages first, so LIMIT keeps the end of the conversation.
# The caller reverses them.

# before is the seq of the oldest message on the previous page, or NULL for the first page.
GET_SESSION_MESSAGES = """
    SELECT seq, role, content, created_at
    FROM agent_messages
    WHERE session_id = %(session_id)s AND tenant_id = %(tenant_id)s
      AND (%(before)s::bigint IS NULL OR seq < %(before)s)
    ORDER BY seq DESC
    LIMIT %(limit)s
"""

GET_RECENT_SESSION_MESSAGES = """
    SELECT role, content
    FROM agent_messages
    WHERE session_id = %(session_id)s AND tenant_id = %(tenant_id)s
    ORDER BY seq DESC
    LIMIT %(limit)s
"""

# ─── Documents ────────────────────────────────────────────────────────────────
# Every query filters by embedding_model where vectors are used: vectors from different
# models cannot be compared.

TENANT_HAS_DOCUMENTS = """
    SELECT EXISTS (
        SELECT 1 FROM documents
        WHERE tenant_id = %(tenant_id)s AND embedding_model = %(embedding_model)s
    )
"""

# Ranks chunks by meaning and by keywords, then adds up 1 / (60 + rank) from both lists
# (reciprocal rank fusion, with its usual constant). Embeddings find other wordings, keywords
# find names and exact terms that embeddings blur. Any word of the question may match, because
# requiring all of them would rarely find anything.
SEARCH_DOCUMENTS = """
    WITH question AS (
        SELECT replace(plainto_tsquery('english', %(query)s)::text, '&', '|')::tsquery AS words
    ),
    ranked AS (
        SELECT content, source,
            rank() OVER (ORDER BY embedding <=> %(embedding)s::vector) AS meaning_rank,
            keywords @@ words AS has_keyword,
            rank() OVER (ORDER BY ts_rank_cd(keywords, words, 1) DESC) AS keyword_rank
        FROM documents, question
        WHERE tenant_id = %(tenant_id)s AND embedding_model = %(embedding_model)s
    )
    SELECT content, source
    FROM ranked
    ORDER BY
        1.0 / (60 + meaning_rank)
            + CASE WHEN has_keyword THEN 1.0 / (60 + keyword_rank) ELSE 0 END DESC,
        meaning_rank
    LIMIT %(top_k)s
"""

GET_DOCUMENT_CHUNKS = """
    SELECT content
    FROM documents
    WHERE tenant_id = %(tenant_id)s
      AND source = %(source)s
      AND embedding_model = %(embedding_model)s
    ORDER BY chunk_index
"""

INSERT_DOCUMENT_CHUNK = """
    INSERT INTO documents (
        id, tenant_id, source, chunk_index, content, embedding_model, embedding
    )
    VALUES (
        %(id)s, %(tenant_id)s, %(source)s, %(chunk_index)s, %(content)s, %(embedding_model)s,
        %(embedding)s::vector
    )
"""

DELETE_DOCUMENT = """
    DELETE FROM documents WHERE tenant_id = %(tenant_id)s AND source = %(source)s
"""

DELETE_MISSING_DOCUMENTS = """
    DELETE FROM documents
    WHERE tenant_id = %(tenant_id)s
      AND starts_with(source, %(prefix)s)
      AND source <> ALL(%(keep)s::text[])
    RETURNING source
"""
