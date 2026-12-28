PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    clear_phase INTEGER NOT NULL DEFAULT 0 CHECK (clear_phase BETWEEN 0 AND 3),
    created_at TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT 'default',
    updated_at TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    deleted INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1)),
    pending_delete INTEGER NOT NULL DEFAULT 0 CHECK (pending_delete IN (0, 1))
);

CREATE TABLE IF NOT EXISTS operations (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    kind TEXT NOT NULL CHECK (
        kind IN (
            'message.send',
            'history.clear',
            'reply.stop',
            'approval.continuation',
            'session.create',
            'session.rename',
            'session.delete',
            'queue.edit',
            'queue.cancel'
        )
    ),
    payload_text TEXT,
    status TEXT NOT NULL CHECK (
        status IN ('accepted', 'running', 'completed', 'cancelled', 'failed', 'unknown')
    ),
    run_id TEXT,
    user_message_id TEXT,
    assistant_message_id TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    mode TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    run_id TEXT,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    status TEXT NOT NULL,
    text TEXT,
    error_code TEXT,
    error_message TEXT,
    unstarted INTEGER NOT NULL DEFAULT 0 CHECK (unstarted IN (0, 1)),
    visible INTEGER NOT NULL DEFAULT 1 CHECK (visible IN (0, 1)),
    created_at TEXT NOT NULL,
    CHECK (
        (role = 'user' AND status = 'delivered' AND text IS NOT NULL)
        OR (role = 'assistant' AND status = 'completed' AND text IS NOT NULL)
        OR (
            role = 'assistant'
            AND status IN ('cancelled', 'unknown')
            AND text IS NULL
        )
        OR (
            role = 'assistant'
            AND status = 'failed'
            AND text IS NULL
            AND error_code IS NOT NULL
            AND error_message IS NOT NULL
        )
    )
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    operation_id TEXT NOT NULL UNIQUE REFERENCES operations(id),
    status TEXT NOT NULL CHECK (
        status IN ('accepted', 'running', 'completed', 'cancelled', 'failed', 'unknown')
    ),
    stop_requested INTEGER NOT NULL DEFAULT 0 CHECK (stop_requested IN (0, 1)),
    created_at TEXT NOT NULL,
    terminal_at TEXT
);

CREATE TABLE IF NOT EXISTS run_drafts (
    run_id TEXT PRIMARY KEY REFERENCES runs(id),
    session_id TEXT NOT NULL REFERENCES sessions(id),
    draft_text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    run_id TEXT,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tombstones (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id),
    operation_id TEXT,
    phase INTEGER NOT NULL CHECK (phase BETWEEN 1 AND 3),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS harness_bindings (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id),
    binding_id TEXT,
    durable INTEGER NOT NULL DEFAULT 1 CHECK (durable IN (0, 1)),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approvals (
    invocation_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    tool TEXT NOT NULL,
    arguments TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN (
            'pending_approval',
            'approved',
            'denied',
            'cancelled',
            'timed_out',
            'unknown',
            'completed',
            'failed'
        )
    ),
    result_text TEXT,
    resolve_operation_id TEXT UNIQUE,
    resolve_payload TEXT,
    resolve_result TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS queue_items (
    queue_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    operation_id TEXT NOT NULL UNIQUE,
    text TEXT NOT NULL,
    accepted_position INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued', 'cancelled', 'started')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_runs_session_status ON runs(session_id, status);
CREATE INDEX IF NOT EXISTS idx_messages_session_visible ON messages(session_id, visible);
CREATE INDEX IF NOT EXISTS idx_approvals_session_status ON approvals(session_id, status);
CREATE INDEX IF NOT EXISTS idx_queue_session_status ON queue_items(session_id, status);
