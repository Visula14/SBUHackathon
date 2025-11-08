# Troubleshooting

PROBLEM 1: "✗ Unable to verify authentication"
- SOLUTION:
  - Open https://classie-evals.stonybrook.edu/ and log in with your NetID.
  - If the script still cannot verify, export cookies from your browser (Netscape format 'cookies.txt') and place in the project root.
  - Rerun the script.

PROBLEM 2: "Connection timeout error"
- SOLUTION:
  - Check internet connection.
  - The site may be down; try later.
  - Increase timeout values in `classie_scraper.py` (session.get(..., timeout=30)).

PROBLEM 3: No data in CSV/JSON
- SOLUTION:
  - Check `scraper.log` for parsing errors.
  - Verify listing pages contain links and that selectors still match site markup.
  - Try scraping a single page first.

PROBLEM 4: "Module not found" error
- SOLUTION:
  - Activate virtualenv and run `pip install -r requirements.txt`.
  - Verify installed packages using `pip list`.

PROBLEM 5: Scraper is very slow
- SOLUTION:
  - Throttling is intentional (0.5s between courses, 2s between pages).
  - Reduce delays in the script only if you have permission from the site owner.

PROBLEM 6: CSV file already exists - Overwrite?
- SOLUTION:
  - The script will overwrite existing files. Backup old files manually if needed.

PROBLEM 7: Parsing broken after site redesign
- SOLUTION:
  - Update parsing functions in `classie_scraper.py`:
    - `extract_grade_distribution`
    - `extract_evaluation_scores`
    - `extract_student_comments`
  - Add new sample HTML and refine selectors.
