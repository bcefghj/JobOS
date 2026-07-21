"""Crawl Guangdong jobs for ML and LLM keywords via Boss直聘 DrissionPage.

Opens Chrome once, ensures login (QR scan), then loops over cities×keywords.
"""
from __future__ import annotations

import json
import logging
import random
import time
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("crawl_guangdong")

import db
from crawlers.boss_drission import CITY_CODES, USER_DATA_DIR, _check_login, _ensure_login

CITIES = ["广州", "深圳", "东莞", "佛山", "珠海"]
KEYWORDS = ["机器学习算法工程师", "LLM应用工程师"]
MAX_PAGES = 2


def main():
    from DrissionPage import ChromiumPage, ChromiumOptions

    co = ChromiumOptions()
    co.set_user_data_path(USER_DATA_DIR)
    co.set_argument("--disable-blink-features=AutomationControlled")
    co.set_argument("--no-sandbox")

    page = ChromiumPage(co)
    logger.info("Browser launched, ensuring login (scan QR if needed)...")

    if not _ensure_login(page, login_timeout=180):
        logger.error("Login failed or timed out. Aborting.")
        page.quit()
        return

    logger.info("Login OK. Starting crawl loop.")
    all_jobs: list[dict] = []

    for keyword in KEYWORDS:
        for city in CITIES:
            city_code = CITY_CODES.get(city, "101280100")
            url = f"https://www.zhipin.com/web/geek/job?query={keyword}&city={city_code}"
            logger.info(">>> keyword=%s city=%s", keyword, city)

            for pg in range(1, MAX_PAGES + 1):
                try:
                    page.listen.start("wapi/zpgeek/search/joblist")
                    target = url if pg == 1 else f"{url}&page={pg}"
                    page.get(target)

                    try:
                        packet = page.listen.wait(timeout=20)
                    except Exception:
                        logger.warning("  page %d: no API response captured", pg)
                        break

                    page.listen.stop()

                    if not packet or not packet.response or not packet.response.body:
                        logger.warning("  page %d: empty response", pg)
                        break

                    body = packet.response.body
                    if isinstance(body, str):
                        body = json.loads(body)

                    if body.get("code") != 0:
                        logger.warning("  page %d: API error code %s", pg, body.get("code"))
                        break

                    job_list = body.get("zpData", {}).get("jobList", [])
                    if not job_list:
                        logger.info("  page %d: no jobs on page, stopping", pg)
                        break

                    for j in job_list:
                        encrypt_boss_id = j.get("encryptBossId", "")
                        security_id = j.get("securityId", "")
                        chat_url = ""
                        if encrypt_boss_id and security_id:
                            chat_url = f"https://www.zhipin.com/web/geek/chat?id={encrypt_boss_id}&securityId={security_id}"

                        job = {
                            "platform": "boss",
                            "job_id": j.get("encryptJobId", ""),
                            "title": j.get("jobName", ""),
                            "company": j.get("brandName", ""),
                            "location": f"{j.get('cityName', '')} {j.get('areaDistrict', '')} {j.get('businessDistrict', '')}".strip(),
                            "salary": j.get("salaryDesc", ""),
                            "job_type": "实习" if "实习" in " ".join(j.get("jobLabels", [])) else "社招",
                            "description": j.get("jobName", ""),
                            "requirements": "",
                            "url": f"https://www.zhipin.com/job_detail/{j.get('encryptJobId', '')}.html",
                            "posted_date": str(j.get("lastModifyTime", "")),
                            "skills": ",".join(j.get("skills", [])),
                            "degree": j.get("jobDegree", ""),
                            "experience": j.get("jobExperience", ""),
                            "company_size": j.get("brandScaleName", ""),
                            "company_industry": j.get("brandIndustry", ""),
                            "company_stage": j.get("brandStageName", ""),
                            "welfare": ",".join(j.get("welfareList", [])),
                            "hr_name": j.get("bossName", ""),
                            "hr_title": j.get("bossTitle", ""),
                            "chat_url": chat_url,
                            "full_jd": "",
                            "source_url": f"https://www.zhipin.com/job_detail/{j.get('encryptJobId', '')}.html",
                            "_keyword": keyword,
                            "_city": city,
                        }
                        all_jobs.append(job)

                    logger.info("  page %d: got %d jobs", pg, len(job_list))

                    if not body.get("zpData", {}).get("hasMore", False):
                        break

                    time.sleep(random.uniform(3.0, 5.0))
                except Exception as e:
                    logger.error("  page %d error: %s", pg, e)
                    break

            time.sleep(random.uniform(2.0, 4.0))

    try:
        page.quit()
    except Exception:
        pass

    logger.info("Crawl done. Total raw jobs: %d", len(all_jobs))

    # Dedupe by job_id
    seen: set[str] = set()
    unique: list[dict] = []
    for j in all_jobs:
        jid = j.get("job_id", "")
        if jid and jid in seen:
            continue
        if jid:
            seen.add(jid)
        unique.append(j)

    logger.info("After dedup: %d jobs", len(unique))

    # Store in DB
    db.init_db()
    stored = 0
    for job in unique:
        row_id = db.insert_job(
            platform=job.get("platform", "boss"),
            title=job.get("title", ""),
            company=job.get("company", ""),
            job_id=job.get("job_id", ""),
            location=job.get("location", ""),
            salary=job.get("salary", ""),
            job_type=job.get("job_type", ""),
            description=job.get("description", ""),
            requirements=job.get("requirements", ""),
            url=job.get("url", ""),
            posted_date=job.get("posted_date", ""),
            skills=job.get("skills", ""),
            degree=job.get("degree", ""),
            experience=job.get("experience", ""),
            company_size=job.get("company_size", ""),
            company_industry=job.get("company_industry", ""),
            company_stage=job.get("company_stage", ""),
            welfare=job.get("welfare", ""),
            hr_name=job.get("hr_name", ""),
            hr_title=job.get("hr_title", ""),
            chat_url=job.get("chat_url", ""),
            full_jd=job.get("full_jd", ""),
            deadline=job.get("deadline", ""),
            source_url=job.get("source_url", ""),
        )
        if row_id:
            stored += 1

    logger.info("Stored %d jobs in DB", stored)

    # Save raw JSON for inspection
    out = Path("data/outputs/guangdong_ml_llm_jobs.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(unique, f, ensure_ascii=False, indent=2)
    logger.info("Raw JSON saved to %s", out)

    # Print summary by city×keyword
    from collections import Counter
    by_combo = Counter((j["_keyword"], j["_city"]) for j in unique)
    print("\n=== Summary ===")
    for (kw, city), n in by_combo.items():
        print(f"  {kw} | {city}: {n}")
    print(f"Total: {len(unique)} jobs, stored {stored}")


if __name__ == "__main__":
    main()
