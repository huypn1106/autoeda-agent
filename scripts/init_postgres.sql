-- Profile store, session store, and StatsCenter context_sink stub.
CREATE TABLE IF NOT EXISTS profiles (
    profile_key TEXT PRIMARY KEY,
    dataset_ref JSONB NOT NULL,
    partitions_key TEXT NOT NULL,
    schema_version TEXT NOT NULL DEFAULT '1',
    profile_json JSONB NOT NULL,
    computed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS context_sink (
    id BIGSERIAL PRIMARY KEY,
    profile_key TEXT NOT NULL,
    dataset_kind TEXT NOT NULL,
    dataset_name TEXT NOT NULL,
    payload JSONB NOT NULL,
    synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_context_sink_dataset ON context_sink (dataset_name, synced_at DESC);

CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    dataset_ref JSONB NOT NULL,
    goal TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    closed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS findings (
    finding_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    parent_finding_id TEXT,
    analysis_type TEXT NOT NULL,
    signal_score DOUBLE PRECISION NOT NULL,
    narrative_status TEXT NOT NULL,
    finding_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_findings_session ON findings (session_id, signal_score DESC);

-- Separate DB for Langfuse when observability profile is enabled.
SELECT 'CREATE DATABASE langfuse'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'langfuse')\gexec

-- Report extension: immutable versioned reports and conversation turns.
CREATE TABLE IF NOT EXISTS reports (
    report_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    dataset_ref JSONB NOT NULL,
    latest_version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS report_versions (
    report_id TEXT NOT NULL REFERENCES reports(report_id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    parent_version INTEGER,
    change_kind TEXT NOT NULL DEFAULT 'initial',
    created_by_turn TEXT,
    version_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (report_id, version)
);

CREATE TABLE IF NOT EXISTS turns (
    turn_id TEXT PRIMARY KEY,
    report_id TEXT NOT NULL REFERENCES reports(report_id) ON DELETE CASCADE,
    base_version INTEGER NOT NULL,
    new_version INTEGER,
    status TEXT NOT NULL DEFAULT 'completed',
    turn_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_turns_report ON turns (report_id, created_at ASC);
