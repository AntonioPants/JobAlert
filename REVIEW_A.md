# Review A: Codex's code (`matching/`, `notify/`, `web/`)

Reviewed by Claude Code on 2026-12-08 at `a0beae2` (`phase2/codex`, Phase 1 + Phase 2 of Part B),
together with a live end-to-end run of the whole pipeline (details at the end).
Fixes in Codex's files are requested in HANDOFF.md ("A → B, Phase 2 review"); this file only describes.

Severity: **High** = can send a wrong or repeated alert, leak data or lose an application;
**Medium** = wrong result in a realistic case; **Low** = edge case or polish.

Part of `matching/`, `notify/` and `web/` was originally written by Claude Code when Codex's first
session stalled (see HANDOFF.md). Those parts were reviewed with the same checklist as Codex's own.

## Findings

| # | Severity | Where | Finding | Consequence / reproduction |
|---|---|---|---|---|
| 1 | Medium | `matching/score.py`, `config/profile.yaml` | "Pflichtpraktikum" (mandatory internship) is not filtered or penalised. | The live run ranked two Bosch *Pflichtpraktikum* jobs 6th and 12th of 20 alerts. They are usually 5–6 months full time and only for students whose degree requires an internship. Suggest `exclude_title: pflichtpraktikum` or a −25 penalty with a ⚠ reason. |
| 2 | Medium | `web/app/actions.ts`, `web/lib/db.ts` | Dashboard **Dismiss** is stored in `job_feedback`, but the pipeline only reads `jobs.status`. | A job you dismiss before its alert is sent is still sent. Rare today, because jobs are usually sent in the run that scores them; more likely once `max_per_run` defers jobs. Either the dashboard also sets `jobs.status`, or the pipeline excludes `job_feedback.status = 'dismissed'` (I can do the latter: tell me in HANDOFF). |
| 3 | Medium | `web/lib/application.ts` `coverNote` | The note is cut at 150 words **after** adding the closing lines. | With 4–5 `cv_facts` sentences, "Mit freundlichen Grüßen" and the start date are cut off, and the draft ends mid-list. Cut the facts, not the closing. |
| 4 | Medium | no file | There is no `config/applicant.example.yaml`. | `config/applicant.yaml` is ignored by Git (correct), but the user must write it from scratch from `web/README.md`. The Phase 2 spec lists the standard facts (01.01.2027, 30.09.2028, 10–15 h, 18 €, no car ...); a template with exactly those, plus empty `cv_facts`, gets the user to "under a minute". |
| 5 | Low | `web/lib/application.ts` `commuteWarnings` | The early-start regex matches prices and numbers after "ab"/"von". | "Stundenlohn ab 5.50 €" or "von 6.30 € Zuschlag" gives "time before 07:00". Require "Uhr" / "am" / ":" for times without a keyword like "Schicht". |
| 6 | Low | `web/lib/db.ts` `findPosting` / `saveFeedback` | Only rows with `duplicate_of IS NULL` are accepted. | Correct today, and the pipeline now keeps it so: a better duplicate is promoted to the main row before anything is sent (`Database.promote_duplicates`). Feedback stored on a row that is later demoted (before any alert) disappears from the list. Acceptable; noted so nobody "fixes" the filter. |
| 7 | Low | `matching/feedback.py` | Opens its own psycopg connection without `prepare_threshold=None`. | Fine with Neon. With Supabase's transaction pooler, prepared statements can fail; it is only one query per run, so it works in practice. Using `core.db.Database` would keep one connection setup. |
| 8 | Low | `notify/telegram.py` `_send_text` | After three 429 answers in a row it returns `False` (known failure). | Correct (429 = not delivered) and retried next run. Noted because it is the only path where Telegram is called more than once for the same text. |

### Checked and fine

* **Secrets:** no token, password or database URL reaches client components. `job-list.tsx` is the only
  client component and receives job rows only. `DATABASE_URL`, `DASHBOARD_PASSWORD` and
  `APPLICANT_CONFIG_YAML` are read on the server only. The Telegram token never appears in logs
  (`_send_text` logs status codes only; tested).
* **Dashboard auth:** every route goes through `proxy.ts` (HTTP Basic, constant-time compare, locked
  when no password is set), and every server action checks the password again (`actions.ts`
  `jobId()`), so a direct POST to an action without credentials is refused. Static assets are the only
  exception, and they contain no data.
* **SQL:** all dashboard queries use numbered parameters; ids are checked against `^[0-9a-f]{20}$`;
  statuses and stages against fixed lists.
* **Database TLS:** the Phase 1 `rejectUnauthorized: false` is gone; the provider's `sslmode=require`
  URL is used as is.
* **Nothing is submitted automatically:** the helper only drafts text and suggests a CV file name. It
  never reads or uploads the PDFs and never contacts an employer.
* **No invented facts:** cover notes and form answers use only `config/applicant.yaml` values and the
  user's own `cv_facts` sentences.
* **Delivery outcomes:** `notify.send()` reports `{"delivered", "unknown"}`. This matches the
  at-most-once claim in `run.py`: unknown deliveries stay claimed and are listed once by monitoring.
* **Umlauts:** Telegram messages are built from Python `str` and sent as JSON (UTF-8). HTML escaping
  keeps "ä/ö/ü/ß" as they are. The one broken title in the live data ("QualitÃ¤t") came from the source
  and is now repaired when jobs are created (`core/models.fix_mojibake`).

## Live end-to-end run (2026-12-08, local, fresh SQLite, `--dry-run`)

| Source | Jobs | Notes |
|---|---|---|
| arbeitsagentur | 440 | 42 queries, 400 detail pages, 177 s |
| sap | 40 of 145 | page cap 40 per run, rest follows |
| tum | 15 | |
| lidl | 29 of 201 | cap 30 per run; 1 page in Lidl's sitemap returned 404 (stale sitemap) |
| kaufland | 23 | |
| schwarz | 13 | |
| rheinmetall | 30 of 125 | |
| valeo (Workday) | 2 | both in Bietigheim-Bissingen |
| zf (SuccessFactors) | 0 | no reachable towns; disabled in `config/sources.yaml` |

* 526 jobs stored, 66 cross-source duplicates caught; 20 alerts would have been sent, all sensible
  (Lidl data internships in Neckarsulm, TUM HiWi, Mercedes/Bosch working students in Stuttgart, ...).
* **Links:** 10 random alert links (Arbeitsagentur, SAP, TUM) opened with HTTP 200 and showed the job.
* **No duplicates:** no two non-duplicate rows share a dedupe key. The run found one real gap, now fixed:
  Lidl's own posting and its Arbeitsagentur copy differ in company name and cut-off title, so they would
  have been sent twice (`core.models.titles_match` / `companies_match`, `Database.find_similar`).
* **Umlauts:** 1 of 495 jobs had a double-encoded title; repaired by `fix_mojibake` (tested).
* **Not checked live:** an actual Telegram message (no bot token on this machine). This is the first
  thing DEPLOY.md step 6 checks.
