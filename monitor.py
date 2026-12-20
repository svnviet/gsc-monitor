"""Checks Search Console sitemap + index status for lnkfl.sbs and logs anything
that needs attention. Run on a schedule (see setup_task.ps1); safe to run by hand.

Two things it checks:
  1. Sitemap processing status (errors/warnings/pending) via the Sitemaps API.
  2. Index status of a curated set of key pages via the URL Inspection API
     (this API is per-URL and quota-limited, so we only check a handful of
     high-value pages rather than all 1500+ marketing URLs).
"""
import datetime
import logging
import sys

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

import telemetry

_log = logging.getLogger("gsc-monitor.monitor")

SCOPES = ["https://www.googleapis.com/auth/webmasters"]
SITE_URL = "sc-domain:lnkfl.sbs"
SITEMAP_URL = "https://lnkfl.sbs/sitemap.xml"

# High-value pages worth watching closely. Add to this list as needed --
# keep it short, URL Inspection has a modest daily quota per property.
KEY_PAGES = [
    "https://lnkfl.sbs/",
    "https://lnkfl.sbs/tools",
    "https://lnkfl.sbs/templates",
    "https://lnkfl.sbs/features",
    "https://lnkfl.sbs/pricing",
    "https://app.lnkfl.sbs/",
]


def log(msg: str) -> None:
    ts = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    print(f"[{ts}] {msg}")
    # Also to the telemetry hub (see telemetry.py); "!!" lines are the ones needing attention.
    _log.log(logging.WARNING if msg.lstrip().startswith("!!") else logging.INFO, msg)


def get_service():
    creds = service_account.Credentials.from_service_account_file(
        "credentials.json", scopes=SCOPES
    )
    return build("searchconsole", "v1", credentials=creds)


def check_sitemap(service) -> bool:
    """Returns True if healthy (no errors)."""
    healthy = True
    try:
        result = service.sitemaps().get(siteUrl=SITE_URL, feedpath=SITEMAP_URL).execute()
    except HttpError as e:
        log(f"SITEMAP CHECK FAILED: could not fetch sitemap status: {e}")
        return False

    # The API returns these as JSON strings (int64 precision safety), not numbers.
    errors = int(result.get("errors", 0) or 0)
    warnings = int(result.get("warnings", 0) or 0)
    is_pending = result.get("isPending", False)
    last_downloaded = result.get("lastDownloaded")

    log(
        f"sitemap.xml: errors={errors} warnings={warnings} "
        f"pending={is_pending} lastDownloaded={last_downloaded}"
    )
    if errors:
        log(f"  !! {errors} sitemap error(s) reported")
        healthy = False
    if warnings:
        log(f"  !! {warnings} sitemap warning(s) reported")

    for content in result.get("contents", []):
        log(
            f"  contents: type={content.get('type')} "
            f"submitted={content.get('submitted')} indexed={content.get('indexed')}"
        )
    return healthy


def resubmit_sitemap(service) -> None:
    try:
        service.sitemaps().submit(siteUrl=SITE_URL, feedpath=SITEMAP_URL).execute()
        log(f"Resubmitted {SITEMAP_URL}")
    except HttpError as e:
        log(f"RESUBMIT FAILED: {e}")


def check_key_pages(service) -> bool:
    """Returns True if all checked pages are in good shape."""
    healthy = True
    for url in KEY_PAGES:
        try:
            result = service.urlInspection().index().inspect(
                body={"inspectionUrl": url, "siteUrl": SITE_URL}
            ).execute()
        except HttpError as e:
            log(f"URL INSPECTION FAILED for {url}: {e}")
            healthy = False
            continue

        idx = result.get("inspectionResult", {}).get("indexStatusResult", {})
        verdict = idx.get("verdict", "UNKNOWN")
        coverage = idx.get("coverageState", "unknown")
        robots_state = idx.get("robotsTxtState", "unknown")
        indexing_state = idx.get("indexingState", "unknown")
        last_crawl = idx.get("lastCrawlTime", "never")

        log(
            f"{url}\n"
            f"    verdict={verdict} coverage={coverage!r} "
            f"robotsTxt={robots_state} indexingState={indexing_state} "
            f"lastCrawl={last_crawl}"
        )

        not_yet_crawled = last_crawl == "never" and verdict == "NEUTRAL"
        if not_yet_crawled:
            # Expected for a brand-new site -- Google hasn't gotten to it yet.
            # Not itself a problem; only worth escalating if it persists for weeks.
            continue

        if verdict == "FAIL":
            log(f"  !! {url} verdict is FAIL")
            healthy = False
        if robots_state == "DISALLOWED":
            log(
                f"  !! {url} reported as blocked by robots.txt -- verify this isn't "
                f"stale (check robots.txt live) if it persists across multiple runs"
            )
            healthy = False
    return healthy


def main() -> int:
    service = get_service()

    log("=== Sitemap status ===")
    sitemap_ok = check_sitemap(service)

    if "--resubmit" in sys.argv:
        resubmit_sitemap(service)

    log("=== Key page index status ===")
    pages_ok = check_key_pages(service)

    if sitemap_ok and pages_ok:
        log("All checks passed.")
        return 0
    else:
        log("One or more checks need attention (see !! lines above).")
        return 1


if __name__ == "__main__":
    with telemetry.run("gsc-monitor.monitor"):
        exit_code = main()
    raise SystemExit(exit_code)
