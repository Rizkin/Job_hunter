-- 001: core schema (M0)
CREATE TABLE jobs (
    id INTEGER PRIMARY KEY,
    canonical_url TEXT UNIQUE,
    dedupe_key TEXT NOT NULL,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT,
    remote INTEGER NOT NULL DEFAULT 0,
    description TEXT,
    source TEXT NOT NULL,            -- greenhouse | lever | ashby | email:<portal> | manual
    portal TEXT,                     -- linkedin | naukri | ... (portal jobs are assist-only)
    ats TEXT,                        -- greenhouse | lever | ashby | null
    ats_board TEXT,
    external_id TEXT,
    apply_url TEXT,
    posted_at TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    needs_jd INTEGER NOT NULL DEFAULT 0,
    cluster TEXT,
    gaps_json TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX jobs_dedupe_key ON jobs(dedupe_key);
CREATE INDEX jobs_status ON jobs(status);

CREATE TABLE job_sources (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    source TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    seen_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (job_id, source, source_ref)
);

CREATE TABLE fit_scores (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    stage TEXT NOT NULL,             -- prefilter | rubric
    passed INTEGER NOT NULL,
    score REAL,
    reasons_json TEXT,
    matched_json TEXT,
    missing_json TEXT,
    nice_json TEXT,
    model TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE resume_versions (
    id INTEGER PRIMARY KEY,
    job_id INTEGER REFERENCES jobs(id),
    cluster TEXT,
    path TEXT,                       -- DOCX
    pdf_path TEXT,
    sha256 TEXT,                     -- of the DOCX
    pdf_sha256 TEXT,
    content_json TEXT,               -- structured tailor output (ids into the master profile)
    verified INTEGER NOT NULL DEFAULT 0,
    review_status TEXT NOT NULL DEFAULT 'pending',  -- pending | approved | rejected
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE applications (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    portal TEXT,
    ats TEXT,
    mode TEXT NOT NULL,              -- dry_run | supervised | auto | assist
    status TEXT NOT NULL,            -- filled | submitted | applied | skipped | failed | human
    submitted_at TEXT,
    screenshot TEXT,
    resume_version_id INTEGER REFERENCES resume_versions(id),
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE llm_calls (
    id INTEGER PRIMARY KEY,
    call_id TEXT NOT NULL,
    run_id TEXT,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    task TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    latency_ms INTEGER,
    outcome TEXT NOT NULL,           -- ok | error | budget_stop | fake
    fake INTEGER NOT NULL DEFAULT 0,
    job_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX llm_calls_provider ON llm_calls(provider);

CREATE TABLE events (
    id INTEGER PRIMARY KEY,
    run_id TEXT,
    ts TEXT NOT NULL DEFAULT (datetime('now')),
    stage TEXT,
    job_id INTEGER,
    kind TEXT NOT NULL,
    outcome TEXT,
    detail_json TEXT
);
CREATE INDEX events_job ON events(job_id);

CREATE TABLE human_queue (
    id INTEGER PRIMARY KEY,
    job_id INTEGER REFERENCES jobs(id),
    reason TEXT NOT NULL,            -- needs_jd | captcha | login | low_confidence | ...
    detail TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    resolved_at TEXT
);
CREATE INDEX human_queue_status ON human_queue(status);
