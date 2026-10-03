-- 005: Discovery v2 - the company watchlist builds itself (DISCOVERY-PLAN.md, B2-B5)
CREATE TABLE company_suggestions (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    ats TEXT,                         -- null when only the name is known (status needs_url)
    board TEXT,
    careers_url TEXT,
    source TEXT NOT NULL,             -- harvest | import
    jobs_seen INTEGER NOT NULL DEFAULT 0,
    example_job_id INTEGER,
    status TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected | needs_url
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX company_suggestions_board ON company_suggestions(ats, board)
    WHERE ats IS NOT NULL;
CREATE TABLE board_health (
    ats TEXT NOT NULL,
    board TEXT NOT NULL,
    company TEXT NOT NULL,
    last_run TEXT NOT NULL DEFAULT (datetime('now')),
    last_count INTEGER,
    last_error TEXT,
    zero_since TEXT,                  -- first run in the current streak of zero postings
    PRIMARY KEY (ats, board)
);
