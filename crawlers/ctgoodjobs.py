"""CTgoodjobs Hong Kong crawler using requests + HTML parsing.

CTgoodjobs (ctgoodjobs.hk) is a traditional Hong Kong job portal.
Anti-scraping is light. Uses classic ASP-style URLs with HTML output.
Encoding may be utf-8 or big5, so we use apparent_encoding as fallback.
"""

from __future__ import annotations

import time
import random
import logging
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

BASE_URL = "https://www2.ctgoodjobs.hk"
SEARCH_URL = f"{BASE_URL}/ctjob/listing/listing.asp"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-HK,zh;q=0.9,en-HK;q=0.8,en;q=0.7",
    "Referer": BASE_URL,
    "Connection": "keep-alive",
}

# 中英文都接受（与 JobsDB 一致）
CITY_MAP = {
    "香港": "",
    "Hong Kong": "",
    "HK": "",
    "中環": "central",
    "Central": "central",
    "金鐘": "admiralty",
    "Admiralty": "admiralty",
    "灣仔": "wan_chai",
    "Wan Chai": "wan_chai",
    "銅鑼灣": "causeway_bay",
    "Causeway Bay": "causeway_bay",
    "尖沙咀": "tsim_sha_tsui",
    "TST": "tsim_sha_tsui",
    "Tsim Sha Tsui": "tsim_sha_tsui",
    "觀塘": "kwun_tong",
    "Kwun Tong": "kwun_tong",
    "葵涌": "kwai_chung",
    "Kwai Chung": "kwai_chung",
    "沙田": "sha_tin",
    "Sha Tin": "sha_tin",
    "九龍灣": "kowloon_bay",
    "Kowloon Bay": "kowloon_bay",
}


def search_ctgoodjobs(
    keyword: str = "AI",
    city: str = "香港",
    *,
    max_pages: int = 3,
) -> list[dict]:
    """Search CTgoodjobs HK for job listings.

    Returns normalized job dicts ready for db.insert_job().
    """
    all_jobs: list[dict] = []
    session = requests.Session()
    session.headers.update(HEADERS)

    location = CITY_MAP.get(city, city)

    for page in range(1, max_pages + 1):
        try:
            jobs_on_page = _fetch_ctgoodjobs_page(session, keyword, location, page)
            if not jobs_on_page:
                break
            all_jobs.extend(jobs_on_page)
            logger.info("CTgoodjobs page %d: got %d jobs", page, len(jobs_on_page))
            time.sleep(random.uniform(2.0, 3.5))
        except Exception as e:
            logger.error("CTgoodjobs page %d error: %s", page, e)
            break

    logger.info("CTgoodjobs: total %d jobs for '%s' in %s", len(all_jobs), keyword, city)
    return all_jobs


def _fetch_ctgoodjobs_page(
    session: requests.Session,
    keyword: str,
    location: str,
    page: int,
) -> list[dict]:
    """Fetch a single page from CTgoodjobs search."""
    params = {
        "keyword": keyword,
        "page": str(page),
    }
    if location:
        params["district"] = location

    try:
        resp = session.get(SEARCH_URL, params=params, timeout=15)
    except requests.RequestException as e:
        logger.warning("CTgoodjobs request failed: %s", e)
        return []

    if resp.status_code != 200:
        logger.warning("CTgoodjobs HTTP %d", resp.status_code)
        return []

    # Traditional HK sites may use big5 or utf-8; let bs4 detect
    if not resp.encoding or resp.encoding.lower() not in ("utf-8", "utf8"):
        resp.encoding = resp.apparent_encoding or "utf-8"

    return _parse_ctgoodjobs_html(resp.text, location or "Hong Kong")


def _parse_ctgoodjobs_html(html: str, location: str) -> list[dict]:
    """Parse job listings from CTgoodjobs search HTML."""
    soup = BeautifulSoup(html, "lxml")
    jobs = []

    # CTgoodjobs uses classic table-based + div-based layouts
    job_cards = soup.select(
        '.job-card, .job-item, .job-list-item, '
        'div[class*="JobCard"], div[class*="job-row"], '
        'tr[class*="job"]'
    )

    for card in job_cards:
        title_el = card.select_one(
            'a[href*="/job/"], a[href*="jobdetail"], '
            '.job-title, .title, h3 a, h4 a'
        )
        if not title_el:
            continue

        title = title_el.get_text(strip=True)
        href = title_el.get("href", "")
        if href and not href.startswith("http"):
            href = BASE_URL + href

        company_el = card.select_one(
            '.company-name, .company, [class*="company"], a[href*="/company/"]'
        )
        company = company_el.get_text(strip=True) if company_el else ""

        salary_el = card.select_one(
            '.salary, [class*="salary"], [class*="Salary"]'
        )
        salary = salary_el.get_text(strip=True) if salary_el else ""

        loc_el = card.select_one(
            '.location, [class*="location"], [class*="Location"], [class*="district"]'
        )
        job_location = loc_el.get_text(strip=True) if loc_el else location

        desc_el = card.select_one(
            '.desc, .description, [class*="desc"], [class*="description"]'
        )
        description = desc_el.get_text(strip=True) if desc_el else ""

        tags = card.select('.tag span, .label span, [class*="tag"]')
        tag_texts = [t.get_text(strip=True) for t in tags if t.get_text(strip=True)]

        if not title or not company:
            continue

        job = {
            "platform": "ctgoodjobs",
            "job_id": f"ctg_{abs(hash(href)) % 10**9}" if href else f"ctg_{abs(hash(title + company)) % 10**9}",
            "title": title,
            "company": company,
            "location": job_location,
            "salary": salary,
            "job_type": _guess_ctgoodjobs_type(title, tag_texts),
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


def _guess_ctgoodjobs_type(title: str, tags: list[str]) -> str:
    text = (title + " " + " ".join(tags)).lower()
    if "intern" in text or "实习" in text:
        return "实习"
    if "graduate" in text or "trainee" in text:
        return "校招"
    if "contract" in text:
        return "合同"
    return "社招"
