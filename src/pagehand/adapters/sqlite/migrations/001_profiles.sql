CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_ms INTEGER NOT NULL,
    checksum TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS profiles (
    profile_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    lifecycle TEXT NOT NULL CHECK (lifecycle IN ('created', 'archived', 'deleted')),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    archived_ms INTEGER
);

CREATE TABLE IF NOT EXISTS profile_keys (
    profile_id TEXT PRIMARY KEY REFERENCES profiles(profile_id) ON DELETE CASCADE,
    key_id TEXT NOT NULL,
    wrapped_dek BLOB NOT NULL,
    alg TEXT NOT NULL,
    created_ms INTEGER NOT NULL,
    rotated_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS profile_state (
    profile_id TEXT PRIMARY KEY REFERENCES profiles(profile_id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    ciphertext BLOB NOT NULL,
    aad TEXT NOT NULL,
    updated_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS session_manifests (
    session_id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES profiles(profile_id) ON DELETE CASCADE,
    manifest BLOB NOT NULL,
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_profile_keys_profile ON profile_keys(profile_id);
CREATE INDEX IF NOT EXISTS idx_profile_state_profile ON profile_state(profile_id);
CREATE INDEX IF NOT EXISTS idx_session_manifests_profile ON session_manifests(profile_id);
