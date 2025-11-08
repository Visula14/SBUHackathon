"""
Classie Evaluation Explorer Scraper
Complete scraper for extracting grades and reviews from Stony Brook evaluations
"""

import requests
import csv
import json
import time
import re
from bs4 import BeautifulSoup
from urllib.parse import urljoin
import logging

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('scraper.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

class ClassieEvalsScraper:
    """Main scraper class for Classie Evaluations"""
    
    BASE_URL = "https://classie-evals.stonybrook.edu/"
    
    def __init__(self):
        """Initialize the scraper"""
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        })
        self.authenticated = False
        
    def check_authentication(self):
        """Check if currently authenticated"""
        try:
            response = self.session.get(self.BASE_URL, timeout=10)
            if 'Course Sections' in response.text or 'AAS102' in response.text:
                logger.info("✓ Successfully authenticated")
                self.authenticated = True
                return True
            else:
                logger.warning("✗ Unable to verify authentication")
                return False
        except Exception as e:
            logger.error(f"✗ Authentication check failed: {e}")
            return False
    
    def extract_grade_distribution(self, soup):
        """Extract grade distribution data"""
        grades = {}
        try:
            tables = soup.find_all('table')
            if tables:
                grade_table = tables[0]
                rows = grade_table.find_all('tr')[1:]
                
                for row in rows:
                    cells = row.find_all('td')
                    if len(cells) >= 2:
                        grade = cells[0].text.strip()
                        count = cells[1].text.strip()
                        if grade and count.isdigit():
                            grades[grade] = int(count)
        except Exception as e:
            logger.warning(f"Error extracting grades: {e}")
        
        return grades
    
    def extract_evaluation_scores(self, soup):
        """Extract evaluation scores"""
        eval_scores = {}
        try:
            text = soup.get_text()
            
            patterns = {
                'overall_grade': r'Overall, Students Give This Course a Grade.*?Mean:\s*([A-F])\s*Standard Deviation:\s*([\d.]+)\s*Responses\s*(\d+)',
                'study_hours': r'Hours Spent Weekly.*?Mean:\s*([\d.]+)\s*Standard Deviation:\s*([\d.]+)\s*Responses\s*(\d+)',
                'attendance': r'Average Student Attendance.*?Mean:\s*([\d.]+)\s*StandardDeviation:\s*([\d.]+)\s*Responses\s*(\d+)'
            }
            
            for key, pattern in patterns.items():
                match = re.search(pattern, text)
                if match:
                    eval_scores[key] = {
                        'mean': match.group(1) if key != 'overall_grade' else match.group(1),
                        'std_dev': match.group(2),
                        'responses': int(match.group(3))
                    }
        except Exception as e:
            logger.warning(f"Error extracting evaluation scores: {e}")
        
        return eval_scores
    
    def extract_student_comments(self, soup):
        """Extract student comments"""
        comments = {'valuable': [], 'improvements': []}
        try:
            text = soup.get_text()
            lines = text.split('\n')
            
            in_valuable = False
            in_improvements = False
            
            for line in lines:
                line_clean = line.strip()
                
                if "What was valuable about this course?" in line:
                    in_valuable = True
                    in_improvements = False
                elif "What could be improved about this course?" in line:
                    in_valuable = False
                    in_improvements = True
                elif line_clean and len(line_clean) > 15 and not line_clean.startswith('Filter'):
                    if in_valuable:
                        comments['valuable'].append(line_clean)
                    elif in_improvements:
                        comments['improvements'].append(line_clean)
        except Exception as e:
            logger.warning(f"Error extracting comments: {e}")
        
        return comments
    
    def scrape_course_details(self, course_url):
        """Scrape a single course detail page"""
        try:
            response = self.session.get(course_url, timeout=15)
            response.raise_for_status()
            soup = BeautifulSoup(response.content, 'html.parser')
            
            title_elem = soup.find('h1')
            title = title_elem.text.strip() if title_elem else "Unknown"
            
            course_code = "N/A"
            course_name = "N/A"
            if title:
                parts = title.split('\n')
                if len(parts) > 0:
                    course_code = parts[0].strip()
                if len(parts) > 1:
                    course_name = parts[1].strip()
            
            grades = self.extract_grade_distribution(soup)
            evaluations = self.extract_evaluation_scores(soup)
            comments = self.extract_student_comments(soup)
            
            total_students = sum(grades.values()) if grades else 0
            
            return {
                'url': course_url,
                'course_code': course_code,
                'course_name': course_name,
                'total_students': total_students,
                'grades': grades,
                'evaluations': evaluations,
                'valuable_comments': comments['valuable'][:5],
                'improvement_comments': comments['improvements'][:5],
                'num_valuable_comments': len(comments['valuable']),
                'num_improvement_comments': len(comments['improvements'])
            }
        except Exception as e:
            logger.error(f"Error scraping {course_url}: {e}")
            return None
    
    def get_course_links(self, page_num=1):
        """Get all course links from a listing page"""
        page_url = f"{self.BASE_URL}?currentTerm=ALL&page={page_num}"
        try:
            response = self.session.get(page_url, timeout=15)
            response.raise_for_status()
            soup = BeautifulSoup(response.content, 'html.parser')
            
            links = []
            for link in soup.find_all('a', href=True):
                href = link['href']
                if '/Section/details/' in href:
                    full_url = urljoin(self.BASE_URL, href)
                    links.append(full_url)
            
            return links
        except Exception as e:
            logger.error(f"Error getting course links from page {page_num}: {e}")
            return []
    
    def scrape_multiple_pages(self, num_pages=3, output_format='csv'):
        """Scrape multiple pages of courses"""
        if not self.authenticated:
            if not self.check_authentication():
                logger.error("Not authenticated. Cannot proceed.")
                return []
        
        all_data = []
        
        for page in range(1, num_pages + 1):
            logger.info(f"\n{'='*60}")
            logger.info(f"Scraping page {page}/{num_pages}")
            logger.info(f"{'='*60}")
            
            course_links = self.get_course_links(page)
            logger.info(f"Found {len(course_links)} courses on page {page}")
            
            for i, link in enumerate(course_links, 1):
                logger.info(f"[{i}/{len(course_links)}] Scraping: {link}")
                
                course_data = self.scrape_course_details(link)
                if course_data:
                    all_data.append(course_data)
                    logger.info(f"✓ Scraped {course_data['course_code']}")
                
                time.sleep(0.5)
            
            if page < num_pages:
                logger.info("Waiting before next page...")
                time.sleep(2)
        
        logger.info(f"\n{'='*60}")
        logger.info(f"Scraping complete! Total courses: {len(all_data)}")
        logger.info(f"{'='*60}")
        
        if output_format in ['csv', 'both']:
            self.save_to_csv(all_data)
        
        if output_format in ['json', 'both']:
            self.save_to_json(all_data)
        
        return all_data
    
    def save_to_csv(self, data, filename='classie_evaluations.csv'):
        """Save scraped data to CSV"""
        try:
            with open(filename, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                
                writer.writerow([
                    'Course Code',
                    'Course Name',
                    'URL',
                    'Total Students',
                    'Grade A Count',
                    'Grade A- Count',
                    'Grade B+ Count',
                    'Valuable Comments',
                    'Improvement Comments',
                    'Overall Grade Mean',
                    'Study Hours Mean',
                    'Attendance Mean'
                ])
                
                for course in data:
                    grades = course['grades']
                    evals = course['evaluations']
                    
                    writer.writerow([
                        course['course_code'],
                        course['course_name'],
                        course['url'],
                        course['total_students'],
                        grades.get('A', 0),
                        grades.get('A-', 0),
                        grades.get('B+', 0),
                        course['num_valuable_comments'],
                        course['num_improvement_comments'],
                        evals.get('overall_grade', {}).get('mean', 'N/A'),
                        evals.get('study_hours', {}).get('mean', 'N/A'),
                        evals.get('attendance', {}).get('mean', 'N/A')
                    ])
            
            logger.info(f"✓ CSV saved to {filename}")
        except Exception as e:
            logger.error(f"✗ Error saving CSV: {e}")
    
    def save_to_json(self, data, filename='classie_evaluations.json'):
        """Save scraped data to JSON"""
        try:
            with open(filename, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            
            logger.info(f"✓ JSON saved to {filename}")
        except Exception as e:
            logger.error(f"✗ Error saving JSON: {e}")


def main():
    """Main execution"""
    print("\n" + "="*60)
    print("CLASSIE EVALUATIONS SCRAPER v1.0")
    print("="*60 + "\n")
    
    scraper = ClassieEvalsScraper()
    
    print("Checking authentication...")
    if not scraper.check_authentication():
        print("\n⚠ WARNING: Not authenticated!")
        print("You MUST be logged into Stony Brook first:")
        print("1. Open https://classie-evals.stonybrook.edu/")
        print("2. Log in with your NetID")
        print("3. Keep browser open and run this script")
        return
    
    num_pages = input("\nHow many pages to scrape? (default: 3): ").strip() or "3"
    try:
        num_pages = int(num_pages)
    except:
        num_pages = 3
    
    output_format = input("Output format (csv/json/both, default: csv): ").strip() or "csv"
    if output_format not in ['csv', 'json', 'both']:
        output_format = 'csv'
    
    print(f"\nStarting scrape: {num_pages} pages, {output_format} format\n")
    
    scraper.scrape_multiple_pages(num_pages, output_format)
    
    print("\n✓ Done! Check classie_evaluations.csv or .json for results.")


if __name__ == "__main__":
    main()
