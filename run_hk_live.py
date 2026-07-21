"""
JobOS - 香港岗位实时采集（JobsDB + CTgoodjobs，DrissionPage 真实浏览器方案）
流程: 弹出浏览器 -> 渲染 JS / 绕 Cloudflare -> 解析 DOM -> 去重 -> 存库 -> 导出 Excel

首次运行会打开 Chrome，如遇 Cloudflare 验证页请手动通过（之后 Cookie 会保存在
data/.hk_browser_profile/，下次免验证）。

用法:
  python run_hk_live.py                    # 默认: 香港 AI
  python run_hk_live.py 香港 "Data Scientist"   # 自定义关键词
  python run_hk_live.py 中環 "Python" 5    # 中環 Python 爬5页
"""
import sys
import os
import logging
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
os.chdir(Path(__file__).parent)

# Show crawler progress (JD fetch logs, page counts, etc.)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

from rich.console import Console
from rich.table import Table
from rich.panel import Panel

console = Console()

CITY    = sys.argv[1] if len(sys.argv) > 1 else "香港"
KEYWORD = sys.argv[2] if len(sys.argv) > 2 else "AI"
MAX_PAGES = int(sys.argv[3]) if len(sys.argv) > 3 else 3


def main():
    console.print(Panel(
        f"[bold]JobOS - {CITY} {KEYWORD} 香港岗位实时采集[/]\n"
        "JobsDB + CTgoodjobs（DrissionPage 真实浏览器方案）\n"
        "首次运行需通过 Cloudflare 验证，之后 Cookie 会自动保存",
        border_style="cyan"
    ))

    all_jobs: list[dict] = []

    # --- JobsDB (DrissionPage) ---
    console.print("\n[bold]Step 1/2: 采集 JobsDB（DrissionPage）...[/]")
    try:
        from crawlers.jobsdb_drission import search_jobsdb_drission
        jobs = search_jobsdb_drission(KEYWORD, CITY, max_pages=MAX_PAGES)
        console.print(f"  [green]JobsDB: {len(jobs)} 个岗位[/]")
        all_jobs.extend(jobs)
    except Exception as e:
        console.print(f"  [red]JobsDB 失败: {e}[/]")

    # --- CTgoodjobs (DrissionPage) ---
    console.print("\n[bold]Step 2/2: 采集 CTgoodjobs（DrissionPage）...[/]")
    try:
        from crawlers.ctgoodjobs_drission import search_ctgoodjobs_drission
        jobs = search_ctgoodjobs_drission(KEYWORD, CITY, max_pages=MAX_PAGES)
        console.print(f"  [green]CTgoodjobs: {len(jobs)} 个岗位[/]")
        all_jobs.extend(jobs)
    except Exception as e:
        console.print(f"  [red]CTgoodjobs 失败: {e}[/]")

    if not all_jobs:
        console.print("[yellow]没有采集到岗位（可能 Cloudflare 验证未通过或选择器需要调整）[/]")
        return

    # --- 去重 ---
    seen = set()
    unique = []
    for j in all_jobs:
        key = f"{j.get('company','').lower()}|{j.get('title','').lower()}"
        if key not in seen:
            seen.add(key)
            unique.append(j)
    console.print(f"\n[bold]去重: {len(all_jobs)} -> {len(unique)} 个岗位[/]")

    # --- 存数据库 ---
    import db
    inserted = 0
    updated_jd = 0
    for j in unique:
        db.insert_job(**{k: j.get(k, "") for k in [
            "platform","title","company","job_id","location","salary",
            "job_type","description","requirements","url","posted_date",
            "skills","degree","experience","company_size","company_industry",
            "company_stage","welfare","hr_name","hr_title","chat_url",
            "full_jd","source_url","currency",
        ]})
        # insert_job uses INSERT OR IGNORE - if the job already existed, full_jd
        # was not written. update_job_jd backfills it (and salary if non-empty).
        if j.get("full_jd"):
            if db.update_job_jd(j["platform"], j["job_id"], j["full_jd"], j.get("salary", "")):
                updated_jd += 1
    console.print(f"  [green]入库 {len(unique)} 条 (full_jd 回填 {updated_jd} 条)[/]")

    # --- 打印表格 ---
    table = Table(title=f"{CITY} {KEYWORD} 香港采集结果 ({len(unique)}个)", show_lines=True)
    table.add_column("#", width=4, style="dim")
    table.add_column("平台", width=12)
    table.add_column("公司", style="bold")
    table.add_column("岗位")
    table.add_column("薪资")
    table.add_column("地点")
    for i, j in enumerate(unique, 1):
        table.add_row(str(i), j["platform"], j["company"], j["title"],
                      j.get("salary",""), j.get("location",""))
    console.print(table)

    # --- 导出 Excel ---
    from export.excel import export_excel
    from datetime import datetime
    ts = datetime.now().strftime("%Y%m%d_%H%M")
    out_path = Path(f"data/outputs/HK_{KEYWORD}_jobs_{ts}.xlsx")
    path = export_excel(unique, str(out_path))
    console.print(f"\n[bold green]✓ Excel 已导出: {path}[/]")

    try:
        os.system(f"open '{path}'")
        console.print("[dim]已自动打开 Excel 文件[/]")
    except Exception:
        pass


if __name__ == "__main__":
    main()
