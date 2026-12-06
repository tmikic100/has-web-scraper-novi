"""Serves docs/ locally for development, with caching disabled so the
browser always picks up edited JS/HTML. Usage: py -m tools.serve_docs [port]"""
import functools
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class NoCacheHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()


port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
handler = functools.partial(NoCacheHandler, directory=str(Path(__file__).resolve().parent.parent / 'docs'))
print(f'Serving docs/ at http://127.0.0.1:{port}')
ThreadingHTTPServer(('127.0.0.1', port), handler).serve_forever()
