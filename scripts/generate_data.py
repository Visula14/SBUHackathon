#!/usr/bin/env python3
"""generate_data.py

Read `classie_evaluations.csv` and produce `web/data.json` with aggregated per-course stats.

Grouping: (course_name, professor) — professor is heuristically extracted from
student comments (searching for 'Prof.', 'Professor', 'Dr.').

Usage: python scripts/generate_data.py
"""
import csv
import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
CSV = BASE / 'classie_evaluations.csv'
OUT = BASE / 'web' / 'data.json'

# Matches "Prof. Smith", "Professor Smith", "Dr. Alice" -> captures the name
PROF_RE = re.compile(r"\b(?:Prof(?:essor)?|Dr)\.?\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)")


def parse_float(v):
    if v is None or v == "":
        return None
    try:
        return float(str(v).strip())
    except Exception:
        return None


def extract_professor(texts):
    """Return the most common professor-like name found in texts, or 'Unknown'."""
    counts = {}
    for t in texts:
        if not t:
            continue
        for m in PROF_RE.finditer(t):
            name = m.group(1).strip()
            counts[name] = counts.get(name, 0) + 1
    if not counts:
        return 'Unknown'
    return max(counts.items(), key=lambda kv: kv[1])[0]


def main():
    if not CSV.exists():
        print(f"CSV not found: {CSV}")
        return

    # First pass: aggregate by course name, collect comment fragments for professor extraction
    agg = {}
    with CSV.open(newline='', encoding='utf-8') as fh:
        reader = csv.DictReader(fh)
        for r in reader:
            name = (r.get('Course Name') or '').strip()
            if not name:
                continue

            study = parse_float(r.get('StudyHours Mean') or '')
            valuable = r.get('Valuable Comments') or ''
            improvement = r.get('Improvement Comments') or ''
            total_students = None
            try:
                total_students = int(r.get('Total Students') or 0)
            except Exception:
                total_students = None

            rec = agg.setdefault(name, {
                'study_hours_vals': [],
                'valuable_fragments': [],
                'improvement_fragments': [],
                'total_valuable': 0,
                'total_improvement': 0,
                'sample_urls': [],
                'total_students': []
            })

            if study is not None:
                rec['study_hours_vals'].append(study)

            if valuable.strip():
                parts = [c.strip() for c in valuable.split(' | ') if c.strip()]
                rec['total_valuable'] += len(parts)
                rec['valuable_fragments'].extend(parts)

            if improvement.strip():
                parts2 = [c.strip() for c in improvement.split(' | ') if c.strip()]
                rec['total_improvement'] += len(parts2)
                rec['improvement_fragments'].extend(parts2)

            url = r.get('URL') or ''
            if url and url not in rec['sample_urls']:
                rec['sample_urls'].append(url)

            if total_students:
                rec['total_students'].append(total_students)

    # Second pass: for each course name, determine professor and build grouped records
    out = {'courses': []}
    for course_name, v in agg.items():
        combined_texts = v['valuable_fragments'] + v['improvement_fragments']
        professor = extract_professor(combined_texts)

        avg_study = None
        if v['study_hours_vals']:
            avg_study = sum(v['study_hours_vals']) / len(v['study_hours_vals'])

        avg_students = None
        if v['total_students']:
            avg_students = sum(v['total_students']) / len(v['total_students'])

        out['courses'].append({
            'course_name': course_name,
            'professor': professor,
            'avg_study_hours': avg_study,
            'total_valuable': v['total_valuable'],
            'total_improvement': v['total_improvement'],
            'sample_url': v['sample_urls'][0] if v['sample_urls'] else '',
            'avg_total_students': avg_students
        })

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open('w', encoding='utf-8') as fh:
        json.dump(out, fh, indent=2, ensure_ascii=False)
    print(f"Wrote: {OUT} (courses: {len(out['courses'])})")


if __name__ == '__main__':
    main()
