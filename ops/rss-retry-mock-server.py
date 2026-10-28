#!/usr/bin/env python3
"""Local mock HTTP server for RSS collector retry/dead-letter validation.

Never targets a real external site. Bound only to the internal Docker
network used by the shadow pipeline (see rss-retry-deadletter-test.sh).
"""
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VALID_FEED = b"""<?xml version="1.0"?>
<rss><channel>
<item><title>Mock OK</title><link>http://mock/ok/1</link><pubDate>Mon, 01 Jan 2026 00:00:00 GMT</pubDate></item>
</channel></rss>"""

MALFORMED = b"<rss><channel><item><title>Broken<link>http://mock/broken"

EMPTY_FEED = b"<?xml version=\"1.0\"?><rss><channel></channel></rss>"

NO_URL_ITEM = b"""<rss><channel><item><title>No URL here</title><pubDate>Mon</pubDate></item></channel></rss>"""

NO_TITLE_ITEM = b"""<rss><channel><item><link>http://mock/no-title/1</link><pubDate>Mon</pubDate></item></channel></rss>"""

BAD_ENCODING = b"<rss><channel><item><title>\xff\xfe broken bytes</title><link>http://mock/bad-enc/1</link></item></channel></rss>"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[mock] {self.address_string()} {fmt % args}")

    def _send(self, code, body, content_type="application/rss+xml"):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.rstrip("/")
        if path == "/ok":
            self._send(200, VALID_FEED)
        elif path == "/malformed":
            self._send(200, MALFORMED)
        elif path == "/empty":
            self._send(200, EMPTY_FEED)
        elif path == "/no-url-item":
            self._send(200, NO_URL_ITEM)
        elif path == "/no-title-item":
            self._send(200, NO_TITLE_ITEM)
        elif path == "/bad-encoding":
            self._send(200, BAD_ENCODING)
        elif path == "/http-500":
            self._send(500, b"internal error")
        elif path == "/timeout":
            time.sleep(30)  # collector's CURLOPT_TIMEOUT is 12s; this must trip it
            self._send(200, VALID_FEED)
        elif path == "/oversized":
            # collector caps at 5 MiB (CURLOPT_MAXFILESIZE_LARGE); send 6 MiB.
            self._send(200, b"<rss><channel>" + b"<!-- pad -->" * 550000 + b"</channel></rss>")
        else:
            self._send(404, b"not found")


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", 8099), Handler)
    print("[mock] listening on :8099")
    server.serve_forever()
