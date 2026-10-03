# Discovery v2 plan

Status: **approved; the user gave the go on 3 Oct 2026. Built: R1, A1-A4, A8, B1-B5, C1-C4, D1
(tested with fixtures only). Next: the user runs a real week and `jh discover report`; then A5-A7
and L only if the numbers are short.** Scope chosen by the user: A (more company job systems) + B (the watchlist builds
itself) + a list of free / free-tier job APIs + use of the user's LinkedIn Premium. Option D
(bookmarklet) is out of scope for now. Scraping and login are allowed for discovery under the
guardrails in `rig/CULTURE.md` ("Job portals").

## 1. Why

Discovery today has three channels:
- **company boards on Greenhouse, Lever and Ashby** (full job text, but only for listed companies);
- **portal alert emails** (title + company + link, no job text, so every job needs a pasted JD);
- **manual paste**.

For Bangalore that misses most employers (Workday, SuccessFactors, Darwinbox, own sites) and all of
LinkedIn and Naukri except as email notifications.

## 2. Sign-off targets (the user fills these in; discovery is "done" when they are met)

| Measure | Target |
|---|---|
| New relevant jobs per week (pass the rule prefilter: location, years, salary...) | **N = 100** (approved) |
| Share of new jobs that arrive with a full job description (no pasting) | **≥ 80%** (approved) |
| Share of LinkedIn / Naukri jobs among them | ___ % (or "any") |
| Duplicates across channels shown once | yes |
| Spend on discovery APIs | $0 (free tiers) unless the user OKs a paid plan |

Measured by `jh discover report` (task R1) over one real week.

## 3. Channels after this plan

| # | Channel | Job text | Account risk | Cost |
|---|---|---|---|---|
| 1 | Company boards: Greenhouse, Lever, Ashby (today) | full | none | free |
| 2 | **A:** more company job systems (Workday, SmartRecruiters, ...) | full | none | free |
| 3 | **B:** watchlist that grows from every other channel | (feeds 1-2) | none | free |
| 4 | Job-search APIs (Adzuna, JSearch, SerpApi Google Jobs) | full or partial | none | free tier |
| 5 | Apify actors for LinkedIn / Naukri (no login) | full | none for your account | $5/month free credit |
| 6 | LinkedIn with your Premium login (opt-in) | full | **yes** (your account) | free |
| 7 | Naukri with your login (opt-in, later) | full | **yes** (your account) | free |
| 8 | Alert emails and manual paste (today) | partial | none | free |

Recommended order: 2 → 3 → 4 → 5, measure, and only then 6 and 7 if the numbers are short. The
reason is that 5 reads the same public LinkedIn / Naukri listings without touching your account.

## 4. Free and free-tier job APIs (checked 3 Oct 2026; terms change, re-check before use)

| API | Free tier | India | What you get | Fit for us |
|---|---|---|---|---|
| **Adzuna** | 250 calls/day, 2,500/month; instant key, no card | yes | title, company, location, salary, snippet + link (full text often on the target page) | **Good.** Personal use is allowed; commercial use needs a licence after 14 days. |
| **JSearch** (OpenWebNinja / RapidAPI) | 200 requests/month, no card | yes | Google for Jobs data: LinkedIn, Indeed, Glassdoor and others, usually with the description and apply links | **Good** for LinkedIn-sourced listings; 200/month means about 6 searches a day. Paid plan $25/month for 10k. |
| **SerpApi, Google Jobs engine** | 250 searches/month | yes | Google Jobs panel: full description, apply links across indexed boards | **Good**, overlaps JSearch; pick one first. |
| **Apify**: LinkedIn Jobs Scraper, Naukri Jobs Scraper actors | $5 credit/month (about 3,300 LinkedIn jobs at the listed rate) | yes | full job pages from LinkedIn / Naukri public listings, no login | **Good**; the only free route to Naukri job text without your login. Third-party scrapers: check each actor's reviews. |
| **Jooble** | free key after a form and review; limits not published | yes | aggregated listings + links | Maybe; slow to get a key. |
| **Careerjet** | free publisher key | yes | aggregated listings | **Poor fit**: terms require the end user's IP and a publisher website per call. Skip. |
| Remotive, RemoteOK, Arbeitnow, The Muse | free | weak for Bangalore | remote / US / EU jobs | Skip unless you want remote-only roles. |

Not available: LinkedIn and Naukri have no public job-search API for job seekers (their APIs are for
recruiters and partners).

**What LinkedIn Premium adds:** Premium gives applicant insights, "top applicant" jobs, InMail
credits and salary insights. It does not add an API or more listings than free LinkedIn shows. So
for *finding* jobs, channel 5 (no login) covers most of it. Channel 6 is for what only a logged-in
view shows: your saved searches, "Top applicant" and "Recommended for you" lists, and job pages
behind the login wall.

## 5. Tasks

Each task: tests first, no network in tests (fixtures), `uv run pytest -q; uv run ruff check .`
green, one commit. Rules touched: none for all tasks (CLAUDE.md rules 1-3 unchanged).

### Measurement first
- **R1 `jh discover report [--days 7]`**: per channel: new jobs, share with full JD, share passing
  the prefilter, duplicates merged, errors. Also stores `source` per job (already there).

### A: more company job systems (public career endpoints, no login)
Each adapter: detect from a careers URL, list postings, fetch the full description, map to
`JobPosting`; fixture tests; polite rate limit.
- **A1 SmartRecruiters** (public Posting API, `api.smartrecruiters.com/v1/companies/<id>/postings`). Well documented.
- **A2 Workable** (public widget/account endpoint used by `apply.workable.com/<company>`).
- **A3 Recruitee** (`<company>.recruitee.com/api/offers`).
- **A4 Workday** (the JSON endpoint that `*.myworkdayjobs.com` career sites call:
  `/wday/cxs/<tenant>/<site>/jobs` + job detail). Undocumented but public; many large Indian
  employers use it. Biggest single gain.
- **A5 Oracle Recruiting Cloud** (the public REST endpoint behind `*.oraclecloud.com` career sites).
- **A6 SAP SuccessFactors** (career-site job feeds / sitemaps; endpoint varies by company, to verify).
- **A7 India-common systems: Darwinbox, Keka, Zoho Recruit, Freshteam**: verify which expose a
  public job list; build only those that do.
- **A8 Generic fallback**: a careers page that publishes `schema.org/JobPosting` JSON-LD (many
  custom sites do) is read from that structured data.

### B: the watchlist builds itself
- **B1 Detect the job system from any URL** (extend `jh companies add`): careers page, apply link
  or job link → system + board id, for all A adapters.
- **B2 Harvest companies from discovered jobs**: every job from channels 4-8 has a company name
  and often an apply link to the company's own system. Detect it (B1) and put the company in a
  **suggestions list**.
- **B3 `jh companies suggest` / `approve` / `reject`** (and a page in `jh ui`): you approve
  suggestions; approved ones join `config/companies.yaml`. Optional auto-approve rule in settings
  (for example "auto-add if the company had ≥ 2 relevant jobs").
- **B4 Seed import**: `jh companies import <file.csv>` (name + careers URL, or just names to
  look up), so you can paste a list of target companies once.
- **B5 Health check**: flag boards that return 404 or have had zero jobs for 60 days (like today's
  `Example Co`).

### C: free job APIs
- **C1 Adzuna adapter** (search by your target titles + Bangalore/remote; key in `.env`).
- **C2 SerpApi Google Jobs adapter** (user's pick, decision 4; 250 searches/month).
- **C3 Apify adapter**: runs the chosen LinkedIn / Naukri actors through Apify's API with your
  saved searches; key in `.env`; respects the monthly credit.
- **C4 Daily budget per API** in settings (calls per day) so free tiers are never exceeded; the
  scout seat runs these through `jh discover <source>`.

### L: LinkedIn with your login (only if R1 shows a gap after A-C; opt-in)
- **L1** settings `discover.portals.linkedin.enabled: false` (default), daily cap (suggest ≤ 60 job
  pages/day), fixed delay between pages.
- **L2** `jh discover linkedin --login`: opens a visible browser with a separate profile
  (`data/browser-profile-linkedin/`); **you** log in once; no password is stored by the app.
- **L3** `jh discover linkedin`: reads your saved searches and "recommended" / "top applicant"
  lists, opens each job page for its text, read-only; stops at any checkpoint or captcha and puts
  an item in the human queue.
- **L4** guard test change (needs your OK): allow portal code in a new folder
  `jobhunter/discover/portals/`; all other guard tests stay as they are; add a guard test that portal
  code never clicks apply, connect, message or follow controls.

### N: Naukri with your login (later, same pattern as L, only if C3 is not enough)

### Docs
- **D1** README, STATUS, HOW-IT-WORKS, ARCHITECTURE, OPENRIG-RUNTIME, scout `role.md`: new discover commands;
  the scout runs every enabled source within its daily caps.

## 6. Decisions (user, 3 Oct 2026)

1. Sign-off targets: approved (≥ 80% with a full JD). N = 100 relevant jobs per week.
2. Order R1 → A1-A4, A8 → B1-B5 → C1-C3 → measure → L: **approved**.
3. Seed list (B4): **Bangalore fintech and SaaS analytics teams**.
4. C2: **SerpApi Google Jobs** first (JSearch not used for now).
5. Free keys (Adzuna, SerpApi, Apify): the user creates them when the tasks get there; `.env` only.
6. L4 guard-test change (portal code in `jobhunter/discover/portals/`): **approved**.
7. `CLAUDE.md` "Read first" line reworded to "portal reading only under the CULTURE.md guardrails and
   never applying on portals": **approved and done**.

## 7. Risks

- **Account restriction** (channels 6-7): LinkedIn and Naukri detect automation and can restrict
  the account you job hunt with. Mitigations: opt-in, low caps, read-only, stop at the first
  checkpoint, and channels 4-5 first so 6-7 may not be needed.
- **Undocumented endpoints** (Workday, Oracle, SuccessFactors) can change without notice; each
  adapter fails loudly per company and the health check (B5) flags it.
- **Third-party scrapers** (Apify actors) can break or change price; budget caps (C4) stop spend.
- **Free tiers are small** (JSearch 200/month): searches must be few and well chosen (your target
  titles x Bangalore/remote), with results de-duplicated across sources.
