CREATE TABLE IF NOT EXISTS fn_session (
    id TEXT PRIMARY KEY,
    owner_hash TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    touched_at REAL NOT NULL,
    session_version INTEGER NOT NULL CHECK(session_version >= 0),
    body TEXT NOT NULL
);
PRAGMA user_version = 1;
