# Job alerts (personal)

A small personal job alert. Every 2 hours it checks several job sources, keeps new jobs
that fit the profile in `config/profile.yaml`, and sends a **Telegram message** with the link.
No job is sent twice, even if a run is interrupted while sending (see "Never twice" below).
It warns you on Telegram when a source breaks and sends a weekly "still alive" summary.

**Putting it in the cloud: follow [DEPLOY.md](DEPLOY.md)** (database, GitHub secrets, dashboard,
monitoring, 48-hour check). The application helper in the dashboard is set up in [web/README.md](web/README.md).

```
 GitHub Actions (every 2 h)
        │
        ▼
 run.py ── collectors/ ──► Arbeitsagentur API · SAP careers · TUM job portal · LinkedIn/Indeed alert e-mails
        │                  (read from your Gmail label) · company sites from config/sources.yaml
        │                  (Lidl, Kaufland, Schwarz Group, Rheinmetall, Valeo/Workday, ...)
        ├─ dedupe + save ──► Postgres (Neon / Supabase)  ◄── web/ dashboard (optional)
        ├─ matching.score(job, profile)
        ├─ notify.send(jobs) ──► Telegram (and optional e-mail)
        └─ monitoring ──► Telegram warnings + weekly health summary
```

| Part | Files |
|---|---|
| Collecting, database, scheduling, monitoring | `core/`, `collectors/`, `config/sources.yaml`, `monitoring/`, `scripts/`, `run.py`, `.github/workflows/` |
| Scoring, notifications, profile | `matching/`, `notify/`, `config/profile.yaml` |
| Dashboard (optional) | `web/` (Next.js) |

---

## Setup (about 30 minutes)

You need: a GitHub account, Telegram on your phone, and (optional) a Gmail account.

### Step 1: Put the code on GitHub (5 min)

1. On github.com click **New repository**, name it `job-alerts`, set visibility to **Private**, and leave it empty (no README).
   * **Private** repos get 2,000 free Actions minutes a month. One run takes about 1–2 minutes, so
     12 runs a day is roughly 400–700 minutes a month. That fits.
2. In a terminal inside this folder:
   ```bash
   git remote add origin https://github.com/<your-user>/job-alerts.git
   git push -u origin main
   ```
3. On GitHub open **Actions**. If asked, click **"I understand my workflows, go ahead and enable them"**.

All secrets below go to **Settings → Secrets and variables → Actions → New repository secret**.
Names must match exactly.

### Step 2: Telegram bot (5 min)

1. In Telegram, open a chat with **@BotFather** and send `/newbot`. Choose a name and a username
   ending in `bot`. BotFather replies with a **token** like `123456789:AAH...`.
2. Open a chat with your new bot and press **Start** (or send "hi"). Bots can't message you first.
3. In a browser open `https://api.telegram.org/bot<TOKEN>/getUpdates` (put your token after `bot`).
   Find `"chat":{"id":123456789,...`. That number is your **chat id**.
   If you see `"result":[]`, send the bot another message and reload.
4. Add two GitHub secrets: `TELEGRAM_BOT_TOKEN` = the token, `TELEGRAM_CHAT_ID` = the chat id.

### Step 3: Database (5 min)

The pipeline must remember which jobs it already sent, so production needs a database that
survives between runs. Free Postgres at **Neon** is the simplest:

1. Sign up at <https://neon.tech> → **New project** → name `job-alerts`, region **Europe (Frankfurt)**.
2. On the project dashboard click **Connect** and copy the connection string. It looks like
   `postgresql://user:password@ep-xxx.eu-central-1.aws.neon.tech/neondb?sslmode=require`.
3. Add the GitHub secret `DATABASE_URL` = that string.

That's it: tables are created automatically on the first run.

*Supabase instead?* Use **Connect → Session pooler** connection string (not "Direct connection":
that one is IPv6-only and GitHub's runners can't reach it), and add `?sslmode=require` if missing.

### Step 4: LinkedIn and Indeed alerts via Gmail (optional, 10 min)

LinkedIn and Indeed forbid scraping, so we let them **e-mail** you alerts and read those e-mails.
A separate Gmail account just for alerts is best.

1. **Create the alerts:**
   * LinkedIn: search jobs (e.g. "Werkstudent" in Heilbronn), switch on **Set alert**, choose e-mail, daily.
   * Indeed (de.indeed.com): search, then click **"Get new jobs by e-mail"** / "Jobs per E-Mail erhalten".
   * If they go to your main address, forward them to the alerts Gmail.
2. **Label them in Gmail:** in the search bar type
   `from:(jobalerts-noreply@linkedin.com OR jobalert.indeed.com OR alert@indeed.com)`, click the
   filter icon → **Create filter** → tick **Apply the label** → *New label* `job-alerts` → **Create filter**.
3. **App password:** Google Account → **Security** → turn on **2-Step Verification**, then open
   <https://myaccount.google.com/apppasswords>, create one named `job-alerts`, and copy the 16 letters.
   If Gmail's settings (**See all settings → Forwarding and POP/IMAP**) show an "Enable IMAP" option, turn it on.
4. Add GitHub secrets `GMAIL_ADDRESS` (the Gmail address) and `GMAIL_APP_PASSWORD` (the 16 letters).
   If your label isn't called `job-alerts`, add a **variable** (Variables tab) `GMAIL_LABEL`.

The pipeline only *reads* that label. It never marks e-mails as read, moves or deletes them.

### Step 5: First run (2 min)

1. GitHub → **Actions** → **Job alerts** → **Run workflow**.
   For a first test tick **Dry run**: it collects and scores but sends nothing.
2. Open the run and click the job to see the log. The run page has a summary table (jobs per source).
3. Run it again without *Dry run*. Matching jobs arrive in Telegram.
   From now on it runs by itself every 2 hours. GitHub sometimes starts scheduled runs a few minutes late.

Optional variable `JOB_ALERTS_CONTACT` (e.g. your repo URL) is added to the User-Agent so site
owners can reach you.

---

### Step 6 (optional): AI rating with Claude (2 min)

The rule-based score works on its own. Optionally Claude also rates each plausible job
(0–100 plus one sentence why); the final score is 60 % rules + 40 % AI.

1. Create an API key at <https://platform.claude.com> → API keys, add it as secret `ANTHROPIC_API_KEY`.
2. Add the **variable** `LLM_SCORING` = `1`.
3. Cost cap: `llm.daily_budget_usd` in `config/profile.yaml` (default $0.50/day; override with
   variable `LLM_DAILY_BUDGET_USD`). Spending is tracked per day in the database; when the cap is
   reached, jobs get rule scores only until the next day. Only jobs with a rule score ≥ 40 are sent to the AI.

### Step 7 (optional): Dashboard (10 min)

A web page listing jobs by score with filters and application tools. Follow the [Phase 2 setup](web/README.md) to create the feedback and tracker tables before deploying.
Host the dashboard on Vercel:

1. <https://vercel.com> → **Add New → Project** → import your `job-alerts` repo.
2. **Root Directory**: `web`. Framework: Next.js (detected).
3. **Environment variables**: `DATABASE_URL` (connect to the database from step 3 with a role that
   has the permissions described in the Phase 2 setup) and `DASHBOARD_PASSWORD` (choose one).
4. **Deploy**. Open the URL; the browser asks for a password (any username, your `DASHBOARD_PASSWORD`).

Local: `cd web && npm install && DATABASE_URL=... DASHBOARD_PASSWORD=... npm run dev` (needs Postgres).

## How jobs are scored

`matching/score.py`, settings in `config/profile.yaml`. Score 0–100; sent when ≥ `matching.threshold` (50).

* **Dropped** (never sent): full-time / senior / lead roles, apprenticeships, theses, driving jobs
  (`exclude_title`); a required driving licence or own car; required French/Spanish/other languages;
  places not reachable by train from Heilbronn (`locations.home` / `locations.reachable`) unless fully remote;
  SAP jobs abroad.
* **Points**: job type (max 35), keywords in title/text (max 35, German + English), location (home 20,
  reachable 14, fully remote 18), English posting 10 / German 6, TUM Campus Heilbronn HiWi +10.
* **Penalties with a ⚠ warning**: "sehr gute Deutschkenntnisse" / "verhandlungssicheres Deutsch" (−15),
  probably full-time (−15), more than 20 h/week (−15), optional driving licence (−5), unclear location (0 points).

Telegram gets one message per job (title, company, location, score, top 2 reasons + warnings, link);
more than 5 at once arrive as one digest. Tune keywords, places and the threshold in `config/profile.yaml`.

## Running locally

```bash
# Windows: py -3.12 -m venv .venv   then   .venv\Scripts\activate
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

cp .env.example .env          # fill in what you need; without DATABASE_URL it uses SQLite (data/jobs.db)
                              # (the dashboard needs Postgres; SQLite is for the pipeline only)
python run.py --dry-run       # collect + score, send nothing
python run.py --only tum      # just one source (arbeitsagentur, sap, tum, email_alerts)
python run.py --force         # ignore the per-source waiting times
python -m collectors.email_alerts   # show what is extracted from your Gmail label
python -m pytest              # tests (offline, use recorded responses in tests/fixtures/)
cd web && npm install && npm test   # dashboard tests
```

## Sources: what we found and how we access them

| Source | How | Politeness |
|---|---|---|
| **Arbeitsagentur** | Public REST API. Search: `GET https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs` (the older `/pc/v4/jobs` now answers **403**). Details: `GET .../pc/v4/jobdetails/{base64(refnr)}`. Header `X-API-Key: jobboerse-jobsuche`. One search per term × place; remote jobs via nationwide searches for "*term* remote" / "*term* Homeoffice" (the documented `arbeitszeit=ho` filter returns nothing on v6). | Details only for jobs not yet in the database; 0.3 s between requests. |
| **SAP** (jobs.sap.com) | **No RSS feed and no public JSON search.** The search page is a Next.js app that loads results in the browser (its HTML has no jobs). The postings come from SmartRecruiters, but `api.smartrecruiters.com/robots.txt` blocks all bots except LinkedIn, so we don't use it. We read the official **sitemap** (`/en/jobs/sitemap.xml`), keep student-type slugs (working student, intern, Praktikum, ...), and read the schema.org `JobPosting` JSON-LD on each new job's page. | At most every 6 h; ≤ 40 new pages per run, 2 s apart. Never uses the `?q=`/`?search=` URLs that robots.txt disallows. |
| **TUM HiWi** | The old MyTUM "Schwarzes Brett" is **shut down**. TUM's new portal **jobs.tum.de** has an official RSS feed per category: `https://jobs.tum.de/stellen/feed.xml?category=student&lang=de`. Each new item's page gives location (Standort), hours, start date and deadline. Campus Heilbronn has no separate board; its HiWi jobs appear in this feed with location "Heilbronn". | At most every 3 h; only new items' pages, 2 s apart. |
| **LinkedIn / Indeed** | Not scraped (their terms forbid it). Alert e-mails are read from a Gmail label via IMAP (read-only). Title, company, location and a clean link (`linkedin.com/jobs/view/<id>/`, `de.indeed.com/viewjob?jk=<id>`) are taken from each job card. | — |
| **Lidl, Kaufland** (jobs.lidl.de, jobs.kaufland.de) | Official sitemaps; the town is part of every job link (`...-neckarsulm-773344`), so only student-type jobs (Werkstudent, Praktikum, Studentenjob, Aushilfe, Minijob) in reachable towns are opened. Each page has `JobPosting` JSON-LD. Schülerpraktikum, Ausbildung and theses are skipped. | robots.txt checked (only `/cps/` is disallowed); ≤ 30 new pages per run, 2 s apart, at most every 4 h. |
| **Schwarz Group** (jobs.schwarz: Schwarz Digits, Schwarz IT, Corporate Solutions) | Sitemap `/sitemap/jobs.xml` + JSON-LD. Pages give only the postcode (74172), so the town is set to Neckarsulm. | As above, every 6 h. |
| **Rheinmetall** (incl. KS Kolbenschmidt, Neckarsulm) | The site's sitemap (~5 MB, 1,400 jobs) + JSON-LD. Links have no town, so all student-type jobs are opened once; matching drops far-away ones. | robots.txt blocks only other languages' job pages (we use `/de/job/`); every 12 h. |
| **Workday sites** (Valeo, Bietigheim-Bissingen) | The JSON search the career page itself calls: `POST https://<tenant>.wd3.myworkdayjobs.com/wday/cxs/<tenant>/<site>/jobs`, one search per term; details via `GET .../job/<path>`. Only jobs whose location is a reachable town are opened. | robots.txt allows it (only `/refreshFacet/` is blocked); every 6 h. |
| **SuccessFactors sites** (e.g. jobs.zf.com) | Sitemap with `/job/<Town>-<Title>/<id>/` links + JSON-LD. ZF is configured but disabled: no ZF jobs in reachable towns. | Same rules. |
| Not used | **Bechtle** (Neckarsulm): its robots.txt disallows `/career*`. **SmartRecruiters** (Bosch, SAP's backend): robots.txt blocks all bots. | — |

Each collector has timeouts, retries with exponential backoff (429/5xx), and one log line per run.
A failing source is logged (and shown as a warning on the Actions run) but never stops the others.
The company-site collectors check robots.txt (with `*` and `$` wildcards, RFC 9309) before every request.

### Never twice

* Every job gets a stable `id` (hash of source + source id). Known ids are skipped.
* The same job from two sources is stored as `duplicate_of` the first one: same title + company after
  normalisation ("(m/w/d)", "GmbH" removed), and also when one source cut the title off
  ("... Qualität und Nachhalti") or writes the company longer ("Lidl Dienstleistung GmbH & Co. KG" = "Lidl").
  Copies are scored too, and if a copy fits better (e.g. a chain's ad in Heilbronn after the same ad in
  Hamburg) it replaces the first one before anything is sent. Only one job per group is ever sent.
* Before sending, each job is **claimed** in the database (one conditional update, so a local run and
  GitHub Actions can never both get it). After sending: delivered → `notified_at`; definitely not
  delivered (Telegram said no) → released and retried next run; **unknown** (timeout, crash) → stays
  claimed and is never sent again. Monitoring then sends you those jobs' links once, so nothing is lost.
* The workflow uses a `concurrency` group, so two scheduled runs can't overlap.

### Monitoring (`monitoring/`)

After every run, via the same Telegram bot:

* ⚠️ a source failed **3 runs in a row** (with the last error), and ✅ when it works again;
* ⚠️ a source that normally lists jobs returned **0** (the site probably changed);
* ⚠️ alerts whose delivery is unknown, with their links;
* 🩺 a **"still alive" summary** after the first run and then every 7 days: new jobs per source, runs,
  errors, alerts sent.

If a whole run fails (database down, wrong secret), the workflow sends one Telegram message, and GitHub
e-mails you about the failed run. A run in which not a single alert got through counts as failed, so a
wrong bot token is noticed too.

## Adding a new source (e.g. a company career page)

**Workday, SuccessFactors or any site with a job sitemap: no code.** Add an entry to
`config/sources.yaml` (the file explains every option), e.g.

```yaml
workday:
  - name: acme                     # becomes the job's source; letters/digits/_ only
    company: ACME
    url: https://acme.wd3.myworkdayjobs.com/ACME_Careers   # the career site as it opens in the browser
```

Then run `python run.py --dry-run --force --only acme` and check the log. Check the site's robots.txt
first; the collector refuses disallowed URLs anyway.

**Anything else:**

1. Create `collectors/<name>.py` with a subclass of `collectors.base.Collector`:
   ```python
   class MyCompanyCollector(Collector):
       name = "mycompany"
       min_interval_hours = 6          # be polite with HTML sites

       def fetch(self) -> list[Job]:
           data = self.get("https://example.com/careers/api/jobs").json()   # timeout + retries built in
           return [Job.create(source=self.name, source_job_id=j["id"], title=j["title"],
                              company="MyCompany", location=j["city"], url=j["url"]) for j in data]
   ```
   Many companies use Workday or SuccessFactors, which often have a JSON endpoint. Check `robots.txt` first.
2. Add one line to `FACTORIES` in `collectors/__init__.py`.
3. Record a sample response into `tests/fixtures/<name>/` and add `tests/test_<name>.py`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Run fails with "DATABASE_URL missing" | Add the secret (step 3). |
| `email_alerts` error "label ... not found" | The Gmail label name must match `GMAIL_LABEL` (default `job-alerts`). |
| `email_alerts` login error | Use an **app password**, not your normal password; 2-Step Verification must be on. |
| A source shows `error` in the summary | Open the log line. Sites change; the other sources keep working. |
| No Telegram message | Check the run summary: "notified: 0" means nothing scored above the threshold (`matching.threshold` in `config/profile.yaml`). |
| Scheduled runs stopped | In **public** repos GitHub pauses schedules after 60 days without activity; re-enable them under Actions. |
| "⚠️ Source X returned 0 jobs" | The site changed its sitemap or URLs. Run `python run.py --dry-run --force --only X -v` locally and look at the log; set `enabled: false` in `config/sources.yaml` until fixed. |
| "alert(s) may not have arrived" | A run was interrupted while sending. The message lists the jobs; nothing else to do. |
