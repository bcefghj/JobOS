"""Summarize all jobs' full_jd via LLM into structured fields.

For each job with full_jd, extracts:
  jd_summary, core_duties, hard_requirements, bonus_points, tech_stack
Stores results back into DB. Sequential calls; thinking disabled for speed.
"""
from __future__ import annotations

import json
import logging
import time

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("summarize_jd")

import db
from llm_client import chat_json

PROMPT_TMPL = """分析以下岗位JD，提取结构化信息，返回合法JSON。

字段定义：
- jd_summary: 一句话岗位摘要，不超过60字，说明这个岗位做什么
- core_duties: 核心职责数组，2-4条，每条不超过30字，描述日常工作内容
- hard_requirements: 硬性要求数组，3-6条，每条不超过20字，含学历/经验/必备技能
- bonus_points: 加分项数组，0-4条，每条不超过20字，无则返回空数组
- tech_stack: 技术栈关键词数组，如Python/PyTorch/LLM/C++等，从JD中提取，无则空数组

只返回合法JSON对象，不要markdown代码块，不要任何解释。

岗位标题: {title}
公司: {company}
薪资: {salary}
JD正文:
{full_jd}"""

FIELDS = ["jd_summary", "core_duties", "hard_requirements", "bonus_points", "tech_stack"]


def summarize_one(job: dict) -> dict:
    full_jd = (job.get("full_jd") or "").strip()
    if not full_jd:
        return {}
    prompt = PROMPT_TMPL.format(
        title=job.get("title", ""),
        company=job.get("company", ""),
        salary=job.get("salary", ""),
        full_jd=full_jd[:4000],  # cap to avoid token overflow
    )
    data = chat_json(prompt)
    result = {}
    for f in FIELDS:
        v = data.get(f)
        if isinstance(v, list):
            result[f] = " | ".join(str(x) for x in v if x)
        elif isinstance(v, str):
            result[f] = v.strip()
        else:
            result[f] = ""
    return result


def main():
    conn = db.get_conn()
    rows = conn.execute(
        "SELECT id, title, company, salary, full_jd, jd_summary FROM jobs "
        "WHERE full_jd IS NOT NULL AND TRIM(full_jd) != '' ORDER BY id"
    ).fetchall()
    conn.close()
    jobs = [dict(r) for r in rows]

    # Skip already-summarized
    pending = [j for j in jobs if not (j.get("jd_summary") or "").strip()]
    logger.info("Total jobs with full_jd: %d, pending summary: %d", len(jobs), len(pending))
    if not pending:
        logger.info("Nothing to do.")
        return

    conn = db.get_conn()
    success = 0
    failed = 0

    for i, job in enumerate(pending, 1):
        title = (job.get("title") or "")[:24]
        company = (job.get("company") or "")[:16]
        logger.info("[%d/%d] %s | %s", i, len(pending), company, title)
        try:
            summary = summarize_one(job)
            if not summary.get("jd_summary"):
                logger.warning("  empty summary, skip")
                failed += 1
                continue
            conn.execute(
                "UPDATE jobs SET jd_summary=?, core_duties=?, hard_requirements=?, "
                "bonus_points=?, tech_stack=? WHERE id=?",
                (
                    summary["jd_summary"],
                    summary["core_duties"],
                    summary["hard_requirements"],
                    summary["bonus_points"],
                    summary["tech_stack"],
                    job["id"],
                ),
            )
            conn.commit()
            success += 1
            logger.info("  ok: %s", summary["jd_summary"][:50])
        except Exception as e:
            failed += 1
            logger.error("  failed: %s", e)

    conn.close()
    logger.info("Done. success=%d failed=%d", success, failed)


if __name__ == "__main__":
    main()
