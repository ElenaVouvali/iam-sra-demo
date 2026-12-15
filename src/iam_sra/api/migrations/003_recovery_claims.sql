CREATE TABLE IF NOT EXISTS fn_recovery_claim (
    token_hash TEXT PRIMARY KEY,
    source_key TEXT UNIQUE,
    payload TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    claimed_at REAL,
    claimed_session_id TEXT
);
CREATE INDEX IF NOT EXISTS fn_recovery_claim_expiry ON fn_recovery_claim(expires_at);
CREATE INDEX IF NOT EXISTS fn_recovery_claim_session ON fn_recovery_claim(claimed_session_id);
