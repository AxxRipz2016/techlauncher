import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from techlauncher import LauncherError, browser_exp


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(403)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(b'<html><head><title>hidden</title></head><body><h1>Blocked</h1><a href="/help">Help</a><script>hidden</script></body></html>')


class BrowserExperimentTest(unittest.TestCase):
    def test_http_errors_show_body_and_links(self):
        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            page = browser_exp.fetch(base)
            self.assertEqual(page.status, 403)
            parts = browser_exp.render(page)
            self.assertIn(("Help", base + "/help"), parts)
            self.assertIn("Blocked", "".join(text for text, _ in parts))
            self.assertNotIn("hidden", "".join(text for text, _ in parts))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_url_rejects_credentials_and_unsupported_scheme(self):
        for value in ("http://user:pass@example.com", "file:///etc/passwd", "https://example.com:bad"):
            with self.assertRaises(LauncherError):
                browser_exp.checked_url(value)
