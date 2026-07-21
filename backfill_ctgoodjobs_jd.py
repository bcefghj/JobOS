"""Backfill full_jd for existing CTgoodjobs jobs using the corrected selector.

Visits each CTgoodjobs job whose full_jd is empty, extracts div.jd__content,
updates DB via db.update_job_jd. Reuses data/.hk_browser_profile/ so CAPTCHA
cookie persists.

Usage:
  python3 backfill_ctgoodjobs_jd.py
"""
from __future__ import annotations

import logging
import random
import time
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("backfill_ctg_jd")

import db
from crawlers.ctgoodjobs_drission import USER_DATA_DIR, fetch_job_detail


def main():
    from DrissionPage import ChromiumPage, ChromiumOptions

    conn = db.get_conn()
    rows = conn.execute(
        "SELECT id, platform, job_id, title, company, url, full_jd FROM jobs "
        "WHERE platform='ctgoodjobs' ORDER BY id"
    ).fetchall()
    conn.close()
    jobs = [dict(r) for r in rows]
    pending = [j for j in jobs if not (j.get("full_jd") or "").strip()]
    logger.info("CTgoodjobs total=%d, pending JD backfill=%d", len(jobs), len(pending))

    if not pending:
        logger.info("Nothing to backfill.")
        return

    co = ChromiumOptions()
    co.set_user_data_path(USER_DATA_DIR)
    co.set_argument("--disable-blink-features=AutomationControlled")
    co.set_argument("--no-sandbox")

    page = ChromiumPage(co)
    logger.info("Browser launched. Starting JD backfill for %d jobs.", len(pending))

    success = 0
    empty = 0
    for i, job in enumerate(pending, 1):
        url = job.get("url") or ""
        if not url:
            logger.warning("[%d/%d] no url for job id=%d, skip", i, len(pending), job["id"])
            empty += 1
            continue

        title = (job.get("title") or "")[:40]
        logger.info("[%d/%d] %s", i, len(pending), title)

        full_jd, salary = fetch_job_detail(page, url)
        if full_jd:
            db.update_job_jd("ctgoodjobs", job["job_id"], full_jd, salary)
            success += 1
            logger.info("  got %d chars", len(full_jd))
        else:
            empty += 1
            logger.warning("  empty JD at %s", url)

        if i < len(pending):
            time.sleep(random.uniform(5.0, 8.0))

    try:
        page.quit()
    except Exception:
        pass

    logger.info("Backfill done. success=%d empty=%d", success, empty)


if __name__ == "__main__":
    main()
