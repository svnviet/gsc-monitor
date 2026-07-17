# gsc-monitor

Search Console automation for `lnkfl.sbs`: sitemap health monitoring, URL
Inspection status checks, and an Indexing API push to speed up initial
discovery of a new domain.

## Scripts

- `monitor.py` — checks sitemap processing status (errors/warnings/pending)
  and URL Inspection status for a curated list of key pages (`KEY_PAGES`).
  Pass `--resubmit` to also push a fresh sitemap submission.
- `push_indexing.py` — submits URLs to the Indexing API: main/hub pages every
  run, plus a daily batch working through the full sitemap backlog (capped at
  `DAILY_CAP` to stay under Google's ~200 requests/day quota). Tracks
  already-submitted URLs in `submitted.json` (gitignored, machine-local) so
  runs don't waste quota resubmitting.

  **Note:** the Indexing API is officially documented as being for
  JobPosting/BroadcastEvent structured content only. Using it for regular
  marketing pages, as this script does, is not sanctioned by Google — it
  generally works in practice (Google either indexes faster or ignores the
  unsupported submission), but is a deliberate tradeoff, not a guaranteed or
  risk-free win.

- `run_daily.ps1` / `run_push_indexing.ps1` — wrappers that log output and are
  what's actually registered in Windows Task Scheduler (`GSC-Monitor-LinkFlow`
  at 9:00 AM, `GSC-Push-Indexing-LinkFlow` at 9:30 AM daily).

## Setup

1. `python -m venv .venv && .venv\Scripts\pip install -r requirements.txt`
2. Get a service account credentials file:
   - Google Cloud Console → APIs & Services → enable "Search Console API"
     and "Web Search Indexing API"
   - Credentials → Create Credentials → Service Account → Keys → Add Key →
     JSON. Save it as `credentials.json` in this directory (gitignored,
     never commit it).
   - In Search Console → Settings → Users and permissions, add the service
     account's `...@...iam.gserviceaccount.com` email:
     - **Owner** permission if you want `push_indexing.py` to work (the
       Indexing API specifically requires Owner, not just Full user).
     - Full user is enough for `monitor.py` alone.
3. Run `.venv\Scripts\python monitor.py` to verify connectivity.
4. Register the scheduled tasks (see the `Register-ScheduledTask` calls used
   to set these up, or recreate manually via Task Scheduler pointing at the
   `run_*.ps1` wrappers).
