"""Submits URLs to Google's Indexing API to speed up initial discovery of a
new domain. NOTE: this API is officially documented as being for
JobPosting/BroadcastEvent content only -- using it for regular marketing
pages is unsanctioned. Google generally just ignores/deprioritizes
unsupported submissions rather than penalizing the site, but this is a
deliberate choice made with that tradeoff understood, not a guaranteed win.

Respects Google's ~200 requests/day/project quota by capping each run and
tracking already-submitted URLs in submitted.json, so running this daily
(see run_push_indexing.ps1) works through the full sitemap over several days
without re-submitting the same URLs or blowing the quota.
"""
import datetime
import logging
import json
import re
import sys
import time
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

import telemetry

_log = logging.getLogger("gsc-monitor.push-indexing")

SCOPES = ["https://www.googleapis.com/auth/indexing"]
STATE_FILE = Path(__file__).parent / "submitted.json"
SITEMAP_DIR = Path(r"C:\Users\Administrator\Desktop\LinkFlowV\public")

DAILY_CAP = 180  # leave margin under Google's ~200/day quota
REQUEST_DELAY_SECONDS = 0.3

# Main/hub pages -- always submitted first, every run, since they're the
# highest-value pages and cheap to keep fresh even after the initial push.
PRIORITY_PATHS = [
    "/",
    "/enterprise",
    "/customers",
    "/about",
    "/contact",
    "/solutions",
    "/workflows",
    "/features",
    "/templates",
    "/tools",
    "/learn",
    "/blog",
    "/docs",
    "/compare",
]


def log(msg: str) -> None:
    ts = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    print(f"[{ts}] {msg}")
    # Also to the telemetry hub (see telemetry.py); "!!" lines are the ones needing attention.
    _log.log(logging.WARNING if msg.lstrip().startswith("!!") else logging.INFO, msg)


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True))


def all_sitemap_urls() -> list[str]:
    urls: set[str] = set()
    for f in SITEMAP_DIR.glob("sitemap-*.xml"):
        xml = f.read_text(encoding="utf-8")
        urls.update(re.findall(r"<loc>([^<]+)</loc>", xml))
    return sorted(urls)


def get_service():
    creds = service_account.Credentials.from_service_account_file(
        str(Path(__file__).parent / "credentials.json"), scopes=SCOPES
    )
    return build("indexing", "v3", credentials=creds)


def submit(service, url: str) -> tuple[bool, str]:
    try:
        service.urlNotifications().publish(
            body={"url": url, "type": "URL_UPDATED"}
        ).execute()
        return True, "ok"
    except HttpError as e:
        return False, f"{e.status_code} {e.reason}"


def main() -> int:
    service = get_service()
    state = load_state()

    priority_urls = [f"https://lnkfl.sbs{p}" for p in PRIORITY_PATHS]
    rest_urls = [u for u in all_sitemap_urls() if u not in priority_urls]

    submitted_count = 0
    failures: list[str] = []

    # Priority pages: resubmit every run (cheap, keeps them fresh).
    log(f"Submitting {len(priority_urls)} priority pages...")
    for url in priority_urls:
        ok, detail = submit(service, url)
        submitted_count += 1
        if ok:
            state[url] = datetime.datetime.now(datetime.UTC).isoformat()
        else:
            failures.append(f"{url}: {detail}")
        time.sleep(REQUEST_DELAY_SECONDS)
        if submitted_count >= DAILY_CAP:
            log(f"Hit daily cap ({DAILY_CAP}) during priority batch.")
            save_state(state)
            return 0

    # Remaining sitemap URLs: only ones not yet submitted, until cap.
    pending = [u for u in rest_urls if u not in state]
    remaining_budget = DAILY_CAP - submitted_count
    batch = pending[:remaining_budget]
    log(
        f"{len(pending)} sitemap URLs never submitted; "
        f"submitting {len(batch)} this run (budget remaining: {remaining_budget})"
    )
    for url in batch:
        ok, detail = submit(service, url)
        submitted_count += 1
        if ok:
            state[url] = datetime.datetime.now(datetime.UTC).isoformat()
        else:
            failures.append(f"{url}: {detail}")
        time.sleep(REQUEST_DELAY_SECONDS)

    save_state(state)

    total_urls = len(priority_urls) + len(rest_urls)
    total_done = len(state)
    log(f"Submitted {submitted_count} URL(s) this run.")
    log(f"Overall progress: {total_done}/{total_urls} URLs ever submitted.")
    if failures:
        log(f"{len(failures)} failure(s):")
        for f in failures[:10]:
            log(f"  {f}")
    if not pending[len(batch):]:
        log("Backlog fully submitted -- future runs will just refresh priority pages.")
    else:
        log(f"{len(pending) - len(batch)} URL(s) still pending for future runs.")

    return 1 if failures else 0


if __name__ == "__main__":
    with telemetry.run("gsc-monitor.push-indexing"):
        exit_code = main()
    raise SystemExit(exit_code)
