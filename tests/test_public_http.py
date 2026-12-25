"""Public HTTP transport tests. No DNS or external traffic needed."""

import io
import json
import os
import subprocess
import sys
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

import public_http as http
from errors import ReaderError

URL = "https://www.example.org/p?q=a%20b"
IP = "93.184.216.34"


def records(*addresses):
    return [(None, None, None, None, (ip, 443)) for ip in addresses]


class PublicHTTPTests(unittest.TestCase):
    def setUp(self):
        dns = patch("public_http.socket.getaddrinfo", return_value=records(IP))
        self.dns = dns.start()
        self.addCleanup(dns.stop)
        self.sent = Mock()

    def fetch(self, tool="python", url=URL, method="GET", timeout=4, headers=None):
        return http.fetch(
            tool, method, url, timeout=timeout, headers=headers or {}, on_send=self.sent
        )

    def test_no_credentials_local_hosts_private_ips_or_bad_ports(self):
        for url in (
            "file:///tmp/notes",
            "ftp://example.org/",
            "http://localhost",
            "http://printer.local",
            "https://service.internal",
            "https://user:pass@www.example.org/",
            "https://a.com:8443/",
            "https://a.com:80/",
            "https://a.com\r\nBad: x/",
            "http://%31%32%37.0.0.1/",
            "http://example.org\\@localhost/",
            "http://127.0.0.1/",
            "http://127.1/",
            "http://2130706433",
            "http://0x7f000001/",
            "http://[::1]",
            "http://[::ffff:127.0.0.1]",
            "http://[64:ff9b::7f00:1]",
            "http://[fe80::1%25eth0]/",
            "https://[2002:7f00:1::]/",
            "https://[2001:db8::1]/",
            "https://169.254.169.254/",
            "https://168.63.129.16/",
            "http://224.0.0.1/",
            "https://100.64.0.1/",
            "http://10.1.2.3/",
            "http://[ff00::]/",
            "https://192.168.0.1/",
        ):
            with self.subTest(url=url), self.assertRaises(ReaderError):
                self.fetch(url=url)
        self.dns.assert_not_called()
        self.sent.assert_not_called()

    def test_defense_in_depth_on_methods_timeouts_and_headers(self):
        for fields in [
            dict(tool="shell"),
            dict(method="POST"),
            dict(timeout=True),
            dict(timeout=11),
            dict(timeout=float("nan")),
            dict(headers={"User-Agent": "safe\nHost: x"}),
            dict(headers={"accept": "text/plain", "Accept": "text/html"}),
            dict(headers={"Host": "example.org"}),
            dict(headers={"Cookie": "secret"}),
            dict(headers={"Authorization": "private"}),
            dict(headers={"X-Test": "value"}),
        ]:
            with self.subTest(fields=fields), self.assertRaises(ReaderError):
                self.fetch(**fields)
        self.dns.assert_not_called()
        self.sent.assert_not_called()

    def test_reject_bad_dns_even_with_other_valid_answers(self):
        for answer in [
            (),
            (IP, "127.0.0.1"),
            (IP, "::1"),
            (IP, "192.168.1.1", "198.18.0.1"),
            ("100.64.0.2",),
        ]:
            self.dns.return_value = records(*answer)
            with self.subTest(answer=answer), self.assertRaises(ReaderError):
                self.fetch()
        self.sent.assert_not_called()

    def test_timeout_during_resolution_never_contacts_the_target(self):
        stop = threading.Event()

        def slow(*args, **kwargs):
            stop.wait(timeout=3)
            return records(IP)

        self.dns.side_effect = slow
        try:
            with self.assertRaisesRegex(ReaderError, "超时"):
                self.fetch(timeout=0.01)
        finally:
            stop.set()
        self.sent.assert_not_called()

    def test_synthetic_dns_is_never_a_destination(self):
        self.dns.return_value = records("198.18.0.1", "2001:2::53")
        with self.assertRaisesRegex(ReaderError, "DNS"):
            self.fetch()
        self.sent.assert_not_called()
        self.dns.return_value = records("198.18.0.1", IP, "2001:2::53")
        self.assertEqual(http._pin("www.example.org", 443), IP)

    @patch("public_http.subprocess.run")
    def test_requests_isolated_pinned_input_and_no_retry(self, run):
        run.return_value = subprocess.CompletedProcess(
            [], 0, b'[200, {"Content-Type": "text/plain"}]\nHello'
        )
        with patch.dict(
            os.environ, {"HTTPS_PROXY": "private", "SSLKEYLOGFILE": "private"}
        ):
            status, headers, data = self.fetch(headers={"accept": "text/plain"})
        self.assertEqual(
            (status, headers, data), (200, {"Content-Type": "text/plain"}, b"Hello")
        )
        self.dns.assert_called_once()
        self.sent.assert_called_once_with()
        args = run.call_args.args[0]
        opts = run.call_args.kwargs
        self.assertIn("-IB", args)
        self.assertNotIn("www.example.org", str(args))
        self.assertNotIn("HTTPS_PROXY", opts["env"])
        self.assertNotIn("SSLKEYLOGFILE", opts["env"])
        method, scheme, host, ip, path, query, headers, timeout = json.loads(
            opts["input"]
        )
        self.assertEqual(
            (method, scheme, host, ip, path, query),
            ("GET", "https", "www.example.org", IP, "/p", "q=a%20b"),
        )
        self.assertEqual(headers["Accept"], "text/plain")
        self.assertEqual(timeout, opts["timeout"])
        self.assertLessEqual(timeout, 4)

    def test_adapter_checks_identity_and_bounds_undecoded_response(self):
        requests = MagicMock()
        adapter = requests.adapters.HTTPAdapter.return_value
        adapter.poolmanager.connection_pool_kw = {}
        response = adapter.send.return_value.__enter__.return_value
        response.status_code = 302
        response.headers = {"Location": "http://127.0.0.1/", "Set-Cookie": "value"}
        response.raw.read.return_value = b"ok"
        with patch.dict(sys.modules, {"requests": requests}):
            status, headers, data = http._http_adapter(
                "GET", "https", "www.example.org", IP, "/path", "", {}, 3
            )
        self.assertEqual(status, 302)
        self.assertEqual(headers, {"Location": "http://127.0.0.1/"})
        self.assertEqual(data, b"ok")
        requests.Request.assert_called_once_with(
            "GET", f"https://{IP}/path", headers={"Host": "www.example.org"}
        )
        self.assertEqual(
            adapter.poolmanager.connection_pool_kw,
            dict(assert_hostname="www.example.org", server_hostname="www.example.org"),
        )
        self.assertEqual(
            adapter.send.call_args.kwargs,
            dict(stream=True, verify=True, proxies={}, timeout=3),
        )
        adapter.send.assert_called_once()
        response.raw.read.assert_called_once_with(
            http.MAX_BODY + 1, decode_content=False
        )

    @patch("public_http.subprocess.run", side_effect=subprocess.TimeoutExpired([], 2))
    def test_requests_timeout_is_bounded_and_reported(self, run):
        with self.assertRaisesRegex(ReaderError, "超时"):
            self.fetch()
        self.sent.assert_called_once()
        run.assert_called_once()

    @patch("pathlib.Path.is_file", return_value=True)
    @patch("public_http.subprocess.Popen")
    def test_curl_fixed_flags_pinned_address_and_redirect_metadata(self, popen, exists):
        proc = popen.return_value.__enter__.return_value
        proc.stdout = io.BytesIO(
            b"HTTP/1.1 103 Early Hints\r\nLink: test\r\n\r\n"
            b"HTTP/1.1 302 Found\r\nlocation: https://other.org/\r\nSet-Cookie: private\r\n\r\nbody"
        )
        proc.wait.return_value = 0
        with patch.dict(
            os.environ,
            {"HTTP_PROXY": "private", "HOME": "private", "CURL_HOME": "private"},
        ):
            status, headers, body = self.fetch(
                tool="bash", headers={"User-Agent": "example -K sensitive"}
            )
        self.assertEqual(
            (status, headers, body), (302, {"Location": "https://other.org/"}, b"body")
        )
        self.sent.assert_called_once_with()
        self.dns.assert_called_once()
        self.assertNotIn("private", str(popen.call_args.kwargs["env"]))
        self.assertFalse(popen.call_args.kwargs.get("shell"))
        args = popen.call_args.args[0]
        self.assertEqual(args[1], "-q")
        self.assertIn("--globoff", args)
        self.assertEqual(args[args.index("--resolve") + 1], "www.example.org:443:" + IP)
        self.assertIn("User-Agent: example -K sensitive", args)
        self.assertNotIn("-K", args)
        self.assertNotIn("--location", args)
        self.assertEqual(args[-2:], ["--url", URL])

    def test_bounded_body_and_headers(self):
        for headers, body in [
            ({}, b"x" * (http.MAX_BODY + 1)),
            ({"long": "a" * http.MAX_HEADERS}, b""),
            ({"Content-Encoding": "gzip"}, b"data"),
        ]:
            with self.assertRaises(ReaderError):
                http._response(200, headers, body)
