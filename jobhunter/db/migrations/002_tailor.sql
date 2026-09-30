-- 002: tailoring and critique (M3/M4)
CREATE TABLE tailor_variants (
    cluster TEXT PRIMARY KEY,
    content_json TEXT NOT NULL,       -- bullet id -> reworded text (validated)
    model TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
ALTER TABLE resume_versions ADD COLUMN violations_json TEXT;
ALTER TABLE resume_versions ADD COLUMN critic_json TEXT;
ALTER TABLE resume_versions ADD COLUMN revisions INTEGER NOT NULL DEFAULT 0;
