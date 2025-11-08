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
from http.cookiejar import MozillaCookieJar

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

    def __init__(self, cookies_path: str = None, debug: bool = False):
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
                        debug_path = os.path.join(os.getcwd(), "debug_auth.html")
                        with open(debug_path, "w", encoding="utf-8") as fh:
                            fh.write(text)
                        logger.info(f"Wrote debug HTML to {debug_path}")
                        logger.info(f"Session cookies: {self.session.cookies.get_dict()}")
                    except Exception as e:
                        logger.warning(f"Failed to write debug auth HTML: {e}")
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
                m = re.search(rf"(?i)(?:{label_regex}).{{0,150}}", text)
                if not m:
                    return {}
                excerpt = m.group(0)
                    mean_m = re.search(r"Mean[:\s]*([0-9]+\.[0-9]+|[0-9]+|[A-F][+-]?)", excerpt, re.IGNORECASE)
                std_m = re.search(r"(Std Dev|Std\. Dev|Standard Deviation)[:\s]*([0-9]+\.[0-9]+|[0-9]+)", excerpt, re.IGNORECASE)
                resp_m = re.search(r"(Responses|Number responded|N)[:\s]*([0-9]+)", excerpt, re.IGNORECASE)
                out: Dict[str, Any] = {}
                if mean_m:
                    out["mean"] = str(mean_m.group(1))
                if std_m:
                    out["std_dev"] = std_m.group(2)
                if resp_m:
                    out["responses"] = int(resp_m.group(2))
                return out

            overall_candidates = [r"Overall Course Grade", r"Overall Grade", r"Course grade", r"Grade distribution"]
            for cand in overall_candidates:
                data = find_metrics_near(cand)
                if data:
                    metrics["overall_grade"].update(data)
                    break

            data = find_metrics_near(r"Study hours|How many hours")
            if data:
                metrics["study_hours"].update(data)

            data = find_metrics_near(r"Attendance|Class attendance")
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
            if h1:
                title_text = h1.get_text(strip=True)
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
                href = a["href"]
                if "/Section/details/" in href:
                    full = href if href.startswith("http") else requests.compat.urljoin(BASE_URL, href)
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
    print("=" * 60)
    print("CLASSIE EVALUATIONS SCRAPER v1.0")
    print("=" * 60)
    scraper = ClassieEvalsScraper()

    print("Checking authentication...")
    authed = scraper.check_authentication()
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

    pages = _prompt_int("How many pages to scrape? (default: 3): ", 3)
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
