# Job alerts (personal)

A small personal job alert. Every 2 hours it checks several job sources, keeps new jobs
that fit the profile in `config/profile.yaml`, and sends a **Telegram message** with the link.
No job is sent twice.

```
 GitHub Actions (every 2 h)
        │
        ▼
 run.py ── collectors/ ──► Arbeitsagentur API · SAP careers · TUM job portal · LinkedIn/Indeed alert e-mails
        │                                                              (read from your Gmail label)
        ├─ dedupe + save ──► Postgres (Neon / Supabase)  ◄── web/ dashboard (optional)
        ├─ matching.score(job, profile)
        └─ notify.send(jobs) ──► Telegram (and optional e-mail)
```

| Part | Who | Files |
|---|---|---|
| Collecting, database, scheduling | Agent A | `core/`, `collectors/`, `run.py`, `.github/workflows/` |
| Scoring, notifications, dashboard, profile | Agent B | `matching/`, `notify/`, `web/`, `config/profile.yaml` |

---

## Setup (about 30 minutes)

You need: a GitHub account, Telegram on your phone, and (optional) a Gmail account.

### Step 1: Put the code on GitHub (5 min)

1. On github.com click **New repository**, name it `job-alerts`, and leave it empty (no README).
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

## Running locally

```bash
# Windows: py -3.12 -m venv .venv   then   .venv\Scripts\activate
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

cp .env.example .env          # fill in what you need; without DATABASE_URL it uses SQLite (data/jobs.db)
python run.py --dry-run       # collect + score, send nothing
python run.py --only tum      # just one source (arbeitsagentur, sap, tum, email_alerts)
python run.py --force         # ignore the per-source waiting times
python -m collectors.email_alerts   # show what is extracted from your Gmail label
python -m pytest              # tests (offline, use recorded responses in tests/fixtures/)
```

## Sources: what we found and how we access them

| Source | How | Politeness |
|---|---|---|
| **Arbeitsagentur** | Public REST API. Search: `GET https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs` (the older `/pc/v4/jobs` now answers **403**). Details: `GET .../pc/v4/jobdetails/{base64(refnr)}`. Header `X-API-Key: jobboerse-jobsuche`. One search per term × place; remote jobs via nationwide searches for "*term* remote" / "*term* Homeoffice" (the documented `arbeitszeit=ho` filter returns nothing on v6). | Details only for jobs not yet in the database; 0.3 s between requests. |
| **SAP** (jobs.sap.com) | **No RSS feed and no public JSON search.** The search page is a Next.js app that loads results in the browser (its HTML has no jobs). The postings come from SmartRecruiters, but `api.smartrecruiters.com/robots.txt` blocks all bots except LinkedIn, so we don't use it. We read the official **sitemap** (`/en/jobs/sitemap.xml`), keep student-type slugs (working student, intern, Praktikum, ...), and read the schema.org `JobPosting` JSON-LD on each new job's page. | At most every 6 h; ≤ 40 new pages per run, 2 s apart. Never uses the `?q=`/`?search=` URLs that robots.txt disallows. |
| **TUM HiWi** | The old MyTUM "Schwarzes Brett" is **shut down**. TUM's new portal **jobs.tum.de** has an official RSS feed per category: `https://jobs.tum.de/stellen/feed.xml?category=student&lang=de`. Each new item's page gives location (Standort), hours, start date and deadline. Campus Heilbronn has no separate board; its HiWi jobs appear in this feed with location "Heilbronn". | At most every 3 h; only new items' pages, 2 s apart. |
| **LinkedIn / Indeed** | Not scraped (their terms forbid it). Alert e-mails are read from a Gmail label via IMAP (read-only). Title, company, location and a clean link (`linkedin.com/jobs/view/<id>/`, `de.indeed.com/viewjob?jk=<id>`) are taken from each job card. | — |

Each collector has timeouts, retries with exponential backoff (429/5xx), and one log line per run.
A failing source is logged (and shown as a warning on the Actions run) but never stops the others.

### Never twice

* Every job gets a stable `id` (hash of source + source id). Known ids are skipped.
* The same job from two sources (same title + company after normalisation, e.g. "(m/w/d)" and
  "GmbH" removed) is stored as `duplicate_of` the first one and never sent.
* A job is marked `notified_at` only after `notify.send()` reports it delivered. A failed send is retried
  on the next run, and a job that was sent is never selected again.
* The workflow uses a `concurrency` group, so two runs can't overlap.

## Adding a new source (e.g. a company career page)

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
