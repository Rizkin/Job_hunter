-- 003: apply trust ladder and pacing (M5)
CREATE TABLE adapter_trust (
    adapter TEXT PRIMARY KEY,         -- greenhouse | lever | ashby
    mode TEXT NOT NULL,               -- dry_run | supervised | auto
    clean_streak INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE domain_pacing (
    domain TEXT PRIMARY KEY,
    last_submitted_at REAL NOT NULL
);
ALTER TABLE applications ADD COLUMN artifacts_dir TEXT;
ALTER TABLE applications ADD COLUMN fields_json TEXT;
