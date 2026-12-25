"""Check local media leases and authenticated, seekable playback with synthetic bytes."""

import http.client
import os
import secrets
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from errors import ReaderError
from media_source import MEDIA_TYPES, MediaFile
from reader import Handler, ReaderServer, parse_args
from workspace import Workspace


class LocalMedia(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "state"
        self.path = self.root / "课堂 01.MP4"
        self.content = bytes(range(256)) * 1280
        self.path.write_bytes(self.content)

    def test_autodetect_extensions(self):
        for extension in MEDIA_TYPES:
            self.assertTrue(parse_args(["video" + extension.upper()]).workspace)
        self.assertEqual(MEDIA_TYPES[".webm"], "video/webm")
        self.assertEqual(MEDIA_TYPES[".weba"], "audio/webm")

    def test_immutable_source_and_portable_sidecar_identity(self):
        doc = MediaFile(self.path, self.data)
        self.addCleanup(doc.close)
        self.assertEqual((doc.format, doc.mime, doc.text), ("video", "video/mp4", ""))
        with self.assertRaises(ReaderError):
            MediaFile(self.path, self.data)
        with doc.open_stream() as a, doc.open_stream() as b:
            a.seek(120000)
            self.assertEqual(a.read(10), self.content[120000:120010])
            self.assertEqual(b.read(10), self.content[:10])
        copied = self.root / "other.mp4"
        copied.write_bytes(self.content)
        other = MediaFile(copied, self.data)
        self.addCleanup(other.close)
        self.assertNotEqual(other.doc_id, doc.doc_id)
        self.assertEqual(other.fingerprint, doc.fingerprint)
        other.close()
        with self.assertRaises(ReaderError):
            other.open_stream()
        copied.replace(self.path)
        with self.assertRaises(ReaderError):
            doc.assert_current()
        with self.assertRaises(ReaderError):
            doc.open_stream()
        doc.close()
        self.path.write_bytes(self.content[:-1] + b"X")
        new = MediaFile(self.path, self.data)
        self.addCleanup(new.close)
        self.assertNotEqual(new.fingerprint, doc.fingerprint)

    def test_path_and_handle_clocks_are_compared_separately(self):
        # A Windows path lookup and a file handle can disagree on timestamps
        # for an unchanged media file that has previously been overwritten.
        fstat = os.fstat
        offset = 100

        def handle_stat(fd):
            info = fstat(fd)
            return Mock(
                st_mode=info.st_mode,
                st_nlink=info.st_nlink,
                st_file_attributes=getattr(info, "st_file_attributes", 0),
                st_dev=info.st_dev,
                st_ino=info.st_ino,
                st_size=info.st_size,
                st_mtime_ns=info.st_mtime_ns,
                st_ctime_ns=info.st_ctime_ns + offset,
            )

        with patch("media_source.os.fstat", side_effect=handle_stat):
            doc = MediaFile(self.path, self.data)
            self.addCleanup(doc.close)
            with doc.open_stream() as stream:
                self.assertEqual(stream.read(12), self.content[:12])
            offset += 1
            with self.assertRaises(ReaderError):
                doc.open_stream()

    def test_reject_links_and_directories(self):
        folder = self.root / "fake.mov"
        folder.mkdir()
        with self.assertRaises(ReaderError):
            MediaFile(folder, self.data)
        link = self.root / "link.mp4"
        try:
            link.symlink_to(self.path)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks unavailable")
        with self.assertRaises(ReaderError):
            MediaFile(link, self.data)


class MediaProtocol(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.path = root / "录音.wav"
        self.content = bytes(range(256)) * 1291
        self.path.write_bytes(self.content)
        self.reader = Workspace([self.path], root / "state")
        self.addCleanup(self.reader.close)
        self.doc = self.reader.view()["documents"][0]
        self.url = self.doc["mediaUrl"]
        server = ReaderServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        server.reader = self.reader
        server.auth = secrets.token_urlsafe(32).encode()
        self.port = server.server_port
        self.cookie = f"ww_reader_{self.port}={server.auth.decode()}"
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def fetch(self, path=None, method="GET", **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            headers.setdefault("Cookie", self.cookie)
            conn.request(method, path or self.url, headers=headers)
            response = conn.getresponse()
            return response.status, response.read(), response.headers
        finally:
            conn.close()

    def test_cookie_and_ticket_or_page_token_required(self):
        self.assertNotIn(self.reader.token, self.url)
        self.assertNotIn(self.path.name, self.url)
        self.assertEqual(self.fetch(Cookie="")[0], 403)
        self.assertEqual(self.fetch(Origin="https://example.invalid")[0], 403)
        bare = self.url.split("?")[0]
        self.assertEqual(self.fetch(bare)[0], 403)
        self.assertEqual(self.fetch(bare, **{"X-Reader": self.reader.token})[0], 200)
        self.assertEqual(self.fetch(self.url + "wrong")[0], 403)
        self.assertEqual(self.fetch(self.url.replace("/0?", "/1?"))[0], 403)
        self.assertEqual(self.fetch(method="HEAD", Cookie="")[:2], (403, b""))
        self.reader.action(
            dict(
                action="close",
                documentId=self.doc["documentId"],
                opened=self.doc["opened"],
                base=self.doc["version"],
            )
        )
        self.reader.open_file(self.path)
        self.assertEqual(self.fetch()[0], 409)

    def test_full_read_head_csp_and_disk_conflict(self):
        _, _, headers = self.fetch("/")
        self.assertIn(
            "media-src 'self' data: blob:", headers["Content-Security-Policy"]
        )
        status, body, headers = self.fetch(method="HEAD")
        self.assertEqual((status, body), (200, b""))
        self.assertEqual(int(headers["Content-Length"]), len(self.content))
        self.assertEqual(headers["Accept-Ranges"], "bytes")
        self.assertEqual(headers["Content-Type"], "audio/wav")
        self.assertEqual(self.fetch()[:2], (200, self.content))
        self.path.write_bytes(b"changed")
        self.assertEqual(self.fetch(Range="bytes=0-3")[0], 409)

    def test_byte_ranges_and_unsatisfiable_requests(self):
        size = len(self.content)
        for value, start, stop in (
            ("0-1", 0, 2),
            ("123456-256789", 123456, 256790),
            ("322222-", 322222, size),
            ("-512", size - 512, size),
            ("-999999", 0, size),
            ("500-999999", 500, size),
        ):
            status, data, headers = self.fetch(Range="bytes=" + value)
            self.assertEqual(status, 206)
            self.assertEqual(data, self.content[start:stop])
            self.assertEqual(int(headers["Content-Length"]), stop - start)
            self.assertEqual(
                headers["Content-Range"], f"bytes {start}-{stop - 1}/{size}"
            )
        for value in ("-0", "9-4", f"{size}-", "0-1,3-4", "-", "bad"):
            status, data, headers = self.fetch(Range="bytes=" + value)
            self.assertEqual((status, data), (416, b""))
            self.assertEqual(headers["Content-Range"], f"bytes */{size}")
