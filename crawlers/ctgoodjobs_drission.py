"""CTgoodjobs Hong Kong crawler using DrissionPage (real browser).

CTgoodjobs uses JavaScript-driven search (no visible form action, search input
has no name attribute). Pure requests can't trigger the search. DrissionPage
drives the browser like a human: open homepage, type keyword, click search,
parse rendered results.

Cookie persists across runs via data/.hk_browser_profile/ (shared with JobsDB).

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

BASE_URL = "https://jobs.ctgoodjobs.hk"
HOMEPAGE_URL = "https://www.ctgoodjobs.hk/"
USER_DATA_DIR = str(Path(__file__).parent.parent / "data" / ".hk_browser_profile")

SALARY_RE = re.compile(
    r"\$[\d,]+(?:\s*[–-]\s*\$?[\d,]+)?\s*per\s*(?:month|year|hour)|"
    r"HK\$[\d,]+(?:\s*-\s*HK\$?[\d,]+)?",
    re.IGNORECASE,
)

# CTgoodjobs detail page uses BEM-style class names. JD container is
# .jd__content (verified via DOM dump, ~5770 chars including Job No.,
# Employment Type, Responsibilities, Requirements, etc.).
# Ordered from most precise (innermost) to outermost.
JD_DETAIL_SELECTORS = (
    'div.jd__content',
    'div.jd__main',
    'div.jd__wrapper',
    'section.jd',
    '[class*="jd__content"]',
    '[class*="jd__main"]',
)

# 中英文都接受（与 requests 版一致）
CITY_MAP = {
    "香港": "", "Hong Kong": "", "HK": "",
    "中環": "central", "Central": "central",
    "金鐘": "admiralty", "Admiralty": "admiralty",
    "灣仔": "wan_chai", "Wan Chai": "wan_chai",
    "銅鑼灣": "causeway_bay", "Causeway Bay": "causeway_bay",
    "尖沙咀": "tsim_sha_tsui", "TST": "tsim_sha_tsui", "Tsim Sha Tsui": "tsim_sha_tsui",
    "觀塘": "kwun_tong", "Kwun Tong": "kwun_tong",
    "葵涌": "kwai_chung", "Kwai Chung": "kwai_chung",
    "沙田": "sha_tin", "Sha Tin": "sha_tin",
    "九龍灣": "kowloon_bay", "Kowloon Bay": "kowloon_bay",
}


def search_ctgoodjobs_drission(
    keyword: str = "AI",
    city: str = "香港",
    *,
    max_pages: int = 3,
    delay_range: tuple[float, float] = (3.0, 5.0),
    captcha_timeout: int = 120,
    fetch_jd: bool = True,
) -> list[dict]:
    """Search CTgoodjobs HK via real browser. Drives search input and parses DOM.

    CTgoodjobs uses an image CAPTCHA on first visit. The crawler waits up to
    `captcha_timeout` seconds for the user to solve it manually. Once solved,
    the cookie persists in data/.hk_browser_profile/ for subsequent runs.

    Returns normalized job dicts ready for db.insert_job().
    """
    try:
        from DrissionPage import ChromiumPage, ChromiumOptions
    except ImportError:
        logger.error("DrissionPage not installed. Run: pip install DrissionPage")
        return []

    all_jobs: list[dict] = []

    co = ChromiumOptions()
    co.set_user_data_path(USER_DATA_DIR)
    co.set_argument("--disable-blink-features=AutomationControlled")
    co.set_argument("--no-sandbox")

    try:
        page = ChromiumPage(co)
    except Exception as e:
        logger.error("Failed to launch Chrome for CTgoodjobs: %s", e)
        return []

    try:
        # Step 1: open search URL directly (jobs.ctgoodjobs.hk subdomain)
        search_url = f"{BASE_URL}/jobs?q={quote(keyword)}"
        logger.info("CTgoodjobs Drission: opening %s", search_url)
        page.get(search_url)
        time.sleep(3)

        # Step 2: if CAPTCHA shown, wait for user to solve it
        if _is_captcha_page(page):
            logger.warning("CTgoodjobs: CAPTCHA detected. Please solve it in the browser window.")
            print("\n" + "=" * 60)
            print("  CTgoodjobs 需要人机验证（图像验证码）")
            print("  请在弹出的浏览器窗口里完成验证")
            print(f"  等待最多 {captcha_timeout} 秒...")
            print("=" * 60 + "\n")
            if not _wait_captcha_solved(page, timeout=captcha_timeout):
                logger.error("CTgoodjobs: CAPTCHA not solved within %ds, aborting", captcha_timeout)
                return []

        # Step 3: parse current page, then paginate
        for pg in range(1, max_pages + 1):
            if not _wait_for_results(page):
                logger.warning("CTgoodjobs page %d: no results appeared", pg)
                break

            jobs_on_page = _parse_rendered(page)
            if not jobs_on_page:
                logger.info("CTgoodjobs page %d: 0 jobs parsed, stopping", pg)
                break

            all_jobs.extend(jobs_on_page)
            logger.info("CTgoodjobs Drission: page %d got %d jobs", pg, len(jobs_on_page))

            if pg < max_pages:
                if not _goto_next_page(page):
                    logger.info("CTgoodjobs: no more pages")
                    break
                time.sleep(random.uniform(*delay_range))

    except Exception as e:
        logger.error("CTgoodjobs Drission error: %s", e)
    finally:
        if fetch_jd and all_jobs:
            _fetch_all_jd(page, all_jobs)
        try:
            page.quit()
        except Exception:
            pass

    logger.info("CTgoodjobs Drission: total %d jobs for '%s' in %s", len(all_jobs), keyword, city)
    return all_jobs


def _fetch_all_jd(page, jobs: list[dict]) -> None:
    """Visit each job's detail page and fill full_jd + salary in-place."""
    total = len(jobs)
    logger.info("CTgoodjobs: fetching full JD for %d jobs...", total)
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
            logger.info("CTgoodjobs JD: %d/%d done", i, total)
        if i < total:
            time.sleep(random.uniform(3.0, 5.0))


def fetch_job_detail(page, job_url: str, *, retry: bool = True, captcha_timeout: int = 120) -> tuple[str, str]:
    """Visit a CTgoodjobs job detail page, return (full_jd, salary).

    JD container selector is .jd__content (BEM-style, verified via DOM dump).
    If CAPTCHA triggers mid-batch, waits up to captcha_timeout seconds for the
    user to solve it manually, then retries. Returns ("", "") on failure.
    """
    try:
        page.get(job_url)
        time.sleep(random.uniform(1.5, 2.5))

        # If CAPTCHA shown, wait for user to solve it, then re-fetch the page.
        if _is_captcha_page(page):
            logger.warning("CTgoodjobs detail CAPTCHA, waiting up to %ds for user to solve: %s", captcha_timeout, job_url)
            print("\n" + "=" * 60)
            print("  CTgoodjobs 详情页触发图形验证码")
            print("  请在浏览器窗口里完成验证")
            print(f"  等待最多 {captcha_timeout} 秒...")
            print("=" * 60 + "\n")
            deadline = time.time() + captcha_timeout
            while time.time() < deadline:
                if not _is_captcha_page(page):
                    logger.info("CTgoodjobs CAPTCHA cleared, retrying detail page")
                    time.sleep(2)
                    page.get(job_url)
                    time.sleep(random.uniform(1.5, 2.5))
                    break
                time.sleep(2)
            else:
                logger.error("CTgoodjobs CAPTCHA not solved in %ds, skipping: %s", captcha_timeout, job_url)
                return "", ""

        from bs4 import BeautifulSoup
        html = page.html or ""
        soup = BeautifulSoup(html, "lxml")
        for s in soup(['script', 'style', 'noscript']):
            s.decompose()

        jd_text = ""
        for sel in JD_DETAIL_SELECTORS:
            el = soup.select_one(sel)
            if el:
                t = el.get_text(" ", strip=True)
                if t:
                    jd_text = t
                    break

        salary_text = ""
        m = SALARY_RE.search(soup.get_text(" ", strip=True))
        if m:
            salary_text = m.group(0).strip()

        if jd_text and len(jd_text) > 100:
            return jd_text, salary_text

        if retry:
            logger.warning("CTgoodjobs detail empty, retry once: %s", job_url)
            time.sleep(2)
            return fetch_job_detail(page, job_url, retry=False)
        return "", salary_text
    except Exception as e:
        if retry:
            logger.warning("CTgoodjobs detail exc, retry once: %s", e)
            time.sleep(2)
            return fetch_job_detail(page, job_url, retry=False)
        logger.error("CTgoodjobs detail failed: %s", e)
        return "", ""


def _is_captcha_page(page) -> bool:
    """Detect CTgoodjobs human verification page."""
    title = (page.title or "").lower()
    return "verification" in title or "just a moment" in title


def _wait_captcha_solved(page, *, timeout: int) -> bool:
    """Wait for user to solve CAPTCHA. Returns True once cleared."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _is_captcha_page(page):
            return True
        time.sleep(2)
    return False


def _wait_for_results(page, *, timeout: int = 20) -> bool:
    """Wait for job cards to render on the page after CAPTCHA is cleared."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        # If still on verification page, keep waiting
        if _is_captcha_page(page):
            time.sleep(1)
            continue
        # Look for any card-like content
        for sel in (
            '.job-card', '.job-item', '.job-list-item',
            'div[class*="JobCard"]', 'tr[class*="job"]',
            '.positionName', '.PositionTitle',
            '[class*="position"]', '[class*="job-row"]',
            'article', '[data-card]', '[data-testid*="job"]',
            'a[href*="/job/"]', 'a[href*="jobdetail"]', 'a[href*="job-detail"]',
        ):
            if page.ele(f"css:{sel}", timeout=1):
                return True
        time.sleep(1)
    return False


def _parse_rendered(page) -> list[dict]:
    """Parse job cards from the rendered page DOM.

    Note: CTgoodjobs DOM structure is not yet verified end-to-end (CAPTCHA
    blocks automated inspection). This function uses broad fallback selectors.
    If 0 jobs are returned, check the page structure manually and update
    selectors here.
    """
    from bs4 import BeautifulSoup
    html = page.html or ""
    soup = BeautifulSoup(html, "lxml")
    jobs: list[dict] = []

    # Try multiple card selectors - CTgoodjobs DOM is uncertain
    job_cards = soup.select(
        '.job-card, .job-item, .job-list-item, '
        'div[class*="JobCard"], div[class*="job-row"], '
        'tr[class*="job"], article[class*="job"]'
    )

    # Fallback: if no cards found, try treating each link to a job detail as a card
    if not job_cards:
        logger.warning("CTgoodjobs: no job cards matched, trying link-based fallback")
        job_links = soup.select('a[href*="/job/"], a[href*="jobdetail"], a[href*="job-detail"]')
        for link in job_links:
            href = link.get("href", "")
            title = link.get_text(strip=True)
            if not title or not href:
                continue
            if href and not href.startswith("http"):
                href = BASE_URL + href
            job = {
                "platform": "ctgoodjobs",
                "job_id": f"ctg_{abs(hash(href)) % 10**9}",
                "title": title,
                "company": "",
                "location": "",
                "salary": "",
                "job_type": _guess_ctgoodjobs_type(title, []),
                "description": "",
                "requirements": "",
                "url": href,
                "posted_date": "",
                "skills": "",
                "source_url": href,
                "currency": "HKD",
            }
            jobs.append(job)
        return jobs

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
        location = loc_el.get_text(strip=True) if loc_el else ""

        desc_el = card.select_one(
            '.desc, .description, [class*="desc"], [class*="description"]'
        )
        description = desc_el.get_text(strip=True) if desc_el else ""

        tags = card.select('.tag span, .label span, [class*="tag"]')
        tag_texts = [t.get_text(strip=True) for t in tags if t.get_text(strip=True)]

        if not title or not company:
            # Still keep the job if we have a title (fallback for incomplete cards)
            if not title:
                continue
            if not company:
                company = ""

        job = {
            "platform": "ctgoodjobs",
            "job_id": f"ctg_{abs(hash(href)) % 10**9}" if href else f"ctg_{abs(hash(title + company)) % 10**9}",
            "title": title,
            "company": company,
            "location": location,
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


def _goto_next_page(page) -> bool:
    """Click the 'next page' button if available."""
    next_btn = page.ele(
        'css:a[class*="next"], li[class*="next"] a, '
        'a[rel="next"], a:contains("下一頁"), a:contains("Next")',
        timeout=3,
    )
    if not next_btn:
        return False
    try:
        next_btn.click()
        time.sleep(3)
        return True
    except Exception as e:
        logger.warning("CTgoodjobs: failed to click next page: %s", e)
        return False


def _guess_ctgoodjobs_type(title: str, tags: list[str]) -> str:
    text = (title + " " + " ".join(tags)).lower()
    if "intern" in text or "实习" in text:
        return "实习"
    if "graduate" in text or "trainee" in text:
        return "校招"
    if "contract" in text:
        return "合同"
    return "社招"
