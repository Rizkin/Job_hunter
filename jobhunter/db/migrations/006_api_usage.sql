-- 006: Discovery v2 - calls per job-search API per day, so free tiers are never exceeded (C4)
CREATE TABLE api_usage (
    api TEXT NOT NULL,
    day TEXT NOT NULL,                -- UTC date, YYYY-MM-DD
    calls INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (api, day)
);
