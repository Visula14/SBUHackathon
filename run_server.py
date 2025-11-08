#!/usr/bin/env python3
"""Simple helper to run a static HTTP server serving the `web/` folder.

Usage:
  python run_server.py 8000

Then open http://localhost:8000 in your browser.
"""
import http.server
import socketserver
import sys
from pathlib import Path

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
ROOT = Path(__file__).resolve().parent / 'web'
print(f"Serving {ROOT} on http://localhost:{PORT}")
handler = http.server.SimpleHTTPRequestHandler
import os
os.chdir(str(ROOT))
with socketserver.TCPServer(('', PORT), handler) as httpd:
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print('\nServer stopped')
