#!/usr/bin/env python3
"""
classie_scraper.py

Classie Evaluation Explorer Scraper — v1.0

Scrapes course evaluation grades, ratings, and student comments from
https://classie-evals.stonybrook.edu/

This script requires a valid authenticated session (NetID). See README.md
for authentication instructions (export cookies.txt or ensure session cookies
are available to the environment running this script).
"""
import argparse
from typing import List, Dict, Any, Optional
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup
import csv
import json
import logging
import time
import re
import os
import webbrowser
import subprocess
import platform
from pathlib import Path
from datetime import datetime
from http.cookiejar import MozillaCookieJar
try:
    from playwright.sync_api import sync_playwright
    HAVE_PLAYWRIGHT = True
except Exception:
    sync_playwright = None  # type: ignore
    HAVE_PLAYWRIGHT = False

# CONSTANTS
BASE_URL = "https://classie-evals.stonybrook.edu/"

# Configure logging to file and console
logger = logging.getLogger("classie_scraper")
logger.setLevel(logging.DEBUG)

# File handler
fh = logging.FileHandler("scraper.log", encoding="utf-8")
fh.setLevel(logging.DEBUG)
# Console handler
ch = logging.StreamHandler()
ch.setLevel(logging.INFO)

formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
fh.setFormatter(formatter)
ch.setFormatter(formatter)

# Attach handlers
if not logger.handlers:
    logger.addHandler(fh)
    logger.addHandler(ch)


class ClassieEvalsScraper:
    """
    Scraper for Classie (Stony Brook University Evaluation Explorer).
    """

    def __init__(self, cookies_path: Optional[str] = None, debug: bool = False):
        """Initialize requests.Session and optionally load a cookies file.

        Args:
            cookies_path: optional path to a Netscape-format cookies.txt file. If
                          not provided, the initializer will look for './cookies.txt'.
            debug: when True, extra debug output (response HTML dumps, cookie lists)
                   will be written to the project folder to help diagnose auth issues.
        """
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "ClassieEvalsScraper/1.0 (+https://github.com/your/repo)",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        })
        self.authenticated = False
        self.debug = bool(debug)

        # Determine cookie path
        if cookies_path:
            cookies_path = os.path.abspath(cookies_path)
        else:
            cookies_path = os.path.join(os.getcwd(), "cookies.txt")

        # Attempt to load cookies if a cookies file exists
        if os.path.exists(cookies_path):
            try:
                jar = MozillaCookieJar(cookies_path)
                jar.load(ignore_discard=True, ignore_expires=True)
                for c in jar:
                    # c is a http.cookiejar.Cookie; set into requests session
                    try:
                        self.session.cookies.set_cookie(c)
                    except Exception:
                        # fallback: add as simple name/value
                        val = c.value if c.value is not None else ""
                        try:
                            self.session.cookies.set(c.name, val, domain=c.domain, path=c.path)
                        except Exception:
                            # last resort: set without attributes
                            self.session.cookies.set(c.name, val)
                logger.info(f"Loaded cookies from {cookies_path} into session.")
                if self.debug:
                    logger.info(f"Session cookies after load: {self.session.cookies.get_dict()}")
            except Exception as e:
                logger.warning(f"Failed to load cookies from {cookies_path}: {e}")
        else:
            if self.debug:
                logger.info(f"No cookies file found at {cookies_path}")

    def load_cookies_from_browser(self) -> bool:
        """Attempt to load cookies from the user's browser (Chrome/Edge/Firefox) using
        the optional `browser_cookie3` package. Returns True on success, False otherwise.
        """
        try:
            import browser_cookie3
        except Exception:
            logger.warning("browser_cookie3 not installed; cannot load cookies from browser.")
            print("To enable automatic browser cookie loading, install: pip install browser-cookie3")
            return False

        try:
            # Try a generic load which picks an available browser
            jar = browser_cookie3.load()
        except Exception:
            try:
                # Fallbacks
                jar = browser_cookie3.chrome()
            except Exception:
                try:
                    jar = browser_cookie3.firefox()
                except Exception:
                    logger.warning("Failed to load cookies using browser_cookie3 from any supported browser.")
                    return False

        loaded = 0
        try:
            for c in jar:
                try:
                    self.session.cookies.set_cookie(c)
                    loaded += 1
                except Exception:
                    val = c.value if c.value is not None else ""
                    try:
                        self.session.cookies.set(c.name, val, domain=c.domain, path=c.path)
                        loaded += 1
                    except Exception:
                        self.session.cookies.set(c.name, val)
                        loaded += 1
            logger.info(f"Loaded {loaded} cookies from browser into session.")
            if self.debug:
                logger.info(f"Session cookies after browser load: {self.session.cookies.get_dict()}")
            return True
        except Exception as e:
            logger.warning(f"Error while importing cookies from browser: {e}")
            return False

    def _save_checkpoint(self, checkpoint: Dict[str, Any], path: str = "scrape_progress.json") -> None:
        # Write checkpoint atomically: write to a temp file and replace
        tmp_path = f"{path}.tmp"
        payload = {"checkpoint": checkpoint, "updated": datetime.utcnow().isoformat()}
        try:
            with open(tmp_path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except Exception:
                    # os.fsync may not be available on some platforms/FS; ignore if it fails
                    pass
            # Atomic replace
            try:
                os.replace(tmp_path, path)
            except Exception:
                # Fallback to rename
                os.rename(tmp_path, path)
            logger.info(f"Wrote checkpoint to {path}: {checkpoint}")
        except Exception as e:
            logger.warning(f"Failed to write checkpoint {path}: {e}")

    def _load_checkpoint(self, path: str = "scrape_progress.json") -> Optional[Dict[str, Any]]:
        try:
            if not os.path.exists(path):
                return None
            with open(path, "r", encoding="utf-8") as fh:
                obj = json.load(fh)
            return obj.get("checkpoint") if isinstance(obj, dict) else None
        except Exception as e:
            logger.warning(f"Failed to load checkpoint {path}: {e}")
            return None

    def _write_csv_row(self, row: Dict[str, Any], filename: str = "classie_evaluations.csv") -> None:
        header = [
            "Course Code", "Course Prefix", "Course Number", "Course Section", "Season", "Year",
            "Course Name", "Instructor", "URL", "Page", "Link Index", "Total Students",
            "Grade A", "Grade A-", "Grade B+", "Grade B", "Grade B-",
            "Grade C+", "Grade C", "Grade C-", "Grade D", "Grade F",
            "Overall Mean", "Overall StdDev", "Overall Responses",
            "StudyHours Mean", "StudyHours StdDev", "StudyHours Responses",
            "Attendance Mean", "Attendance StdDev", "Attendance Responses",
            "Valuable Comments", "Improvement Comments"
        ]
        write_header = not os.path.exists(filename)
        try:
            with open(filename, mode="a", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                if write_header:
                    writer.writerow(header)
                # prepare row values
                grades = row.get("grades", {})
                evals = row.get("evaluations", {})
                overall = evals.get("overall_grade", {})
                study = evals.get("study_hours", {})
                attend = evals.get("attendance", {})
                csv_row = [
                    row.get("course_code") or "",
                    row.get("course_prefix") or "",
                    row.get("course_number") or "",
                    row.get("course_section") or "",
                    row.get("season") or "",
                    row.get("year") or "",
                    row.get("course_name") or "",
                    row.get("instructor") or "",
                    row.get("url") or "",
                    row.get("page") or "",
                    row.get("link_index") or "",
                    row.get("total_students") or 0,
                    grades.get("A", 0), grades.get("A-", 0), grades.get("B+", 0), grades.get("B", 0), grades.get("B-", 0),
                    grades.get("C+", 0), grades.get("C", 0), grades.get("C-", 0), grades.get("D", 0), grades.get("F", 0),
                    overall.get("mean") or "", overall.get("std_dev") or "", overall.get("responses") or "",
                    study.get("mean") or "", study.get("std_dev") or "", study.get("responses") or "",
                    attend.get("mean") or "", attend.get("std_dev") or "", attend.get("responses") or "",
                    " | ".join(row.get("valuable_comments", [])), " | ".join(row.get("improvement_comments", []))
                ]
                writer.writerow(csv_row)
        except Exception as e:
            logger.error(f"Failed to append row to CSV {filename}: {e}")

    def scrape_range_to_csv(self, start_page: int, end_page: int, csv_filename: str = "classie_evaluations.csv") -> None:
        """Scrape listing pages from start_page..end_page (inclusive) and append results to csv_filename.
        Writes a checkpoint after each scraped course so progress can be resumed if interrupted.
        """
        checkpoint = self._load_checkpoint() or {}
        resume_page = checkpoint.get("page", start_page)
        resume_index = checkpoint.get("link_index", 0)

        # Defensive tracking so we can persist a checkpoint on unexpected exceptions
        curr_p = None
        curr_idx: Optional[int] = None
        try:
            for p in range(start_page, end_page + 1):
                curr_p = p
                if p < resume_page:
                    logger.info(f"Skipping page {p} (already completed per checkpoint)")
                    continue
                links = self.get_course_links(page_num=p)
                if not links:
                    logger.info(f"No links found on page {p}, saving checkpoint and continuing")
                    self._save_checkpoint({"page": p, "link_index": 0})
                    continue
                for idx, link in enumerate(links):
                    curr_idx = idx
                    if p == resume_page and idx < resume_index:
                        continue
                    # scrape detail
                    try:
                        data = self.scrape_course_details(link)
                    except Exception as e:
                        logger.error(f"Error scraping detail {link}: {e}")
                        # Save checkpoint pointing to this link so we can retry
                        self._save_checkpoint({"page": p, "link_index": idx})
                        raise
                    # attach page/link index
                    data["page"] = p
                    data["link_index"] = idx
                    # before writing, detect if the scraped page was actually a login redirect
                    if data.get("course_name") is None and data.get("grades") == {} and not self.authenticated:
                        # probably redirected to login - save progress and exit
                        logger.warning(f"Detected logout while scraping {link}. Saving checkpoint and exiting.")
                        self._save_checkpoint({"page": p, "link_index": idx})
                        return
                    # write row to CSV
                    self._write_csv_row(data, filename=csv_filename)
                    # save checkpoint after each row
                    self._save_checkpoint({"page": p, "link_index": idx + 1})
                    # polite delay
                    time.sleep(0.5)
                # page done
                resume_index = 0
                curr_idx = None
                self._save_checkpoint({"page": p + 1, "link_index": 0})
                time.sleep(1.0)
        except Exception as e:
            # ensure we persist the last known position
            try:
                if curr_p is not None:
                    ck = {"page": curr_p, "link_index": (curr_idx if curr_idx is not None else 0)}
                    self._save_checkpoint(ck)
            except Exception:
                logger.warning("Failed to persist checkpoint during exception handling.")
            logger.error(f"Aborting range scrape due to unexpected error: {e}")
            raise

    def scrape_range_in_browser(self, start_page: int, end_page: int, csv_filename: str = "classie_evaluations.csv", profile_dir: str = ".pw_firefox_profile") -> None:
        """Use Playwright to run Firefox in a visible window, let the user log in interactively,
        then scrape listing/detail pages by reading the DOM from the browser. This avoids
        cookie export/import issues because scraping happens inside the browser session.

        Requirements: `pip install playwright` and run `playwright install firefox` once.
        """
        if not HAVE_PLAYWRIGHT:
            logger.error("Playwright is not installed. Install with: pip install playwright && playwright install firefox")
            print("To use browser automation, install Playwright: pip install playwright; then run: playwright install firefox")
            return

        profile_dir = os.path.abspath(profile_dir)
        os.makedirs(profile_dir, exist_ok=True)

        with sync_playwright() as pw:
            browser = pw.firefox.launch_persistent_context(user_data_dir=profile_dir, headless=False)
            page = browser.new_page()
            # Open the listing page and let the user log in manually
            list_url = f"{BASE_URL}?currentTerm=ALL&page={start_page}"
            logger.info(f"Opening browser to {list_url} (login required)")
            page.goto(list_url)
            print(f"A Firefox window has been opened. Please log in with your NetID/Duo in that window.")
            input("Press Enter here once you've completed the login in the browser window...")

            # Helper to safely retrieve page content with retries while navigation settles
            def _safe_get_content(p, retries: int = 6, wait_ms: int = 500):
                last = None
                for attempt in range(retries):
                    try:
                        p.wait_for_load_state("networkidle", timeout=10000)
                        last = p.content()
                        return last
                    except Exception:
                        time.sleep(wait_ms / 1000.0)
                        continue
                # final attempt
                try:
                    return p.content()
                except Exception as e:
                    logger.warning(f"_safe_get_content final attempt failed: {e}")
                    return ""

            # Verify authentication by checking the loaded DOM
            page.reload()
            content = _safe_get_content(page)
            if not ("Course Sections" in content or "/Section/details/" in content):
                logger.warning("Authentication check failed in browser: listing page does not contain expected markers.")
                print("Warning: the listing page does not show expected content after login. If you see the login page, please complete authentication in the browser and press Enter to retry.")
                input("Press Enter to retry authentication check...")
                page.reload()
                content = _safe_get_content(page)
                if not ("Course Sections" in content or "/Section/details/" in content):
                    logger.error("Authentication still not verified in browser context. Aborting browser scrape.")
                    browser.close()
                    return

            # resume checkpointing logic
            checkpoint = self._load_checkpoint() or {}
            resume_page = checkpoint.get("page", start_page)
            resume_index = checkpoint.get("link_index", 0)

            for p in range(start_page, end_page + 1):
                if p < resume_page:
                    logger.info(f"Skipping page {p} (per checkpoint)")
                    continue
                listing_url = f"{BASE_URL}?currentTerm=ALL&page={p}"
                logger.info(f"Browser fetching listing: {listing_url}")
                page.goto(listing_url)
                page.wait_for_load_state("networkidle")
                time.sleep(0.5)
                # gather links via DOM
                anchors = page.query_selector_all('a[href*="/Section/details/"]')
                links: List[str] = []
                for a in anchors:
                    try:
                        href = a.get_attribute("href") or ""
                        if href and href not in links:
                            full = href if href.startswith("http") else urljoin(BASE_URL, href)
                            links.append(full)
                    except Exception:
                        continue

                logger.info(f"Found {len(links)} links on page {p} (browser)")
                if not links:
                    self._save_checkpoint({"page": p, "link_index": 0})
                    continue

                # browser scraping loop: track current index so we can persist on error
                curr_idx: Optional[int] = None
                try:
                    for idx, link in enumerate(links):
                        curr_idx = idx
                        if p == resume_page and idx < resume_index:
                            continue
                        logger.info(f"[browser] Scraping {link}")
                        try:
                            page.goto(link)
                            page.wait_for_load_state("networkidle")
                            time.sleep(0.3)
                            html = page.content()
                            soup = BeautifulSoup(html, "lxml")

                            # Parse the same way as scrape_course_details but without doing a network GET
                            out: Dict[str, Any] = {
                                "url": link,
                                "course_code": None,
                                "course_name": None,
                                "total_students": None,
                                "grades": {},
                                "evaluations": {},
                                "valuable_comments": [],
                                "improvement_comments": [],
                                "num_valuable_comments": 0,
                                "num_improvement_comments": 0,
                            }
                            h1 = soup.find("h1")
                            # Prefer URL-based extraction for prefix/number/section when available
                            try:
                                from urllib.parse import urlparse
                                purl = urlparse(link)
                                parts = [seg for seg in purl.path.split('/') if seg]
                                if 'Section' in parts and 'details' in parts:
                                    i = parts.index('details')
                                    if len(parts) > i + 3:
                                        prefix = parts[i+1]
                                        number = parts[i+2]
                                        section = parts[i+3]
                                        out['course_prefix'] = prefix.upper()
                                        out['course_number'] = number
                                        out['course_section'] = section
                                        out['course_code'] = f"{prefix.upper()}{number}"
                            except Exception:
                                pass
                            # Prefer structured fields: H2 => course title, H3 => instructor
                            h2 = soup.find("h2")
                            h3 = soup.find("h3")
                            if h2:
                                out["course_name"] = h2.get_text(strip=True)
                            if h3:
                                out["instructor"] = h3.get_text(strip=True)

                            if h1:
                                title_text = h1.get_text(" ", strip=True)
                                compact = re.sub(r"\s+", "", title_text)
                                m = re.search(r"([A-Z]{2,5})(\d{3})[- ]?(\d{2})", compact, re.IGNORECASE)
                                if m:
                                    prefix = m.group(1).upper()
                                    number = m.group(2)
                                    section = m.group(3)
                                    out["course_prefix"] = prefix
                                    out["course_number"] = number
                                    out["course_section"] = section
                                    out["course_code"] = f"{prefix}{number}"
                                    # If course title wasn't found in H2, fall back to remaining H1 tokens
                                    if not out.get("course_name"):
                                        rest = re.sub(re.escape(m.group(0)), "", compact)
                                        out["course_name"] = rest or out.get("course_name")
                                else:
                                    # Fallback: split H1 on ' - '
                                    if " - " in title_text:
                                        parts = title_text.split(" - ", 1)
                                        out["course_code"] = parts[0].strip()
                                        out["course_name"] = parts[1].strip()
                                    else:
                                        tokens = title_text.split()
                                        if tokens:
                                            out["course_code"] = tokens[0]
                                            out["course_name"] = " ".join(tokens[1:]) if len(tokens) > 1 else title_text

                            grades = self.extract_grade_distribution(soup)
                            out["grades"] = grades
                            try:
                                total = sum(int(v) for v in grades.values()) if grades else None
                            except Exception:
                                total = None
                            out["total_students"] = total

                            evaluations = self.extract_evaluation_scores(soup)
                            out["evaluations"] = evaluations

                            comments = self.extract_student_comments(soup)
                            out["valuable_comments"] = comments.get("valuable", [])[:5]
                            out["improvement_comments"] = comments.get("improvements", [])[:5]
                            out["num_valuable_comments"] = len(comments.get("valuable", []))
                            out["num_improvement_comments"] = len(comments.get("improvements", []))

                            out["page"] = p
                            out["link_index"] = idx

                            # write CSV row and checkpoint
                            self._write_csv_row(out, filename=csv_filename)
                            self._save_checkpoint({"page": p, "link_index": idx + 1})
                            time.sleep(0.2)
                        except Exception as e:
                            logger.error(f"Error scraping in browser for {link}: {e}")
                            # persist the checkpoint to allow resuming at this link
                            self._save_checkpoint({"page": p, "link_index": (curr_idx if curr_idx is not None else 0)})
                            browser.close()
                            return
                except Exception as outer_e:
                    # ensure we persist progress for this page if something unexpected happens
                    try:
                        self._save_checkpoint({"page": p, "link_index": (curr_idx if curr_idx is not None else 0)})
                    except Exception:
                        logger.warning("Failed to persist checkpoint for browser loop exception.")
                    logger.error(f"Aborting browser scrape for page {p} due to error: {outer_e}")
                    browser.close()
                    return

                # page done
                self._save_checkpoint({"page": p + 1, "link_index": 0})
                time.sleep(0.6)

            logger.info("Browser scrape finished. Closing browser.")
            browser.close()

    def check_authentication(self) -> bool:
        """Make GET request to BASE_URL and check for markers that suggest the user
        is logged in (e.g., 'Course Sections', 'AAS102', or '/Section/details/').

        Returns True if authenticated, False otherwise.
        """
        try:
            logger.info("Checking authentication...")
            resp = self.session.get(BASE_URL, timeout=15)
            resp.raise_for_status()
            text = resp.text
            if "Course Sections" in text or "AAS102" in text or "/Section/details/" in text:
                self.authenticated = True
                logger.info("Authentication verified (page contains expected markers).")
                return True
            else:
                self.authenticated = False
                logger.warning("Authentication NOT verified (expected markers not found).")
                # If debug is enabled, dump the returned HTML and session cookies to help diagnose
                if getattr(self, "debug", False):
                    try:
                        # Rich HTML dump with metadata header
                        debug_html_path = os.path.join(os.getcwd(), "debug_auth.html")
                        meta = {
                            "url": getattr(resp, "url", BASE_URL),
                            "status_code": getattr(resp, "status_code", None),
                            "headers": {k: v for k, v in resp.headers.items() if k.lower() in ("content-type", "location")},
                        }
                        with open(debug_html_path, "w", encoding="utf-8") as fh:
                            fh.write(f"<!-- DEBUG DUMP\n")
                            fh.write(json.dumps(meta, indent=2, ensure_ascii=False))
                            fh.write("\n-->")
                            fh.write(text)
                        logger.info(f"Wrote debug HTML to {debug_html_path}")

                        # JSON metadata dump including cookies
                        debug_json_path = os.path.join(os.getcwd(), "debug_auth.json")
                        cookie_dict = self.session.cookies.get_dict()
                        # include cookie attributes for deeper debugging
                        cookie_list = []
                        try:
                            for c in getattr(self.session.cookies, "_cookies", {}).values():
                                # _cookies is nested by domain/path; iterate to flatten
                                for path_dict in c.values():
                                    for cookie in path_dict.values():
                                        cookie_list.append({
                                            "name": cookie.name,
                                            "value": cookie.value,
                                            "domain": cookie.domain,
                                            "path": cookie.path,
                                            "expires": getattr(cookie, "expires", None),
                                        })
                        except Exception:
                            cookie_list = []

                        debug_obj = {
                            "meta": meta,
                            "cookies": cookie_dict,
                            "cookie_list": cookie_list,
                        }
                        with open(debug_json_path, "w", encoding="utf-8") as jf:
                            json.dump(debug_obj, jf, indent=2, ensure_ascii=False)
                        logger.info(f"Wrote debug JSON to {debug_json_path}")
                        logger.info(f"Session cookies (dict): {cookie_dict}")
                    except Exception as e:
                        logger.warning(f"Failed to write debug auth files: {e}")
                return False
        except requests.RequestException as e:
            logger.error(f"Network error while checking authentication: {e}")
            self.authenticated = False
            return False
        except Exception as e:
            logger.error(f"Unexpected error during authentication check: {e}")
            self.authenticated = False
            return False

    def extract_grade_distribution(self, soup: BeautifulSoup) -> Dict[str, int]:
        """Parse the first HTML table on a course page and extract grade counts.

        Returns a dict mapping grade letters to counts, e.g. {'A': 3, 'A-': 1}
        """
        grades: Dict[str, int] = {}
        try:
            table = soup.find("table")
            if not table:
                logger.debug("No table found for grade distribution.")
                return grades

            for row in table.find_all("tr"):
                cells = [c.get_text(strip=True) for c in row.find_all(["td", "th"])]
                if len(cells) >= 2:
                    grade_label = cells[0]
                    count_text = cells[1]
                    if re.match(r"^[A-F][+-]?$", grade_label):
                        try:
                            count = int(re.sub(r"[^\d]", "", count_text) or "0")
                        except Exception:
                            count = 0
                        grades[grade_label] = grades.get(grade_label, 0) + count
            logger.debug(f"Extracted grade distribution: {grades}")
        except Exception as e:
            logger.error(f"Error parsing grade distribution: {e}")
        return grades

    def extract_evaluation_scores(self, soup: BeautifulSoup) -> Dict[str, Dict[str, Any]]:
        """Parse page text with regex to find Mean, Std Dev, and Responses for:
        overall_grade, study_hours, attendance.

        Returns a dict of the form:
        {
            'overall_grade': {'mean': 'B', 'std_dev': '1.12', 'responses': 23},
            'study_hours': {...},
            'attendance': {...}
        }
        """
        text = soup.get_text(separator="\n")
        metrics = {
            "overall_grade": {"mean": None, "std_dev": None, "responses": None},
            "study_hours": {"mean": None, "std_dev": None, "responses": None},
            "attendance": {"mean": None, "std_dev": None, "responses": None},
        }

        try:
            def find_metrics_near(label_regex: str) -> Dict[str, Any]:
                m = re.search(rf"(?i)(?:{label_regex}).{{0,200}}", text)
                if not m:
                    return {}
                excerpt = m.group(0)
                mean_m = re.search(r"Mean[:\s]*([0-9]+\.[0-9]+|[0-9]+|[A-F][+-]?)", excerpt, re.IGNORECASE)
                std_m = re.search(r"(Std Dev|Std\\. Dev|Standard Deviation)[:\s]*([0-9]+\.[0-9]+|[0-9]+)", excerpt, re.IGNORECASE)
                resp_m = re.search(r"(Responses|Number responded|N)[:\s]*([0-9]+)", excerpt, re.IGNORECASE)
                out: Dict[str, Any] = {}
                if mean_m:
                    out["mean"] = str(mean_m.group(1))
                if std_m:
                    out["std_dev"] = std_m.group(2)
                if resp_m:
                    try:
                        out["responses"] = int(resp_m.group(2))
                    except Exception:
                        out["responses"] = None
                return out

            # Try DOM-based heading lookup for study hours (more robust for pages like the sample)
            def find_metrics_by_heading(keywords: List[str]) -> Dict[str, Any]:
                # Look for elements whose text mentions the given keywords (case-insensitive)
                for el in soup.find_all(["h2", "h3", "h4", "strong", "p", "div"]):
                    try:
                        txt = el.get_text(" ", strip=True)
                    except Exception:
                        txt = ""
                    if not txt:
                        continue
                    low = txt.lower()
                    if all(k.lower() in low for k in keywords) or any(k.lower() in low for k in keywords):
                        # collect nearby text (siblings and next elements)
                        nearby = txt
                        sib = el.find_next_siblings(limit=6)
                        for s in sib:
                            try:
                                nearby += "\n" + s.get_text(" ", strip=True)
                            except Exception:
                                continue
                        # search for mean/std/responses in the nearby text
                        mean_m = re.search(r"Mean[:\s]*([0-9]+\.[0-9]+|[0-9]+)", nearby, re.IGNORECASE)
                        std_m = re.search(r"(Std Dev|Std\. Dev|Standard Deviation)[:\s]*([0-9]+\.[0-9]+|[0-9]+)", nearby, re.IGNORECASE)
                        resp_m = re.search(r"(Responses|Number responded|N)[:\s]*([0-9]+)", nearby, re.IGNORECASE)
                        out2: Dict[str, Any] = {}
                        if mean_m:
                            out2["mean"] = mean_m.group(1)
                        if std_m:
                            out2["std_dev"] = std_m.group(2)
                        if resp_m:
                            try:
                                out2["responses"] = int(resp_m.group(2))
                            except Exception:
                                out2["responses"] = None
                        if out2:
                            return out2
                return {}

            overall_candidates = [r"Overall Course Grade", r"Overall Grade", r"Course grade", r"Grade distribution"]
            for cand in overall_candidates:
                data = find_metrics_near(cand)
                if data:
                    metrics["overall_grade"].update(data)
                    break

            # Study hours: try heading-first (DOM), then fallback to text search with broader keywords
            data = find_metrics_by_heading(["hours", "study"]) or find_metrics_near(r"Study hours|How many hours|Hours Spent|Hours Studying|Hours Studying Per Week|Hours Spent Weekly")
            if data:
                metrics["study_hours"].update(data)

            data = find_metrics_by_heading(["attendance"]) or find_metrics_near(r"Attendance|Class attendance")
            if data:
                metrics["attendance"].update(data)

            if not metrics["overall_grade"]["mean"]:
                m = re.search(r"Overall.*mean[:\s]*([A-F][+-]?)", text, re.IGNORECASE)
                if m:
                    metrics["overall_grade"]["mean"] = str(m.group(1))

            logger.debug(f"Extracted evaluation scores: {metrics}")
        except Exception as e:
            logger.error(f"Error extracting evaluation scores: {e}")

        return metrics

    def extract_student_comments(self, soup: BeautifulSoup) -> Dict[str, List[str]]:
        """Find 'What was valuable about this course?' and 'What could be improved about this course?'

        Return {'valuable': [...], 'improvements': [...]}.
        """
        result = {"valuable": [], "improvements": []}
        try:
            heading_texts = {
                "valuable": ["What was valuable about this course", "What did you find valuable", "Valuable"],
                "improvements": ["What could be improved about this course", "What could be improved", "Improvements"]
            }

            def collect_comments_for_keys(keys: List[str]) -> List[str]:
                comments: List[str] = []
                for h in soup.find_all(["h2", "h3", "h4", "strong", "p"]):
                    txt = h.get_text(strip=True)
                    for k in keys:
                        if k.lower() in txt.lower():
                            sib = h.find_next_sibling()
                            if sib:
                                if sib.name in ("ul", "ol"):
                                    for li in sib.find_all("li"):
                                        c = li.get_text(strip=True)
                                        if c:
                                            comments.append(c)
                                    return comments
                                elif sib.name == "div":
                                    for p in sib.find_all("p"):
                                        c = p.get_text(strip=True)
                                        if c:
                                            comments.append(c)
                                    for com in sib.find_all(class_=re.compile(r"comment", re.I)):
                                        c = com.get_text(strip=True)
                                        if c:
                                            comments.append(c)
                                    if comments:
                                        return comments
                            for el in h.find_all_next(limit=30):
                                if el.name in ("li", "p"):
                                    txt2 = el.get_text(strip=True)
                                    if txt2 and len(txt2) > 5:
                                        comments.append(txt2)
                                if el.name and el.name.startswith("h") and el != h:
                                    break
                            if comments:
                                return comments
                return comments

            result["valuable"] = collect_comments_for_keys(heading_texts["valuable"])
            result["improvements"] = collect_comments_for_keys(heading_texts["improvements"])

            result["valuable"] = [c for c in result["valuable"] if c and c.strip()]
            result["improvements"] = [c for c in result["improvements"] if c and c.strip()]

            logger.debug(f"Extracted {len(result['valuable'])} valuable comments and {len(result['improvements'])} improvement comments.")
        except Exception as e:
            logger.error(f"Error extracting comments: {e}")
        return result

    def scrape_course_details(self, course_url: str) -> Dict[str, Any]:
        """GET course_url, parse and extract all requested fields.

        Returns a dictionary with all fields specified in the project request.
        """
        out: Dict[str, Any] = {
            "url": course_url,
            "course_code": None,
            "course_name": None,
            "total_students": None,
            "grades": {},
            "evaluations": {},
            "valuable_comments": [],
            "improvement_comments": [],
            "num_valuable_comments": 0,
            "num_improvement_comments": 0,
        }
        try:
            logger.info(f"GET {course_url}")
            resp = self.session.get(course_url, timeout=15)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")

            h1 = soup.find("h1")
            # Prefer structured fields: H2 => course title, H3 => instructor
            h2 = soup.find("h2")
            h3 = soup.find("h3")
            if h2:
                out["course_name"] = h2.get_text(strip=True)
            if h3:
                out["instructor"] = h3.get_text(strip=True)

            if h1:
                title_text = h1.get_text(" ", strip=True)
                compact = re.sub(r"\s+", "", title_text)
                m = re.search(r"([A-Z]{2,5})(\d{3})[- ]?(\d{2})", compact, re.IGNORECASE)
                if m:
                    prefix = m.group(1).upper()
                    number = m.group(2)
                    section = m.group(3)
                    out["course_prefix"] = prefix
                    out["course_number"] = number
                    out["course_section"] = section
                    out["course_code"] = f"{prefix}{number}"
                    # If course title wasn't found in H2, fall back to remaining H1 tokens
                    if not out.get("course_name"):
                        rest = re.sub(re.escape(m.group(0)), "", compact)
                        out["course_name"] = rest or out.get("course_name")
                else:
                    # Fallback: split H1 on ' - '
                    if " - " in title_text:
                        parts = title_text.split(" - ", 1)
                        out["course_code"] = parts[0].strip()
                        out["course_name"] = parts[1].strip()
                    else:
                        tokens = title_text.split()
                        if tokens:
                            out["course_code"] = tokens[0]
                            out["course_name"] = " ".join(tokens[1:]) if len(tokens) > 1 else title_text
            else:
                logger.debug("No H1 title found on course page.")

            grades = self.extract_grade_distribution(soup)
            out["grades"] = grades
            try:
                total = sum(int(v) for v in grades.values()) if grades else None
            except Exception:
                total = None
            out["total_students"] = total

            evaluations = self.extract_evaluation_scores(soup)
            out["evaluations"] = evaluations

            comments = self.extract_student_comments(soup)
            out["valuable_comments"] = comments.get("valuable", [])[:5]
            out["improvement_comments"] = comments.get("improvements", [])[:5]
            out["num_valuable_comments"] = len(comments.get("valuable", []))
            out["num_improvement_comments"] = len(comments.get("improvements", []))

            logger.info(f"Scraped course: {out.get('course_code') or out.get('course_name')}")
        except requests.RequestException as e:
            logger.error(f"Network error scraping {course_url}: {e}")
        except Exception as e:
            logger.error(f"Error scraping {course_url}: {e}")
        return out

    def get_course_links(self, page_num: int = 1) -> List[str]:
        """Build listing URL and return all course detail links found on the page."""
        links: List[str] = []
        try:
            url = f"{BASE_URL}?currentTerm=ALL&page={page_num}"
            logger.info(f"Fetching listing: {url}")
            resp = self.session.get(url, timeout=15)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")
            for a in soup.find_all("a", href=True):
                href = a.get("href")
                if not href:
                    continue
                href = str(href)
                if "/Section/details/" in href:
                    full = href if href.startswith("http") else urljoin(BASE_URL, href)
                    if full not in links:
                        links.append(full)
            logger.info(f"Found {len(links)} course links on page {page_num}.")
        except requests.RequestException as e:
            logger.error(f"Network error while getting course links for page {page_num}: {e}")
        except Exception as e:
            logger.error(f"Error parsing course links on page {page_num}: {e}")
        return links

    def scrape_multiple_pages(self, num_pages: int = 3, output_format: str = "csv") -> List[Dict[str, Any]]:
        """Scrape multiple listing pages and save results as requested."""
        all_data: List[Dict[str, Any]] = []
        try:
            if not self.check_authentication():
                logger.warning("Not authenticated. Aborting multi-page scrape.")
                return all_data

            logger.info(f"Starting scrape: {num_pages} pages, format: {output_format}")
            for p in range(1, num_pages + 1):
                logger.info(f"Scraping page {p}/{num_pages}")
                links = self.get_course_links(page_num=p)
                logger.info(f"Found {len(links)} courses on page {p}")

                for i, link in enumerate(links, start=1):
                    logger.info(f"[{i}/{len(links)}] Scraping: {link}")
                    data = self.scrape_course_details(link)
                    all_data.append(data)
                    time.sleep(0.5)

                if p < num_pages:
                    logger.info("Waiting before next page...")
                    time.sleep(2.0)

            if output_format in ("csv", "both"):
                self.save_to_csv(all_data)
            if output_format in ("json", "both"):
                self.save_to_json(all_data)
        except Exception as e:
            logger.error(f"Unexpected error in scrape_multiple_pages: {e}")
        return all_data

    def save_to_csv(self, data: List[Dict[str, Any]], filename: str = "classie_evaluations.csv"):
        """Write a CSV with a fixed header describing grades and evaluations."""
        header = [
            "Course Code", "Course Name", "URL", "Total Students",
            "Grade A Count", "Grade A- Count", "Grade B+ Count", "Grade B Count", "Grade B- Count",
            "Grade C+ Count", "Grade C Count", "Grade C- Count", "Grade D Count", "Grade F Count",
            "Valuable Comments", "Improvement Comments",
            "Overall Grade Mean", "Study Hours Mean", "Attendance Mean"
        ]
        try:
            with open(filename, mode="w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(header)
                for course in data:
                    grades = course.get("grades", {})
                    row = [
                        course.get("course_code") or "",
                        course.get("course_name") or "",
                        course.get("url") or "",
                        course.get("total_students") or 0,
                        grades.get("A", 0),
                        grades.get("A-", 0),
                        grades.get("B+", 0),
                        grades.get("B", 0),
                        grades.get("B-", 0),
                        grades.get("C+", 0),
                        grades.get("C", 0),
                        grades.get("C-", 0),
                        grades.get("D", 0),
                        grades.get("F", 0),
                        " | ".join(course.get("valuable_comments", [])),
                        " | ".join(course.get("improvement_comments", [])),
                        (course.get("evaluations", {}).get("overall_grade", {}).get("mean") or ""),
                        (course.get("evaluations", {}).get("study_hours", {}).get("mean") or ""),
                        (course.get("evaluations", {}).get("attendance", {}).get("mean") or "")
                    ]
                    writer.writerow(row)
            logger.info(f"CSV saved to {filename}")
        except Exception as e:
            logger.error(f"Failed to write CSV {filename}: {e}")

    def save_to_json(self, data: List[Dict[str, Any]], filename: str = "classie_evaluations.json"):
        """Serialize data to JSON with indent=2 and UTF-8 encoding."""
        try:
            with open(filename, mode="w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, ensure_ascii=False)
            logger.info(f"JSON saved to {filename}")
        except Exception as e:
            logger.error(f"Failed to write JSON {filename}: {e}")


def _prompt_int(prompt_text: str, default: int) -> int:
    val = input(prompt_text).strip()
    if not val:
        return default
    try:
        return int(val)
    except ValueError:
        print(f"Invalid number, using default {default}")
        return default


def main():
    parser = argparse.ArgumentParser(description="Classie Evaluations Scraper")
    parser.add_argument("--cookies", help="Path to cookies.txt (Netscape format)")
    parser.add_argument("--debug", action="store_true", help="Enable debug output (dump HTML, list cookies)")
    parser.add_argument("--dump", action="store_true", help="Always dump the authentication response HTML and metadata to debug files")
    parser.add_argument("--list-cookies", action="store_true", help="Print loaded cookies to console and exit")
    parser.add_argument("--use-browser", action="store_true", help="Open default browser to login, then import cookies from the browser session")
    parser.add_argument("--pages", type=int, help="Number of listing pages to scrape (non-interactive)")
    parser.add_argument("--start-page", type=int, help="Start page for range scraping (inclusive). If provided, runs resume-able range scrape and exits.")
    parser.add_argument("--end-page", type=int, help="End page for range scraping (inclusive). If omitted, only start-page will be scraped.")
    parser.add_argument("--csv-out", type=str, help="Filename for incremental CSV output (default: classie_evaluations.csv)")
    parser.add_argument("--browser-mode", action="store_true", help="Use Playwright to run scraping inside a browser (Firefox). Requires playwright installed.")
    parser.add_argument("--format", choices=["csv", "json", "both"], help="Output format (non-interactive)")
    args = parser.parse_args()

    print("=" * 60)
    print("CLASSIE EVALUATIONS SCRAPER v1.0")
    print("=" * 60)
    # If --dump is provided, enable debug behavior as well (rich dumps)
    scraper = ClassieEvalsScraper(cookies_path=args.cookies, debug=(args.debug or args.dump))

    # If user only wants to inspect cookies, list them and exit
    if args.list_cookies:
        cd = scraper.session.cookies.get_dict()
        print("Loaded cookies:")
        if not cd:
            print("  (no cookies loaded)")
        else:
            for k, v in cd.items():
                print(f"  {k} = {v}")
        print("\nTip: use --dump to write the full response HTML and metadata to debug_auth.* files.")
        return

    # If requested, open the default browser and let the user log in, then import browser cookies
    if args.use_browser:
        print(f"Opening browser to {BASE_URL} — please log in, then return here and press Enter to continue...")
        try:
            opened = scraper._open_firefox_window(BASE_URL)
            if not opened:
                webbrowser.open(BASE_URL)
        except Exception:
            print(f"Unable to open browser automatically. Please open {BASE_URL} in your browser and log in.")
        input("Press Enter after you have logged in in the browser...")
        ok = scraper.load_cookies_from_browser()
        if not ok:
            print("Failed to import cookies from the browser. See message above for how to install the helper package.")
        else:
            print("Imported cookies from browser into session. Proceeding to authentication check...")
    # If the user requested browser-mode, skip the initial requests-based auth check and
    # launch the Playwright-driven browser flow directly. This allows interactive
    # NetID/Duo login in the browser and avoids failing early due to missing cookies.
    if args.browser_mode:
        if args.start_page is not None:
            start_pg = int(args.start_page)
            end_pg = int(args.end_page) if args.end_page is not None else start_pg
        else:
            start_pg = _prompt_int("Start page to scrape (default: 1): ", 1)
            end_pg = _prompt_int("End page to scrape (default: start page): ", start_pg)
        csv_name = args.csv_out or "classie_evaluations.csv"
        print(f"Starting browser-mode resumable scrape: pages {start_pg}..{end_pg} -> {csv_name}")
        scraper.scrape_range_in_browser(start_pg, end_pg, csv_filename=csv_name)
        print("Browser-mode scrape finished (or checkpoint saved). See classie_evaluations.csv and scrape_progress.json")
        return

    print("Checking authentication...")
    authed = scraper.check_authentication()
    # If user requested --dump, always ensure the latest response is written even if authed
    if args.dump and getattr(scraper, "debug", False):
        # check_authentication already writes debug files when debug is True and markers missing;
        # but if markers were present we may still want to save the response. To do that, call
        # BASE_URL and dump explicitly here.
        try:
            resp = scraper.session.get(BASE_URL, timeout=15)
            resp.raise_for_status()
            dump_path = os.path.join(os.getcwd(), "debug_auth.html")
            meta = {"url": getattr(resp, "url", BASE_URL), "status_code": resp.status_code}
            with open(dump_path, "w", encoding="utf-8") as fh:
                fh.write(f"<!-- DEBUG DUMP\n")
                fh.write(json.dumps(meta, indent=2, ensure_ascii=False))
                fh.write("\n-->")
                fh.write(resp.text)
            logger.info(f"Wrote forced debug HTML to {dump_path}")
        except Exception as e:
            logger.warning(f"Failed to perform forced dump: {e}")
    if not authed:
        print("✗ Unable to verify authentication. Please ensure you are logged in to https://classie-evals.stonybrook.edu/")
        print("Options:")
        print("  1) Log in with your browser and export cookies to 'cookies.txt' (Netscape format) in this folder.")
        print("  2) Log in from your browser and make sure the site is accessible from the environment running this script.")
        print("Press Enter to continue and attempt again, or Ctrl+C to abort.")
        input()
        authed = scraper.check_authentication()
        if not authed:
            logger.warning("Authentication not available. Exiting.")
            print("Still not authenticated. Exiting.")
            return

    # If start-page is provided, perform the resumable range scrape and exit
    if args.browser_mode:
        # Browser-mode: run the Playwright-driven browser scraper
        if args.start_page is not None:
            start_pg = int(args.start_page)
            end_pg = int(args.end_page) if args.end_page is not None else start_pg
        else:
            start_pg = _prompt_int("Start page to scrape (default: 1): ", 1)
            end_pg = _prompt_int("End page to scrape (default: start page): ", start_pg)
        csv_name = args.csv_out or "classie_evaluations.csv"
        print(f"Starting browser-mode resumable scrape: pages {start_pg}..{end_pg} -> {csv_name}")
        scraper.scrape_range_in_browser(start_pg, end_pg, csv_filename=csv_name)
        print("Browser-mode scrape finished (or checkpoint saved). See classie_evaluations.csv and scrape_progress.json")
        return

    if args.start_page is not None:
        start_pg = int(args.start_page)
        end_pg = int(args.end_page) if args.end_page is not None else start_pg
        csv_name = args.csv_out or "classie_evaluations.csv"
        print(f"Starting resumable range scrape: pages {start_pg}..{end_pg} -> {csv_name}")
        scraper.scrape_range_to_csv(start_pg, end_pg, csv_filename=csv_name)
        print("Range scrape finished (or checkpoint saved). See classie_evaluations.csv and scrape_progress.json")
        return

    # Decide pages/format: prefer CLI args, otherwise interactive prompts
    if args.pages is not None:
        pages = args.pages
    else:
        pages = _prompt_int("How many pages to scrape? (default: 3): ", 3)

    if args.format:
        fmt = args.format
    else:
        fmt = input("Output format (csv/json/both, default: csv): ").strip().lower() or "csv"
        if fmt not in ("csv", "json", "both"):
            print("Unknown format, defaulting to csv")
            fmt = "csv"

    print(f"\nStarting scrape: {pages} pages, {fmt} format\n")
    start = time.time()
    data = scraper.scrape_multiple_pages(num_pages=pages, output_format=fmt)
    elapsed = time.time() - start
    print("\n" + "=" * 60)
    print(f"Scraping complete! Total courses: {len(data)}")
    if fmt in ("csv", "both"):
        print("✓ CSV saved to classie_evaluations.csv")
    if fmt in ("json", "both"):
        print("✓ JSON saved to classie_evaluations.json")
    print(f"✓ Done! ({elapsed:.1f}s total). Check scraper.log for detailed logs.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nInterrupted by user. Exiting.")
    except Exception as e:
        logger.error(f"Fatal error: {e}")
