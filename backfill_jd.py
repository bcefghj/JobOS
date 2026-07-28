"""Backfill full_jd for the 155 crawled Guangdong jobs.

Visits each job detail page, extracts .job-sec-text, updates DB.
Keeps browser open across all fetches; 3-5s random delay; one retry on failure.
"""
from __future__ import annotations

import logging
import random
import time
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("backfill_jd")

import db
from crawlers.boss_drission import USER_DATA_DIR, _check_login, _ensure_login

JD_SELECTOR = "css:.job-sec-text"


def fetch_jd_for_page(page, job_url: str, retry: bool = True) -> str:
    """Visit a job detail page and extract JD text. Returns '' on failure."""
    try:
        page.get(job_url)
        time.sleep(random.uniform(1.5, 2.5))
        el = page.ele(JD_SELECTOR, timeout=8)
        if el:
            text = el.text.strip()
            if text:
                return text
        # Some pages use a different layout
        el = page.ele("css:.job-detail-section, css:.text", timeout=3)
        if el:
            text = el.text.strip()
            if text:
                return text
        if retry:
            logger.warning("  retry once: %s", job_url)
            time.sleep(2)
            return fetch_jd_for_page(page, job_url, retry=False)
        return ""
    except Exception as e:
        if retry:
            logger.warning("  retry once (exc): %s", e)
            time.sleep(2)
            return fetch_jd_for_page(page, job_url, retry=False)
        logger.error("  failed: %s", e)
        return ""


def main():
    from DrissionPage import ChromiumPage, ChromiumOptions

    # Get all jobs that need JD backfill
    conn = db.get_conn()
    rows = conn.execute(
        "SELECT id, title, company, url, source_url, full_jd FROM jobs WHERE platform='boss' ORDER BY id"
    ).fetchall()
    conn.close()
    jobs = [dict(r) for r in rows]
    pending = [j for j in jobs if not (j.get("full_jd") or "").strip()]
    logger.info("Total jobs: %d, pending JD backfill: %d", len(jobs), len(pending))

    if not pending:
        logger.info("Nothing to backfill.")
        return

    co = ChromiumOptions()
    co.set_user_data_path(USER_DATA_DIR)
    co.set_argument("--disable-blink-features=AutomationControlled")
    co.set_argument("--no-sandbox")

    page = ChromiumPage(co)
    logger.info("Browser launched, ensuring login...")

    if not _ensure_login(page, login_timeout=180):
        logger.error("Login failed. Aborting.")
        page.quit()
        return

    logger.info("Login OK. Starting JD backfill for %d jobs.", len(pending))

    conn = db.get_conn()
    success = 0
    failed = 0
    empty = 0

    for i, job in enumerate(pending, 1):
        url = job.get("url") or job.get("source_url") or ""
        if not url:
            logger.warning("[%d/%d] no url for job id=%d, skip", i, len(pending), job["id"])
            failed += 1
            continue

        title = (job.get("title") or "")[:24]
        company = (job.get("company") or "")[:16]
        logger.info("[%d/%d] %s | %s", i, len(pending), company, title)

        jd = fetch_jd_for_page(page, url)
        if jd:
            conn.execute(
                "UPDATE jobs SET full_jd=? WHERE id=?",
                (jd, job["id"]),
            )
            conn.commit()
            success += 1
            logger.info("  got %d chars", len(jd))
        else:
            empty += 1
            logger.warning("  empty JD at %s", url)

        # Anti-detection: random delay 3-5s between requests
        if i < len(pending):
            delay = random.uniform(3.0, 5.0)
            time.sleep(delay)

        # Re-check login every 50 jobs
        if i % 50 == 0 and not _check_login(page):
            logger.warning("  login lost mid-way, re-logging in...")
            if not _ensure_login(page, login_timeout=120):
                logger.error("  re-login failed, aborting")
                break

    conn.close()
    try:
        page.quit()
    except Exception:
        pass

    logger.info("Backfill done. success=%d empty=%d failed=%d", success, empty, failed)


if __name__ == "__main__":
    main()
