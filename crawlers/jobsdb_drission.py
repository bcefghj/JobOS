"""JobsDB Hong Kong crawler using DrissionPage (real browser).

JobsDB uses Cloudflare and Next.js SSR. Pure requests get 403/404.
DrissionPage renders the page in a real Chrome browser, bypassing Cloudflare.
We parse the rendered DOM rather than intercepting API calls (Next.js RSC
payloads are complex and unstable across releases).

Cookie persists across runs via data/.hk_browser_profile/, so Cloudflare
challenges and any login state are remembered.

Install: pip install DrissionPage
"""

from __future__ import annotations

import time
import random
import re
import logging
from pathlib import Path
from urllib.parse import quote

logger = logging.getLogger(__name__)

BASE_URL = "https://hk.jobsdb.com"
USER_DATA_DIR = str(Path(__file__).parent.parent / "data" / ".hk_browser_profile")

SALARY_RE = re.compile(
    r"\$[\d,]+(?:\s*[–-]\s*\$?[\d,]+)?\s*per\s*(?:month|year|hour)",
    re.IGNORECASE,
)

# 中英文都接受（与 requests 版一致）
CITY_MAP = {
    "香港": "", "Hong Kong": "", "HK": "",
    "中環": "Central", "Central": "Central",
    "金鐘": "Admiralty", "Admiralty": "Admiralty",
    "灣仔": "Wan Chai", "Wan Chai": "Wan Chai",
    "銅鑼灣": "Causeway Bay", "Causeway Bay": "Causeway Bay",
    "尖沙咀": "Tsim Sha Tsui", "TST": "Tsim Sha Tsui", "Tsim Sha Tsui": "Tsim Sha Tsui",
    "觀塘": "Kwun Tong", "Kwun Tong": "Kwun Tong",
    "葵涌": "Kwai Chung", "Kwai Chung": "Kwai Chung",
    "沙田": "Sha Tin", "Sha Tin": "Sha Tin",
    "九龍灣": "Kowloon Bay", "Kowloon Bay": "Kowloon Bay",
}


def search_jobsdb_drission(
    keyword: str = "AI",
    city: str = "香港",
    *,
    max_pages: int = 3,
    delay_range: tuple[float, float] = (3.0, 5.0),
    fetch_jd: bool = True,
) -> list[dict]:
    """Search JobsDB HK via real browser. Renders JS, bypasses Cloudflare.

    When fetch_jd=True, visits each job's detail page after the listing pass
    and fills in full_jd (and salary if missing). Returns normalized job dicts.
    """
    try:
        from DrissionPage import ChromiumPage, ChromiumOptions
    except ImportError:
        logger.error("DrissionPage not installed. Run: pip install DrissionPage")
        return []

    location = CITY_MAP.get(city, city)
    all_jobs: list[dict] = []

    co = ChromiumOptions()
    co.set_user_data_path(USER_DATA_DIR)
    co.set_argument("--disable-blink-features=AutomationControlled")
    co.set_argument("--no-sandbox")

    try:
        page = ChromiumPage(co)
    except Exception as e:
        logger.error("Failed to launch Chrome for JobsDB: %s", e)
        return []

    try:
        for pg in range(1, max_pages + 1):
            url = f"{BASE_URL}/jobs?keywords={quote(keyword)}"
            if location:
                url += f"&location={quote(location)}"
            if pg > 1:
                url += f"&page={pg}"

            logger.info("JobsDB Drission: page %d -> %s", pg, url)
            page.get(url)

            # Wait for Cloudflare challenge or job cards
            if not _wait_for_results(page):
                logger.warning("JobsDB page %d: no results appeared", pg)
                break

            jobs_on_page = _parse_rendered(page)
            if not jobs_on_page:
                logger.info("JobsDB page %d: 0 jobs parsed, stopping", pg)
                break

            all_jobs.extend(jobs_on_page)
            logger.info("JobsDB Drission: page %d got %d jobs", pg, len(jobs_on_page))

            if pg < max_pages:
                time.sleep(random.uniform(*delay_range))

    except Exception as e:
        logger.error("JobsDB Drission error: %s", e)
    finally:
        # JD fetch happens before page.quit() so the session is reused.
        if fetch_jd and all_jobs:
            _fetch_all_jd(page, all_jobs)
        try:
            page.quit()
        except Exception:
            pass

    logger.info("JobsDB Drission: total %d jobs for '%s' in %s", len(all_jobs), keyword, city)
    return all_jobs


def _fetch_all_jd(page, jobs: list[dict]) -> None:
    """Visit each job's detail page and fill full_jd + salary in-place."""
    total = len(jobs)
    logger.info("JobsDB: fetching full JD for %d jobs...", total)
    for i, job in enumerate(jobs, 1):
        url = job.get("url") or ""
        if not url:
            continue
        full_jd, salary = fetch_job_detail(page, url)
        if full_jd:
            job["full_jd"] = full_jd
        if salary and not (job.get("salary") or "").strip():
            job["salary"] = salary
        if i % 10 == 0:
            logger.info("JobsDB JD: %d/%d done", i, total)
        if i < total:
            time.sleep(random.uniform(3.0, 5.0))


def fetch_job_detail(page, job_url: str, *, retry: bool = True) -> tuple[str, str]:
    """Visit a JobsDB job detail page, return (full_jd, salary).

    JD selector: [data-automation="jobAdDetails"]
    Salary: regex over [data-automation="jobDetailsPage"] full text.
    Returns ("", "") on failure. One retry on exception or empty.
    """
    try:
        page.get(job_url)
        time.sleep(random.uniform(1.5, 2.5))

        # Wait briefly for JD container; fall back if not present.
        jd_text = ""
        jd_el = page.ele('css:[data-automation="jobAdDetails"]', timeout=6)
        if jd_el:
            jd_text = (jd_el.text or "").strip()

        salary_text = ""
        detail_el = page.ele('css:[data-automation="jobDetailsPage"]', timeout=3)
        if detail_el:
            m = SALARY_RE.search(detail_el.text or "")
            if m:
                salary_text = m.group(0).strip()

        if jd_text:
            return jd_text, salary_text

        if retry:
            logger.warning("JobsDB detail empty, retry once: %s", job_url)
            time.sleep(2)
            return fetch_job_detail(page, job_url, retry=False)
        return "", salary_text
    except Exception as e:
        if retry:
            logger.warning("JobsDB detail exc, retry once: %s", e)
            time.sleep(2)
            return fetch_job_detail(page, job_url, retry=False)
        logger.error("JobsDB detail failed: %s", e)
        return "", ""


def _wait_for_results(page, *, timeout: int = 20) -> bool:
    """Wait for Cloudflare to pass and job cards to render."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if "just a moment" in (page.title or "").lower():
            logger.info("JobsDB: Cloudflare challenge detected, waiting...")
            time.sleep(2)
            continue

        # JobsDB renders <article data-card-type="JobCard"> for each listing
        if page.ele('css:article[data-card-type="JobCard"]', timeout=1):
            return True
        time.sleep(1)
    return False


def _parse_rendered(page) -> list[dict]:
    """Parse job cards from the rendered page DOM."""
    from bs4 import BeautifulSoup
    html = page.html or ""
    soup = BeautifulSoup(html, "lxml")
    jobs: list[dict] = []

    job_cards = soup.select('article[data-card-type="JobCard"]')

    for card in job_cards:
        title_el = card.select_one('[data-automation="jobTitle"]')
        if not title_el:
            continue

        title = title_el.get_text(strip=True)
        href = title_el.get("href", "")
        if href and not href.startswith("http"):
            href = BASE_URL + href

        company_el = card.select_one('[data-automation="jobCompany"]')
        company = company_el.get_text(strip=True) if company_el else ""

        # Salary is not on the card for JobsDB - left empty
        salary = ""

        loc_el = card.select_one('[data-automation="jobLocation"], [data-automation="jobCardLocation"]')
        location = loc_el.get_text(strip=True) if loc_el else ""

        desc_el = card.select_one('[data-automation="jobShortDescription"]')
        description = desc_el.get_text(strip=True) if desc_el else ""

        # Use classification + sub-classification as skills/tags
        tags: list[str] = []
        for sel in ('[data-automation="jobSubClassification"]', '[data-automation="jobClassification"]'):
            el = card.select_one(sel)
            if el:
                txt = el.get_text(strip=True)
                if txt and txt not in tags:
                    tags.append(txt)

        date_el = card.select_one('[data-automation="jobListingDate"]')
        posted_date = date_el.get_text(strip=True) if date_el else ""

        if not title or not company:
            continue

        job = {
            "platform": "jobsdb",
            "job_id": f"jdb_{abs(hash(href)) % 10**9}" if href else f"jdb_{abs(hash(title + company)) % 10**9}",
            "title": title,
            "company": company,
            "location": location,
            "salary": salary,
            "job_type": _guess_jobsdb_type(title, tags),
            "description": description,
            "requirements": "",
            "url": href,
            "posted_date": posted_date,
            "skills": ",".join(tags[:5]),
            "source_url": href,
            "currency": "HKD",
        }
        jobs.append(job)

    return jobs


def _guess_jobsdb_type(title: str, tags: list[str]) -> str:
    text = (title + " " + " ".join(tags)).lower()
    if "intern" in text or "实习" in text:
        return "实习"
    if "graduate" in text or "trainee" in text:
        return "校招"
    if "contract" in text:
        return "合同"
    return "社招"
