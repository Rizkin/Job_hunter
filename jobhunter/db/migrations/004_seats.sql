-- 004: OpenRig runtime seats (answers drafted by a seat, form questions from dry runs)
CREATE TABLE drafted_answers (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    key TEXT NOT NULL,                -- "q:<normalized label>" or "std:<standard answer key>"
    label TEXT NOT NULL,
    answer TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 0,
    fact_ids_json TEXT,
    seat TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (job_id, key)
);
ALTER TABLE applications ADD COLUMN unknown_fields_json TEXT;
