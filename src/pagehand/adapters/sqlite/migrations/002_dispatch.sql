-- Durable dispatch claims: values are never stored, only key/digest/status.
CREATE TABLE IF NOT EXISTS dispatch_log (
    dispatch_id TEXT PRIMARY KEY,
    key TEXT NOT NULL,
    digest TEXT NOT NULL,
    session_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('claimed', 'committed', 'released')),
    outcome TEXT,
    dispatched INTEGER NOT NULL CHECK (dispatched IN (0, 1)),
    revision_before TEXT,
    revision_after TEXT,
    diff_json TEXT NOT NULL,
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL
);

-- A released tombstone frees the key for a fresh claim while staying queryable
-- by dispatch_id (ADR 0041 / 0050).
CREATE UNIQUE INDEX IF NOT EXISTS idx_dispatch_active_key
    ON dispatch_log(key) WHERE state != 'released';
CREATE INDEX IF NOT EXISTS idx_dispatch_state ON dispatch_log(state);
