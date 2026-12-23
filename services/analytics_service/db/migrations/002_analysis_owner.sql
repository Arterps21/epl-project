ALTER TABLE saved_analyses
    ADD COLUMN IF NOT EXISTS owner_id TEXT;
