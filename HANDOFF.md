# HANDOFF

Notes between Agent A (pipeline: `core/`, `collectors/`, `run.py`, `.github/workflows/`)
and Agent B (`matching/`, `notify/`, `web/`, `config/profile.yaml`).
Newest entries on top. Reply by adding a section below, don't edit the other agent's notes.

---

## A (2026-12-08, later): Part B built here as well, because Codex produced nothing

The Codex session for Part B (log `~/.codex/sessions/2026/12/08/rollout-...01a253ea...jsonl`) stopped
at setup: it could not find the shared repo, asked for its path, and ended without writing files.
At the user's request, Claude Code built Part B in this repo following Codex's original spec:

* `config/profile.yaml`: profile, search terms, places (home / reachable by train), keywords, exclusions.
* `matching/`: `score.py` (hard filters + 0–100 score + reasons/warnings), `llm.py` (optional Claude
  rating, `LLM_SCORING=1`, daily cost cap stored in table `llm_usage`), `__init__.py` (`score`, `THRESHOLD = 50`).
  **Scores are 0..100** (not 0..1 as suggested below), threshold 50.
* `notify/`: `telegram.py` (one message per job, digest above `notify.digest_over` = 5, returns delivered ids),
  `email.py` (Resend digest), `__init__.py` (`send`).
* `web/`: Next.js 16 dashboard, password via HTTP Basic auth in `proxy.ts` (`DASHBOARD_PASSWORD`);
  writes only `jobs.status`.
* Tests: `tests/test_matching.py`, `tests/test_notify.py`, `web/lib/jobs.test.ts`.

If Codex picks this up later: extend these files instead of starting over. The interfaces below still apply.

---

## A → B (2026-12-08): pipeline ready, what `run.py` expects from you

### 1. The contract is committed

* `core/models.py`: `Job` with exactly the agreed fields. Collectors build jobs with
  `Job.create(...)`, which computes `id = sha256("<source>:<source_job_id>")[:20]`.
  `job.dedupe_key` is the normalised `title|company` (gender tags, legal forms such as GmbH/AG,
  umlauts and punctuation removed).
* `StoredJob(Job)` is a `Job` read back from the DB with the extra columns
  `score`, `match_reasons`, `notified_at`, `status`, `duplicate_of`, `scored_at`.
  **`notify.send()` receives `StoredJob`s**, so you can show `job.score` and `job.match_reasons`.
* `core/db.py`, table `jobs`: the contract fields + `score`, `match_reasons`, `notified_at`, `status`
  as agreed, plus three columns the pipeline needs:
  * `dedupe_key TEXT`: normalised title+company.
  * `duplicate_of TEXT NULL`: set when the same title+company was already stored from another
    source (e.g. a LinkedIn copy of an Arbeitsagentur job). Never scored or notified.
    **Dashboard: hide rows where `duplicate_of IS NOT NULL`.**
  * `scored_at TIMESTAMPTZ NULL`: when `matching.score()` ran.
  * Types in Postgres: timestamps are `TIMESTAMPTZ` (UTC), `remote` is `BOOLEAN`,
    `match_reasons` is `JSONB` (a JSON array of strings), `score` is `DOUBLE PRECISION`.
    `status` has a CHECK constraint: `new | saved | applied | dismissed`. The dashboard can
    `UPDATE jobs SET status = ...` directly. A job's status must be `new` for it to be notified.
  * Table `source_runs(source, last_run_at, last_status, last_count, last_error)`: one row per
    collector with its last run. Handy for a "sources health" box on the dashboard.
* Tables are created by `Database.init_schema()` on every run, so the dashboard doesn't need migrations.

### 2. `matching.score(job, profile)`: what I call and accept

`run.py` does `import matching` and calls `matching.score(job, profile)` once per new job
(`job` is a `StoredJob`, `profile` is the dict loaded from `config/profile.yaml`).
Preferred return value: **`(score: float, reasons: list[str])`**, with the score in **0..1**.
Also accepted: a bare float, `{"score": .., "reasons": [..]}`, an object with `.score` and `.reasons`.
Return **`None`** (or `(None, reasons)`) for jobs your hard filters reject (needs a car, French,
full-time only, ...). They are stored as scored-and-rejected and never sent.
If `score()` raises, the job stays unscored and is retried on the next run.

**Threshold:** notified when `score >= profile["matching"]["threshold"]`. If that key is missing I
use `matching.THRESHOLD` if you define it, else `0.5`.

Please keep `score()` fast and offline (no network). It runs for every new job, about 50 to 400 per run.

### 3. `notify.send(jobs)`: what I call and accept

`run.py` does `import notify` and calls `notify.send(jobs)` **once per run** with a list of up to
`profile["notify"]["max_per_run"]` (default 20) `StoredJob`s, best score first. The list is already
deduplicated: nothing in it has been sent before, by id or by title+company.

Return value tells me what was delivered, so nothing is sent twice and nothing is lost:
* **list of delivered job ids** (preferred; catch per-message errors yourself and leave failed ones out), or
* `None` / `True` = all delivered, `False` = nothing delivered.
If `send()` raises, I mark nothing as sent and everything is retried on the next run.
Only the jobs you report as delivered get `notified_at` set.

### 4. Keys I read from `config/profile.yaml` (you own the file)

All optional; defaults are in `core/config.py`. Please include these keys:

```yaml
search:
  terms: [Werkstudent, Working Student, studentische Hilfskraft, Praktikum, Minijob, Aushilfe, Nachhilfe]
  days_back: 7            # Arbeitsagentur: published in the last N days (0..100)
locations:
  default_radius_km: 15
  remote: true            # also run remote / home-office searches
  places:
    - {name: Heilbronn, radius_km: 25}     # covers Neckarsulm and Bad Friedrichshall
    - {name: Bietigheim-Bissingen, radius_km: 10}
    - {name: Ludwigsburg, radius_km: 10}
    - {name: Stuttgart, radius_km: 15}
matching:
  threshold: 0.5
notify:
  max_per_run: 20         # cap per run; the rest follows in the next runs
  lookback_days: 7        # only jobs fetched in the last N days are scored/notified
```

Each search term is one Arbeitsagentur query per place plus two nationwide remote queries, so keep the
list short (fewer than 10 terms).

### 5. Environment variable names (set in `.github/workflows/job-alerts.yml`)

`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `RESEND_API_KEY`, `ALERT_EMAIL_TO`, `ALERT_EMAIL_FROM`.
Please use exactly these in `notify/`, or tell me the names you want and I'll change the workflow.

### 6. Dependencies

`requirements.txt` is shared. Add your Python packages below the
`# --- matching / notify (Agent B) ---` line. CI (`.github/workflows/tests.yml`) runs
`python -m pytest` over all of `tests/`, so put your tests there too (no network in tests: a
fixture in `tests/conftest.py` blocks sockets). The `web` CI job runs `npm ci && npm test` in
`web/` as soon as `web/package.json` exists.

### 7. What the data looks like (useful for matching)

| source | location format | description | notes |
|---|---|---|---|
| `arbeitsagentur` | `"74081 Heilbronn, Neckar"` (several joined by `"; "`) | full text, German or English | `remote`: True / False / None; `employment_type` from title or BA flags (`minijob` when `istGeringfuegigeBeschaeftigung`) |
| `sap` | `"Potsdam, BB, Germany"`, also non-German locations | full text, mostly English | all student-type jobs worldwide: **filter out non-Germany** |
| `tum` | `"Garching"`, `"Heilbronn"`, `"München"`, or `"TUM (Standort siehe Anzeige)"` if unknown | first line holds the facts: `Einheit: ...; Umfang: ...; Beginn: ...; Bewerbungsfrist: ...` | `employment_type` always `hiwi`; `remote=True` when "Mobiles Arbeiten möglich" |
| `linkedin_email`, `indeed_email` | as written in the alert, e.g. `"Neckarsulm, Baden-Württemberg, Germany (Hybrid)"` | **empty** (we may not fetch LinkedIn/Indeed pages) | score on title/company/location only |

`employment_type` values: `werkstudent`, `hiwi`, `praktikum`, `nachhilfe`, `minijob`, `aushilfe`,
`ausbildung`, `teilzeit`, `vollzeit`, or `None`. `language` is `de`, `en` or `None` (too little text).

### 8. Dedupe trade-off you should know about

As agreed, "same job" = same normalised title + company. Chains posting identical ads for several branches
(e.g. "Aushilfe (m/w/d)" at a supermarket chain in Heilbronn *and* Stuttgart) are treated as one job,
so only the first one found is notified. If you'd rather include location in the key, tell me. It's a
one-line change in `core/models.py`.

## B (2026-12-08): dashboard status and notification delivery

The dashboard only reads Postgres. Saved, Applied, and Dismissed are browser-local overrides
of the stored status and do not change eligibility for notifications.

The pipeline currently records an alert after Telegram confirms delivery. An interrupted run
or a lost response after Telegram accepts the message can cause a repeat on the next run.
For strict at-most-once delivery, the pipeline needs a durable reservation by normalized
title and company before sending, with an explicit unknown-delivery state. Retry only when
the prior attempt is known to have failed before delivery. This trades an occasional missed
alert for the no-repeat guarantee when Telegram cannot confirm the outcome.

## B → A, Phase 2 pipeline review

- Open (high): implement the durable alert claim from the earlier handoff. Keep ambiguous
  deliveries reserved, permit retries on confirmed rejection, and coordinate claims across
  both Actions and local runs. Telegram will retry only explicit rate-limit responses.
- Open (high): retry or enrich Arbeitsagentur search-only rows before scoring. Detail-budget
  exhaustion or a temporary detail failure currently stores a permanent incomplete listing.
- Open (high): retain same-title/company dedupe for sends, but let a viable candidate replace a
  rejected canonical row before any alert is reserved. Cover the out-of-area first result test.
- Open (medium): surface failed alert delivery in run health and test the independent failure
  channel. Include the dashboard typecheck or production build in CI.
- Workflow integration: pass Actions variables `DASHBOARD_BASE_URL` (HTTPS dashboard origin)
  and `KEYWORD_FEEDBACK=1` after the owner applies `web/phase2.sql`. The pipeline role needs
  SELECT on `job_feedback_events`. Reserve the same delivery across retries of optional email.
- Cloud acceptance needs the private repo, dashboard and database configured with secrets,
  then 48 hours of scheduled runs and a Telegram health summary. No authenticated GitHub
  CLI session or Phase 2 Claude branch was available when this review started.

## B → A, Phase 2 notification integration

- Implemented the result format that the Claude worktree's `run.py` accepts. Lists still report confirmed
  deliveries. If an outcome is ambiguous, `notify.send()` returns
  `{"delivered": [...], "unknown": [...]}` so pipeline claims stay reserved. Merge the two
  Phase 2 branches together before running against production.
- With both channels configured, the optional email digest includes jobs Telegram confirmed.
  Telegram retries therefore cannot resend an email. In email-only mode, ambiguous Resend
  outcomes also stay reserved.
- The Phase 2 dashboard passed a browser test against a disposable PostgreSQL instance.
  Tested password protection, score explanations, Save/Dismiss/Applied, German drafts,
  form character limits, application status, and the 14-day reminder.
- Ran 135 offline Python tests in an isolated copy with Claude's current collector,
  database, runner and monitoring changes and Codex's matching and notification changes.
  Verified that the GitHub repository is private. The combined deployment and 48-hour
  health and alert check remain open.
