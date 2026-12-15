CREATE TABLE IF NOT EXISTS fn_recovery_claim (
    token_hash TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    claimed_at REAL
);
CREATE INDEX IF NOT EXISTS fn_recovery_claim_expiry ON fn_recovery_claim(expires_at);
PRAGMA user_version = 3;
