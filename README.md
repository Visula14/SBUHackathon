# Classie Evaluation Explorer Scraper

Generate course evaluation grades, ratings, and student reviews from
https://classie-evals.stonybrook.edu/ (Stony Brook University).

IMPORTANT: The site requires a valid NetID-authenticated browser session. This
project does not provide authentication; follow the Authentication Notes below.

## Features
- Scrape course listing pages and collect course detail links
- Parse grade distributions, evaluation metrics, and free-text student comments
- Save output as CSV, JSON, and log details to `scraper.log`
- Respectful throttling between requests

## Requirements
- Python 3.7+
- See `requirements.txt` for exact package versions

## Installation
1. Create a virtualenv:
```powershell
python -m venv venv
.\venv\Scripts\Activate
pip install -r requirements.txt
```

2. (Optional) Export your browser cookies (Netscape 'cookies.txt') and place in project root.

## Quick Start
1. Ensure you're logged into https://classie-evals.stonybrook.edu/ in your browser.
2. Optionally export cookies to `cookies.txt` in the project folder.
3. Run the scraper:
```powershell
python classie_scraper.py
```
4. Follow the interactive prompts (pages, output format).
5. Open `classie_evaluations.csv` or `classie_evaluations.json`.

## Usage (detailed)
- The script checks authentication heuristically, then asks for number of pages
  to scrape and output format (csv/json/both). It scrapes each course detail
  link found, throttling between requests, then saves results.

## Output Files
- `classie_evaluations.csv` — row per course (see header in code)
- `classie_evaluations.json` — full JSON array of course objects
- `scraper.log` — detailed log with timestamps

## Troubleshooting
See `TROUBLESHOOTING.md` for common issues and fixes.

## Authentication Notes
- The site uses NetID; log in with your browser.
- Export cookies using a browser extension as `cookies.txt` (Netscape format) and
  place it in this folder. The script will attempt to load that file on startup.

## Code Structure
- `classie_scraper.py` — main script with `ClassieEvalsScraper` class
- `requirements.txt` — pinned dependencies
- `sample_listing.html`, `sample_detail.html` — sample HTML inputs
- `sample_output.csv`, `sample_output.json` — sample outputs
- `SETUP_GUIDE.txt`, `TROUBLESHOOTING.md` — docs

## Notes
- Respect the site's terms of use. Do not run abusive scraping at scale.
