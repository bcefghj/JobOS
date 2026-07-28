"""JobsDB Hong Kong crawler using requests + HTML parsing.

JobsDB is the largest job portal in Hong Kong (owned by SEEK).
Uses Cloudflare, so we need a real-browser UA and en-HK Accept-Language.
Falls back to empty list on failure (no curated fallback for HK).
"""

from __future__ import annotations

import time
import random
import logging
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

BASE_URL = "https://www.jobsdb.com/hk"
SEARCH_URL = f"{BASE_URL}/jobs"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-HK,en;q=0.9,zh-HK;q=0.8,zh;q=0.7",
    "Referer": BASE_URL,
    "Connection": "keep-alive",
}

# 中英文都接受
CITY_MAP = {
    "香港": "",
    "Hong Kong": "",
    "HK": "",
    "中環": "Central",
    "Central": "Central",
    "金鐘": "Admiralty",
    "Admiralty": "Admiralty",
    "灣仔": "Wan Chai",
    "Wan Chai": "Wan Chai",
    "銅鑼灣": "Causeway Bay",
    "Causeway Bay": "Causeway Bay",
    "尖沙咀": "Tsim Sha Tsui",
    "TST": "Tsim Sha Tsui",
    "Tsim Sha Tsui": "Tsim Sha Tsui",
    "觀塘": "Kwun Tong",
    "Kwun Tong": "Kwun Tong",
    "葵涌": "Kwai Chung",
    "Kwai Chung": "Kwai Chung",
    "沙田": "Sha Tin",
    "Sha Tin": "Sha Tin",
    "九龍灣": "Kowloon Bay",
    "Kowloon Bay": "Kowloon Bay",
}


def search_jobsdb(
    keyword: str = "AI",
    city: str = "香港",
    *,
    max_pages: int = 3,
) -> list[dict]:
    """Search JobsDB HK for job listings.

    Returns normalized job dicts ready for db.insert_job().
    """
    all_jobs: list[dict] = []
    session = requests.Session()
    session.headers.update(HEADERS)

    location = CITY_MAP.get(city, city)

    for page in range(1, max_pages + 1):
        try:
            jobs_on_page = _fetch_jobsdb_page(session, keyword, location, page)
            if not jobs_on_page:
                break
            all_jobs.extend(jobs_on_page)
            logger.info("JobsDB page %d: got %d jobs", page, len(jobs_on_page))
            time.sleep(random.uniform(2.5, 4.5))
        except Exception as e:
            logger.error("JobsDB page %d error: %s", page, e)
            break

    logger.info("JobsDB: total %d jobs for '%s' in %s", len(all_jobs), keyword, city)
    return all_jobs


def _fetch_jobsdb_page(
    session: requests.Session,
    keyword: str,
    location: str,
    page: int,
) -> list[dict]:
    """Fetch a single page from JobsDB search."""
    params = {"keywords": keyword, "page": str(page)}
    if location:
        params["location"] = location

    try:
        resp = session.get(SEARCH_URL, params=params, timeout=15)
    except requests.RequestException as e:
        logger.warning("JobsDB request failed: %s", e)
        return []

    if resp.status_code != 200:
        logger.warning("JobsDB HTTP %d", resp.status_code)
        return []

    if resp.encoding and resp.encoding.lower() not in ("utf-8", "utf8"):
        resp.encoding = "utf-8"

    return _parse_jobsdb_html(resp.text, location or "Hong Kong")


def _parse_jobsdb_html(html: str, location: str) -> list[dict]:
    """Parse job listings from JobsDB search HTML."""
    soup = BeautifulSoup(html, "lxml")
    jobs = []

    # JobsDB uses multiple card variants across redesigns
    job_cards = soup.select(
        '[data-automation="jobListingCard"], '
        '[data-automation="job-card"], '
        'article[class*="job-card"], '
        'div[class*="JobCard"], '
        'div[class*="job-card"]'
    )

    for card in job_cards:
        title_el = card.select_one(
            'a[data-automation="jobTitle"], '
            '[data-automation="job-title"], '
            'a[href*="/job/"], '
            'h1, h2, h3, [class*="title"]'
        )
        if not title_el:
            continue

        title = title_el.get_text(strip=True)
        href = title_el.get("href", "") if title_el.name == "a" else ""
        if not href:
            link_el = card.select_one('a[href*="/job/"]')
            href = link_el.get("href", "") if link_el else ""
        if href and not href.startswith("http"):
            href = BASE_URL + href

        company_el = card.select_one(
            'a[data-automation="jobCompany"], '
            '[data-automation="company-name"], '
            '[class*="company"], '
            '[class*="Company"]'
        )
        company = company_el.get_text(strip=True) if company_el else ""

        salary_el = card.select_one(
            '[data-automation="jobSalary"], '
            '[class*="salary"], '
            '[class*="Salary"]'
        )
        salary = salary_el.get_text(strip=True) if salary_el else ""

        loc_el = card.select_one(
            '[data-automation="jobLocation"], '
            '[class*="location"], '
            '[class*="Location"]'
        )
        job_location = loc_el.get_text(strip=True) if loc_el else location

        desc_el = card.select_one(
            '[data-automation="jobDescription"], '
            '[class*="description"], '
            '[class*="Description"]'
        )
        description = desc_el.get_text(strip=True) if desc_el else ""

        tags = card.select('[data-automation="jobLabel"] span, [class*="tag"] span')
        tag_texts = [t.get_text(strip=True) for t in tags if t.get_text(strip=True)]

        if not title or not company:
            continue

        job = {
            "platform": "jobsdb",
            "job_id": f"jdb_{abs(hash(href)) % 10**9}" if href else f"jdb_{abs(hash(title + company)) % 10**9}",
            "title": title,
            "company": company,
            "location": job_location,
            "salary": salary,
            "job_type": _guess_jobsdb_type(title, tag_texts),
            "description": description,
            "requirements": "",
            "url": href,
            "posted_date": "",
            "skills": ",".join(tag_texts[:5]),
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
