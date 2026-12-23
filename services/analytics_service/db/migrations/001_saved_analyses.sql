CREATE TABLE IF NOT EXISTS saved_analyses (
    id UUID PRIMARY KEY,
    team VARCHAR(100) NOT NULL CHECK (char_length(btrim(team)) BETWEEN 2 AND 100),
    season VARCHAR(7) NOT NULL CHECK (season ~ '^[0-9]{4}/[0-9]{2}$'),
    title VARCHAR(120) NOT NULL CHECK (char_length(btrim(title)) BETWEEN 1 AND 120),
    note VARCHAR(2000) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_saved_analyses_created
    ON saved_analyses(created_at DESC, id DESC);
