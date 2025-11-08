from types import SimpleNamespace
import json
import sys, os
# Ensure project root is on sys.path so we can import classie_scraper
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from classie_scraper import ClassieEvalsScraper

# Minimal sample HTML matching the structure provided by the user
html = '''
<html><head><title>Sample</title></head><body>
  <h1 class="centered animated fadeInDown white">AAS102-01
    Summer 2015
    LEC</h1>
  <h2>EASTERN RELIGIONS</h2>
  <h3>Mary Diaz</h3>

  <div class="col-sm-12 col-lg-6">
    <h4 class="section-heading">Hours Spent Weekly Studying Outside Class</h4>
    <strong>Mean:</strong>
    4.00
    <strong>Standard Deviation:</strong>
    0.00
    <strong>Responses</strong>
    1
    <br>
  </div>

  <h4 class="section-heading">Overall, Students Give This Course a Grade of (A-F):</h4>
  <strong>Mean:</strong>
  B
  <strong>Standard Deviation:</strong>
  0.00
  <strong>Responses</strong>
  1

  <h3 class="section-heading">What was valuable about this course?</h3>
  <ul><li>Definitely learned a lot!</li></ul>

</body></html>
'''

scraper = ClassieEvalsScraper(debug=True)
# Monkeypatch session.get to return our sample HTML
scraper.session.get = lambda url, timeout=15: SimpleNamespace(text=html, status_code=200, url=url, headers={}, raise_for_status=lambda: None)

result = scraper.scrape_course_details('https://classie-evals.stonybrook.edu/Section/details/AAS/102/01/LEC/1156/65497')
print(json.dumps(result, indent=2, ensure_ascii=False))
