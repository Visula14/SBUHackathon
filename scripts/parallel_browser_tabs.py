#!/usr/bin/env python3
"""
Parallel browser-tab scraper runner

Opens a single Firefox persistent context (so you log in once), creates multiple tabs
and assigns each tab a subset of listing pages. Each tab scrapes its assigned pages and
writes a per-worker CSV part. When all workers finish, the parts are merged into a single
CSV file.

Usage (example):
    python scripts/parallel_browser_tabs.py --start-page 1 --end-page 2286 --tabs 20 --out classie_evaluations.csv --profile .pw_parallel

Requirements: playwright installed and Firefox installed via `playwright install firefox`.
"""
import argparse
import asyncio
import csv
import os
import time
import json
from typing import List
from urllib.parse import urljoin
import re
import sys
from pathlib import Path

# Ensure repo root is on sys.path so we can import classie_scraper when running from scripts/
ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from bs4 import BeautifulSoup

# Import the scraper helpers
from classie_scraper import ClassieEvalsScraper, BASE_URL

try:
    from playwright.async_api import async_playwright
except Exception:
    print("Please install Playwright to use this script: pip install playwright")
    raise


HEADER = [
    "Course Code", "Course Prefix", "Course Number", "Course Section", "Season", "Year",
    "Course Name", "Instructor", "URL", "Page", "Link Index", "Total Students",
    "Grade A", "Grade A-", "Grade B+", "Grade B", "Grade B-",
    "Grade C+", "Grade C", "Grade C-", "Grade D", "Grade F",
    "Overall Mean", "Overall StdDev", "Overall Responses",
    "StudyHours Mean", "StudyHours StdDev", "StudyHours Responses",
    "Attendance Mean", "Attendance StdDev", "Attendance Responses",
    "Valuable Comments", "Improvement Comments"
]


async def worker_loop(page, assigned_pages: List[int], out_path: str, worker_id: int, scraper: ClassieEvalsScraper, fast: bool = False):
    """Run scraping on a single Playwright Page for the assigned listing pages."""
    # Ensure directory exists for out_path
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    write_header = not os.path.exists(out_path)
    fh = open(out_path, mode="a", newline="", encoding="utf-8")
    writer = csv.writer(fh)
    if write_header:
        writer.writerow(HEADER)

    for pnum in assigned_pages:
        listing_url = f"{BASE_URL}?currentTerm=ALL&page={pnum}"
        try:
            await page.goto(listing_url)
            # fast mode: wait for load only and shorter sleeps; otherwise wait for network idle
            if fast:
                await page.wait_for_load_state("load")
                await asyncio.sleep(0.05)
            else:
                await page.wait_for_load_state("networkidle")
                await asyncio.sleep(0.2)
        except Exception as e:
            print(f"[worker {worker_id}] Failed to load listing {listing_url}: {e}")
            continue

        anchors = await page.query_selector_all('a[href*="/Section/details/"]')
        links = []  # list of (full_url, anchor_text)
        for a in anchors:
            try:
                href = await a.get_attribute("href") or ""
                text = (await a.inner_text()) or ""
                full = href if href.startswith("http") else urljoin(BASE_URL, href)
                if full and all(full != u for u, _ in links):
                    links.append((full, text.strip()))
            except Exception:
                continue

        print(f"[worker {worker_id}] Page {pnum}: found {len(links)} links")

        # If we find zero links, assume session expired / logged out. Save checkpoint and exit
        if len(links) == 0:
            ck = {
                "checkpoint": {
                    "page": pnum,
                    "worker": worker_id,
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "reason": "zero_links_detected"
                }
            }
            try:
                with open("scrape_progress.json", "w", encoding="utf-8") as fh:
                    import json

                    json.dump(ck, fh, indent=2)
                print(f"[worker {worker_id}] Zero links detected on page {pnum}. Wrote checkpoint to scrape_progress.json and exiting.")
            except Exception as e:
                print(f"[worker {worker_id}] Failed to write checkpoint: {e}")
            # Exit the process so user can re-authenticate and then resume
            raise SystemExit(2)

        for idx, (link, anchor_text) in enumerate(links):
            try:
                await page.goto(link)
                if fast:
                    await page.wait_for_load_state("load")
                    await asyncio.sleep(0.03)
                    # inner_html on body is typically smaller than full content()
                    try:
                        html = await page.locator("body").inner_html()
                    except Exception:
                        html = await page.content()
                else:
                    await page.wait_for_load_state("networkidle")
                    await asyncio.sleep(0.15)
                    html = await page.content()
                soup = BeautifulSoup(html, "lxml")

                out = {
                    "url": link,
                    "course_code": None,
                    "course_prefix": None,
                    "course_number": None,
                    "course_section": None,
                    "season": None,
                    "year": None,
                    "course_name": None,
                    "total_students": None,
                    "grades": {},
                    "evaluations": {},
                    "valuable_comments": [],
                    "improvement_comments": [],
                    "num_valuable_comments": 0,
                    "num_improvement_comments": 0,
                }

                # Try URL-based extraction for prefix/number/section
                try:
                    from urllib.parse import urlparse
                    p = urlparse(link)
                    parts = [seg for seg in p.path.split("/") if seg]
                    if "Section" in parts and "details" in parts:
                        i = parts.index("details")
                        if len(parts) > i + 3:
                            prefix = parts[i + 1]
                            number = parts[i + 2]
                            section = parts[i + 3]
                            out["course_prefix"] = prefix.upper()
                            out["course_number"] = number
                            out["course_section"] = section
                            out["course_code"] = f"{prefix.upper()}{number}"
                except Exception:
                    pass

                h2 = soup.find("h2")
                h3 = soup.find("h3")
                h1 = soup.find("h1")
                if h2:
                    out["course_name"] = h2.get_text(strip=True)
                if h3:
                    out["instructor"] = h3.get_text(strip=True)
                # Prefer to extract season/year from the listing anchor text when available
                if anchor_text:
                    msy = re.search(r"\((Spring|Summer|Fall|Winter)\s+(\d{4})\)", anchor_text, re.IGNORECASE)
                    if msy:
                        out["season"] = msy.group(1).title()
                        out["year"] = msy.group(2)
                # fallback: check H1 on detail page
                elif h1:
                    title_text = h1.get_text(" ", strip=True)
                    sy = re.search(r"\b(Spring|Summer|Fall|Winter)\s+(\d{4})\b", title_text, re.IGNORECASE)
                    if sy:
                        out["season"] = sy.group(1).title()
                        out["year"] = sy.group(2)

                grades = scraper.extract_grade_distribution(soup)
                out["grades"] = grades
                try:
                    total = sum(int(v) for v in grades.values()) if grades else None
                except Exception:
                    total = None
                out["total_students"] = total

                evaluations = scraper.extract_evaluation_scores(soup)
                out["evaluations"] = evaluations

                comments = scraper.extract_student_comments(soup)
                out["valuable_comments"] = comments.get("valuable", [])[:5]
                out["improvement_comments"] = comments.get("improvements", [])[:5]
                out["num_valuable_comments"] = len(comments.get("valuable", []))
                out["num_improvement_comments"] = len(comments.get("improvements", []))

                # Build CSV row according to HEADER
                grades_map = out.get("grades", {})
                evals = out.get("evaluations", {})
                overall = evals.get("overall_grade", {})
                study = evals.get("study_hours", {})
                attend = evals.get("attendance", {})
                row = [
                    out.get("course_code") or "",
                    out.get("course_prefix") or "",
                    out.get("course_number") or "",
                    out.get("course_section") or "",
                    out.get("season") or "",
                    out.get("year") or "",
                    out.get("course_name") or "",
                    out.get("instructor") or "",
                    out.get("url") or "",
                    pnum,
                    idx,
                    out.get("total_students") or 0,
                    grades_map.get("A", 0), grades_map.get("A-", 0), grades_map.get("B+", 0), grades_map.get("B", 0), grades_map.get("B-", 0),
                    grades_map.get("C+", 0), grades_map.get("C", 0), grades_map.get("C-", 0), grades_map.get("D", 0), grades_map.get("F", 0),
                    overall.get("mean") or "", overall.get("std_dev") or "", overall.get("responses") or "",
                    study.get("mean") or "", study.get("std_dev") or "", study.get("responses") or "",
                    attend.get("mean") or "", attend.get("std_dev") or "", attend.get("responses") or "",
                    " | ".join(out.get("valuable_comments", [])), " | ".join(out.get("improvement_comments", []))
                ]

                writer.writerow(row)
                fh.flush()

            except Exception as e:
                print(f"[worker {worker_id}] Error scraping {link}: {e}")
                continue

        # Report completion of this listing page and which page is next for this worker
        try:
            curr_idx_in_assigned = assigned_pages.index(pnum)
            if curr_idx_in_assigned + 1 < len(assigned_pages):
                next_page = assigned_pages[curr_idx_in_assigned + 1]
            else:
                next_page = None
        except Exception:
            next_page = None

        if next_page:
            print(f"[worker {worker_id}] Completed page {pnum}; next page {next_page}")
        else:
            print(f"[worker {worker_id}] Completed page {pnum}; no more pages assigned to this worker")

    fh.close()
    print(f"[worker {worker_id}] finished. Wrote {out_path}")


async def main_async(args):
    scraper = ClassieEvalsScraper(debug=False)

    # compute per-worker page lists
    pages = list(range(args.start_page, args.end_page + 1))
    num_workers = args.tabs
    chunks: List[List[int]] = [[] for _ in range(num_workers)]
    for i, p in enumerate(pages):
        chunks[i % num_workers].append(p)

    # per-worker output files
    part_files = [f"{args.out}.part{i}.csv" for i in range(num_workers)]

    profile_dir = os.path.abspath(args.profile)
    os.makedirs(profile_dir, exist_ok=True)

    async with async_playwright() as pw:
        browser = await pw.firefox.launch_persistent_context(user_data_dir=profile_dir, headless=False)

        # create only the first page (tab) for interactive login
        tabs = []
        first_listing = f"{BASE_URL}?currentTerm=ALL&page={args.start_page}"
        print(f"Opening browser to {first_listing} for interactive login (please log in once in the opened window)")
        pg0 = await browser.new_page()
        tabs.append(pg0)
        await pg0.goto(first_listing)
        await pg0.wait_for_load_state("networkidle")

        # Wait loop: ask the user to log in, then press Enter. If markers aren't present,
        # let them retry or continue explicitly.
        loop = asyncio.get_event_loop()
        while True:
            await loop.run_in_executor(None, input, "After you have logged in in the browser window, press Enter here to continue...")
            content = await pg0.content()
            if ("Course Sections" in content) or ("/Section/details/" in content):
                print("Login appears successful (found listing markers). Proceeding to spawn worker tabs...")
                break
            # If markers not found, prompt user to retry or continue anyway
            resp = input("Listing page does not show expected markers (not logged in?).\nPress Enter to retry after logging in, or type 'c' then Enter to continue anyway: ").strip().lower()
            if resp == "c":
                print("Continuing despite missing markers. Pages may fail if not authenticated.")
                break
            print("Retrying check: please complete login in the opened browser tab, then press Enter.")

        # now that login is handled (or user chose to continue), create the remaining worker tabs
        for i in range(1, num_workers):
            pg = await browser.new_page()
            tabs.append(pg)

        # launch worker tasks
        tasks = []
        for i in range(num_workers):
            if not chunks[i]:
                continue
            task = asyncio.create_task(worker_loop(tabs[i], chunks[i], part_files[i], i, scraper, fast=args.fast))
            tasks.append(task)

        # wait for all workers
        start_t = time.time()
        await asyncio.gather(*tasks)
        elapsed = time.time() - start_t
        print(f"All workers finished in {elapsed:.1f}s")

        await browser.close()

    # merge parts
    final = args.out
    with open(final, mode="w", newline="", encoding="utf-8") as fout:
        writer = csv.writer(fout)
        writer.writerow(HEADER)
        for pf in part_files:
            if not os.path.exists(pf):
                continue
            with open(pf, mode="r", encoding="utf-8") as fh:
                rdr = csv.reader(fh)
                # skip header
                try:
                    next(rdr)
                except StopIteration:
                    continue
                for row in rdr:
                    writer.writerow(row)

    print(f"Merged parts into {final}")


def main():
    parser = argparse.ArgumentParser(description="Parallel browser-tabs scraper runner")
    parser.add_argument("--start-page", type=int, default=1, help="Start listing page (inclusive)")
    parser.add_argument("--end-page", type=int, required=True, help="End listing page (inclusive)")
    parser.add_argument("--tabs", type=int, default=20, help="Number of browser tabs/workers to use")
    parser.add_argument("--out", type=str, default="classie_evaluations.csv", help="Final merged CSV output path")
    parser.add_argument("--profile", type=str, default=".pw_parallel_profile", help="Playwright persistent profile dir to reuse login")
    parser.add_argument("--fast", action="store_true", help="Enable fast mode: shorter waits and smaller DOM fetches")
    args = parser.parse_args()

    # basic validation
    if args.start_page < 1 or args.end_page < args.start_page:
        parser.error("Invalid page range")

    # If a checkpoint exists, print a suggested resume command (use 5 tabs as preferred)
    progress_path = "scrape_progress.json"
    try:
        if os.path.exists(progress_path):
            with open(progress_path, "r", encoding="utf-8") as pf:
                obj = json.load(pf)
            # checkpoint may be nested under 'checkpoint'
            ck = obj.get("checkpoint") if isinstance(obj, dict) and "checkpoint" in obj else obj
            suggested_page = None
            suggested_worker = None
            if isinstance(ck, dict):
                suggested_page = ck.get("page")
                suggested_worker = ck.get("worker")
            if suggested_page:
                suggested_cmd = (
                    f"python .\\scripts\\parallel_browser_tabs.py --start-page {suggested_page} --end-page {args.end_page} "
                    f"--tabs 5 --out {args.out} --profile {args.profile} --fast"
                )
                print("\nDetected existing checkpoint in scrape_progress.json:")
                print(f"  page: {suggested_page}, worker: {suggested_worker}")
                print("Recommended resume command (5 tabs, fast mode):")
                print(suggested_cmd)
                print("\nYou can run the above command to resume from the checkpoint.\n")
    except Exception:
        # don't error out if checkpoint parsing fails; just continue
        pass

    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
