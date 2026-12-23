CREATE TABLE IF NOT EXISTS analytics_jobs (
    job_id TEXT PRIMARY KEY,
    team VARCHAR(100) NOT NULL,
    season VARCHAR(20) NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'done', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
    result JSONB,
    error TEXT,
    lease_until TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS analytics_outbox (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id TEXT REFERENCES analytics_jobs(job_id),
    destination TEXT NOT NULL CHECK (destination IN ('analytics_jobs', 'analytics_jobs_dlq')),
    payload JSONB NOT NULL,
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ,
    publish_attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);

CREATE INDEX IF NOT EXISTS idx_analytics_outbox_pending
    ON analytics_outbox(available_at, id) WHERE published_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_analytics_jobs_unfinished
    ON analytics_jobs(updated_at) WHERE status IN ('queued', 'running');
