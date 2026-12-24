"""Run the local protocol on an ephemeral loopback port with synthetic content."""

import http.client
import json
import secrets
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from document import ROOT
from reader import Handler, Reader


class Protocol(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)
        self.reader = Reader(ROOT / "examples" / "demo.json", data)
        self.addCleanup(self.reader.close)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        server.reader = self.reader
        server.keyfile = data / "entry"
        self.entry = "/start/" + secrets.token_urlsafe(32)
        server.keyfile.write_text(self.entry[7:])
        server.auth = secrets.token_urlsafe(32).encode()
        server.entry_lock = threading.Lock()
        self.port = server.server_port
        self.origin = f"http://127.0.0.1:{self.port}"
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.headers = {}

    def fetch(self, path, data=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            conn.request(
                "POST" if data is not None else "GET",
                path,
                json.dumps(data) if data is not None else None,
                self.headers,
            )
            response = conn.getresponse()
            return response.status, response.read(), response.headers
        finally:
            conn.close()

    def login(self):
        status, _, headers = self.fetch(self.entry)
        self.assertEqual(status, 303)
        self.headers["Cookie"] = headers["Set-Cookie"].split(";")[0]

    def test_same_cookie_old_tab_does_not_get_new_document(self):
        self.assertEqual(self.fetch("/")[0], 403)
        self.login()
        self.assertEqual(self.fetch("/")[0], 200)
        url = "/updates?since=-1"
        self.assertEqual(self.fetch(url)[0], 403)
        self.headers["X-Reader"] = "previous-page"
        self.assertEqual(self.fetch(url)[0], 403)
        self.headers["X-Reader"] = self.reader.token
        self.assertEqual(self.fetch(url)[0], 200)
        self.headers.clear()
        self.assertEqual(self.fetch(self.entry)[0], 403)

    def test_settings_require_login_and_origin(self):
        self.assertNotEqual(self.fetch("/prompts")[0], 200)
        self.login()
        status, body, _ = self.fetch("/prompts")
        self.assertEqual(status, 200)
        self.assertIn(self.reader.token.encode(), body)
        template = self.reader.templates.entries()[0]
        action = dict(
            action="template", name="common", text="只用短句", rev=template["rev"]
        )
        self.headers.update(
            {
                "Content-Type": "application/json",
                "X-Reader": self.reader.token,
                "Origin": "https://example.invalid",
            }
        )
        self.assertEqual(self.fetch("/action", action)[0], 403)
        self.headers["Origin"] = self.origin
        status, body, _ = self.fetch("/action", action)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["text"], "只用短句")
        self.assertEqual(self.fetch("/action", action)[0], 422)
