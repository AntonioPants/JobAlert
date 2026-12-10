# Deploy: run it in the cloud, without your laptop

About 45 minutes, all in the browser. At the end, GitHub runs the job alert every 2 hours, sends
alerts and a health summary to Telegram, and the dashboard (with the application helper) runs on Vercel.

What runs where:

| Piece | Where | Cost |
|---|---|---|
| Collect, score, send alerts, monitoring | GitHub Actions (your private repo), every 2 hours | free: about 600–900 of the 2,000 free minutes per month |
| Database | Neon Postgres (Frankfurt) | free tier |
| Alerts and warnings | your Telegram bot | free |
| Dashboard + application helper | Vercel | free (Hobby) |

You never paste a secret into a file in the repo. Secrets go only into GitHub, Neon, and Vercel settings.

---

## Step 0: Check the repository (2 min)

1. Open <https://github.com/AntonioPants/JobAlert> → **Settings** → **General**, scroll to
   **Danger Zone**: it must say *"This repository is currently private"*. If not, click
   **Change visibility → Private**. (CVs never go into the repo anyway; `.gitignore` blocks
   `assets/cv/`, `config/applicant.yaml` and every `*.pdf`.)
2. The Phase 2 work must be on `main`. On the repo page: **Pull requests → New pull request**,
   base `main`, compare `phase2/claude` (it already contains `phase2/codex`) → **Create pull request**.
   Wait for the green check (the **Tests** workflow), then **Merge pull request**.

## Step 1: Telegram bot (5 min)

If you have not done it yet, follow README **Step 2**. You end up with two values:
`TELEGRAM_BOT_TOKEN` (looks like `123456789:AA...`) and `TELEGRAM_CHAT_ID` (a number).
Send your bot any message once, otherwise it is not allowed to write to you.

## Step 2: Database on Neon (5 min)

1. Sign up at <https://neon.tech> (GitHub login is fine) → **Create project**.
   Name `job-alerts`, Postgres version: the default, **Region: AWS Europe Central 1 (Frankfurt)**.
2. On the project dashboard click **Connect**. Keep the role `neondb_owner` and database `neondb`,
   and copy the connection string. It looks like
   `postgresql://neondb_owner:...@ep-xxx.eu-central-1.aws.neon.tech/neondb?sslmode=require`.
   This is the **pipeline's** `DATABASE_URL`. Keep it somewhere private for step 3.

You don't need to create tables: every run creates and upgrades them (`core/db.py`, safe to repeat).

## Step 3: GitHub secrets and variables (5 min)

Repo → **Settings → Secrets and variables → Actions**.

**Secrets** tab → **New repository secret**, one by one:

| Name | Value | Needed |
|---|---|---|
| `DATABASE_URL` | the Neon string from step 2 | yes |
| `TELEGRAM_BOT_TOKEN` | from step 1 | yes |
| `TELEGRAM_CHAT_ID` | from step 1 | yes |
| `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD` | README step 4 (LinkedIn/Indeed alert e-mails) | optional |
| `ANTHROPIC_API_KEY` | README step 6 (AI rating) | optional |

**Variables** tab → **New repository variable** (not secret, because they are not sensitive):

| Name | Value | When |
|---|---|---|
| `JOB_ALERTS_CONTACT` | your e-mail or a URL; put into the User-Agent so sites can reach you | recommended |
| `LLM_SCORING` | `1` | only with `ANTHROPIC_API_KEY` |
| `DASHBOARD_BASE_URL` | `https://<your-dashboard>.vercel.app` | after step 6 |
| `KEYWORD_FEEDBACK` | `1` | after step 6 |

## Step 4: First run (5 min)

1. Repo → **Actions** → **Job alerts** → **Run workflow** → tick **Dry run** and **Force** → **Run workflow**.
2. Open the run when it finishes (first time: about 8–10 minutes, because every source starts empty).
   The summary shows a table of sources: each should say `ok`. Expect a few hundred new jobs.
   *Dry run* means nothing was sent, but the tables now exist in Neon.
3. **Run workflow** again, this time **without** Dry run. Within a few minutes Telegram shows:
   * up to 20 job alerts (as one digest if more than 5),
   * a **🩺 "Job alerts: still alive"** summary (the first one is sent right away; then weekly).
4. Check in Telegram: German umlauts look right (ä, ö, ü, ß), and tapping a job link opens the job.

From now on the workflow runs by itself at minute 17 of every second hour (UTC). Your laptop can be off.

## Step 5: Dashboard tables (3 min)

The application helper keeps your Save/Dismiss decisions and your applications in two extra tables.

1. Neon → your project → **SQL Editor**.
2. Open [`web/phase2.sql`](web/phase2.sql) on GitHub, click **Copy raw file**, paste it into the editor,
   **Run**. (Safe to run again.)
3. Create a separate login for the dashboard, with only the rights it needs. Paste and run, after
   replacing the password with a long random one (e.g. from a password manager):

   ```sql
   CREATE ROLE dashboard WITH LOGIN PASSWORD 'replace-with-a-long-random-password';
   GRANT USAGE ON SCHEMA public TO dashboard;
   GRANT SELECT ON jobs TO dashboard;
   GRANT SELECT, INSERT, UPDATE ON job_feedback, applications TO dashboard;
   GRANT INSERT ON job_feedback_events TO dashboard;
   GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO dashboard;
   ```

4. The dashboard's connection string is the one from step 2 with `neondb_owner:<password>` replaced by
   `dashboard:<the password you just chose>`.

*(If you have Python working locally, `python scripts/migrate.py --dashboard` does 2. for you, and
`python scripts/migrate.py --from sqlite:///data/jobs.db` copies jobs you collected locally into Neon.)*

## Step 6: Dashboard on Vercel (10 min)

1. Prepare your application facts: copy the example from [web/README.md](web/README.md) (or
   `config/applicant.example.yaml` if it exists) into a text editor and fill in your values
   (start 01.01.2027, until 30.09.2028, 10–15 hours, 18 € for working-student roles, no car, ...).
   Only facts that are true; the helper never adds any.
2. <https://vercel.com> → sign in with GitHub → **Add New → Project** → import `JobAlert`.
3. **Root Directory**: `web`. Framework: Next.js (detected).
4. **Environment Variables**:

   | Name | Value |
   |---|---|
   | `DATABASE_URL` | the **dashboard** connection string from step 5 |
   | `DASHBOARD_PASSWORD` | a password you choose for the web page |
   | `APPLICANT_CONFIG_YAML` | the whole YAML text from 1. |

5. **Deploy**. Open the URL: the browser asks for a password (any user name, your `DASHBOARD_PASSWORD`).
6. Back in GitHub (step 3, Variables): set `DASHBOARD_BASE_URL` to the Vercel URL (`https://...vercel.app`,
   nothing after `.app`) and `KEYWORD_FEEDBACK` to `1`. From the next run, every alert has an
   **Application helper** button that opens the job in the dashboard.

Keep your CV PDFs in `assets/cv/` on your laptop only. The helper tells you which one to attach; you
send every application yourself. Nothing is ever sent to an employer automatically.

## Step 7: The 48-hour check

Leave the laptop off or closed. After 48 hours:

- [ ] **Actions → Job alerts** lists about 24 scheduled runs, nearly all green. (GitHub sometimes
      starts a scheduled run a few minutes late or skips one at busy times; that's normal.)
- [ ] Telegram received job alerts during those days, and no job came twice.
- [ ] The 🩺 summary arrived after the first run (the next one comes 7 days later).
- [ ] The dashboard shows the jobs and the Application helper works for one of them.
- [ ] No ⚠️ "Source ... failed 3 runs in a row" message, or if there was one, it was followed by ✅.

### Test that warnings reach you (optional, 5 min)

1. GitHub → Settings → Secrets → edit `TELEGRAM_CHAT_ID` and change the last digit.
2. Actions → Job alerts → Run workflow (not dry run). If there are jobs to send, the run turns **red**
   (no alert could be delivered) and GitHub sends you an e-mail about the failed run. That e-mail is
   the channel that still works when Telegram does not.
3. Put the correct `TELEGRAM_CHAT_ID` back. The jobs from step 2 are sent on the next run.

## What you get warned about

| Message | Meaning | What to do |
|---|---|---|
| ⚠️ *Source X failed 3 runs in a row* | the site is down or changed | usually nothing; if it lasts days, see README troubleshooting |
| ⚠️ *Source X returned 0 jobs although it normally lists some* | the site changed its pages | run locally with `--only X -v`, or set `enabled: false` in `config/sources.yaml` |
| ⚠️ *N alert(s) may not have arrived* | a run was interrupted while sending | look at the listed jobs; they are not sent again |
| ⚠️ *Job alerts: the GitHub Actions run failed* | the whole run failed (database, secret, crash) | open the link; sent once per outage |
| 🩺 *still alive* | weekly summary | nothing |
| E-mail from GitHub "Run failed" | same as above, without Telegram | check secrets |

## If something goes wrong

| Problem | Fix |
|---|---|
| Run fails at "Check secrets" | a secret name is misspelled or missing (step 3). |
| `connection ... timeout` / `could not translate host name` | copy the Neon connection string again; it must end with `?sslmode=require`. |
| No Telegram message at all, run green, "notified: 0" | nothing scored above the threshold yet; the 🩺 summary still arrives. |
| Run red with "no alert delivered" | `TELEGRAM_BOT_TOKEN` or `TELEGRAM_CHAT_ID` wrong, or you never messaged the bot. |
| Dashboard says "permission denied for table ..." | rerun the `GRANT` lines of step 5 (after `web/phase2.sql`). |
| Dashboard asks for the password again and again | `DASHBOARD_PASSWORD` not set in Vercel, or the deployment was made before you set it: redeploy. |
