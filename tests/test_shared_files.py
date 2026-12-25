"""Host-side grants, bounded file exchange and stale protection."""

import hashlib
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from errors import ReaderError
from shared_files import MAX_BYTES, SharedFolder, default_folder


class SharedFilesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.path = self.base / "临时 共享"
        self.path.mkdir()
        self.external = self.base / "private.txt"
        self.external.write_bytes(b"private")
        self.folder = SharedFolder(self.path)

    def test_private_default_does_not_grant_other_temp_files(self):
        with patch("tempfile.gettempdir", return_value=str(self.base)):
            path = default_folder()
            self.assertEqual(path.parent, self.base)
            self.assertFalse(path.exists())
            folder = SharedFolder(path)
            self.assertEqual(folder.list()["entries"], [])
            if os.name != "nt":
                self.assertEqual(path.stat().st_mode & 0o077, 0)
            self.assertEqual(SharedFolder(path).identity, folder.identity)
            with self.assertRaises(ReaderError):
                SharedFolder(self.base)

    def test_nested_round_trip_and_identity_after_reopening(self):
        (self.path / "小组").mkdir()
        path = "小组/研究总结 01.md"
        text = "# 🧪\r\n此处保留 CRLF。\n"
        raw = text.encode()
        saved = self.folder.write(path, text)
        self.assertEqual(
            saved,
            dict(
                path=path,
                sha256=hashlib.sha256(raw).hexdigest(),
                created=True,
                bytes=len(raw),
            ),
        )
        self.assertEqual((self.path / path).read_bytes(), raw)
        self.assertEqual(
            self.folder.list()["entries"], [dict(name="小组", type="directory")]
        )
        self.assertEqual(
            self.folder.list("小组")["entries"],
            [dict(name="研究总结 01.md", type="file", bytes=len(raw))],
        )
        reopened = SharedFolder(self.path)
        self.assertEqual(reopened.identity, self.folder.identity)
        self.assertEqual(
            reopened.read(path),
            dict(path=path, text=text, bytes=len(raw), sha256=saved["sha256"]),
        )
        self.assertFalse(reopened.write(path, "新版", saved["sha256"])["created"])
        self.assertEqual((self.path / path).read_bytes(), "新版".encode())

    def test_no_clobber_on_stale_missing_or_malformed_precondition(self):
        path = "summary.md"
        digest = self.folder.write(path, "v1")["sha256"]
        (self.path / path).write_bytes(b"newer")
        for expected in (None, "", True, {}, digest):
            with self.subTest(expected=expected), self.assertRaises(ReaderError):
                self.folder.write(path, "no", expected)
        self.assertEqual((self.path / path).read_bytes(), b"newer")
        (self.path / path).unlink()
        with self.assertRaises(ReaderError):
            self.folder.write(path, "no", digest)
        self.assertFalse(list(self.path.iterdir()))

    def test_concurrent_creates_and_replacements_do_not_overwrite(self):
        def race(text):
            try:
                return SharedFolder(self.path).write("summary.txt", text, expected)
            except ReaderError:
                return None

        for create in (True, False):
            expected = None if create else self.folder.read("summary.txt")["sha256"]
            with ThreadPoolExecutor(4) as pool:
                results = list(pool.map(race, (f"test {n} {create}" for n in range(4))))
            (winner,) = [x for x in results if x]
            self.assertEqual(
                self.folder.read("summary.txt")["sha256"], winner["sha256"]
            )

    def test_atomic_write_failure_preserves_previous_file_and_cleans_stage(self):
        path = self.path / "output.csv"
        expected = self.folder.write(path.name, "saved")["sha256"]
        with (
            patch("shared_files.os.replace", side_effect=OSError("fail")),
            self.assertRaises(ReaderError),
        ):
            self.folder.write(path.name, "new", expected)
        self.assertEqual(list(self.path.iterdir()), [path])
        self.assertEqual(path.read_bytes(), b"saved")

    def test_invalid_grant_and_path_rejections(self):
        for path in ("/", Path.home(), ".", self.external, self.path / "missing"):
            with self.subTest(path=path), self.assertRaises(ReaderError):
                SharedFolder(path)
        for path in (
            "/",
            str(self.external),
            "../private.txt",
            "./a.md",
            "d/../a.md",
            "d//x.md",
            r"d\..\private.txt",
            "C:/file.txt",
            "C:file.txt",
            r"\\host\files\a.md",
            "report.txt:hidden.txt",
            "NUL.md",
            "COM1.csv",
            "LPT².txt",
            "CON .md",
            "doc~1.txt",
            "\x00.txt",
            "foo.md.",
            "foo.md ",
            ".env.md",
            ".credentials/a.md",
            "doc.weiw.json",
            "AUTH.json",
            "app.cmd",
            "noextension",
            "d/" * 16 + "a.md",
            "a" * 255 + ".md",
            None,
            [],
            3,
            "",
        ):
            with self.subTest(path=path):
                with self.assertRaises(ReaderError):
                    self.folder.write(path, "no")
                with self.assertRaises(ReaderError):
                    self.folder.read(path)
        self.assertFalse(list(self.path.iterdir()))
        self.assertEqual(self.external.read_bytes(), b"private")

    def test_folder_replacement_does_not_inherit_permissions(self):
        self.path.rename(self.path.with_name("old"))
        self.path.mkdir()
        (self.path / "a.md").write_bytes(b"private")
        self.assertNotEqual(SharedFolder(self.path).identity, self.folder.identity)
        for op in (
            self.folder.list,
            lambda: self.folder.read("a.md"),
            lambda: self.folder.write("b.md", "bad"),
        ):
            with self.assertRaises(ReaderError):
                op()

    def test_dynamic_protection_hides_open_files_and_app_data(self):
        doc = self.path / "paper.md"
        db = self.path / "state"
        db.mkdir()
        paths = []
        folder = SharedFolder(self.path, lambda: paths)
        doc.write_bytes(b"example")
        (self.path / "paper.md.weiw.json").write_bytes(b"private")
        (db / "secret.txt").write_bytes(b"private")
        self.assertEqual(len(folder.list()["entries"]), 2)
        paths.extend([doc, db])
        self.assertEqual(folder.list()["entries"], [])
        for p in ("paper.md", "PAPER.MD", "state/secret.txt", "PAPER.MD.weiw.json"):
            with self.assertRaises(ReaderError):
                folder.read(p)
            with self.assertRaises(ReaderError):
                folder.write(p, "no")
        with self.assertRaises(ReaderError):
            folder.list("state")
        with self.assertRaises(ReaderError):
            SharedFolder(db, paths)

    def test_utf8_only_file_limits_and_list_limit(self):
        for text in (
            "\0",
            "x" * (MAX_BYTES + 1),
            "汉" * (MAX_BYTES // 3 + 1),
            "\udfff",
            False,
        ):
            with self.assertRaises(ReaderError):
                self.folder.write("note.txt", text)
        self.folder.write("note.txt", "x" * MAX_BYTES)
        self.assertEqual(len(self.folder.read("note.txt")["text"]), MAX_BYTES)
        for raw in (b"\xff", b"x\0", b"x" * (MAX_BYTES + 1)):
            (self.path / "note.txt").write_bytes(raw)
            with self.assertRaises(ReaderError):
                self.folder.read("note.txt")
        for num in range(202):
            (self.path / f"{num}.json").touch()
        listed = self.folder.list()
        self.assertTrue(listed["truncated"])
        self.assertEqual(len(listed["entries"]), 200)

    def test_hard_links_preserved(self):
        os.link(self.external, self.path / "alias.md")
        self.assertFalse(self.folder.list()["entries"])
        with self.assertRaises(ReaderError):
            self.folder.read("alias.md")
        with self.assertRaises(ReaderError):
            self.folder.write("alias.md", "no", hashlib.sha256(b"private").hexdigest())
        self.assertEqual(self.external.read_bytes(), b"private")

    @unittest.skipIf(
        os.name == "nt", "Symlinks require additional privileges on Windows"
    )
    def test_never_follow_links_or_open_pipes(self):
        (self.path / "alias.txt").symlink_to(self.external)
        (self.path / "redirect").symlink_to(self.base, target_is_directory=True)
        os.mkfifo(self.path / "pipe.txt")
        self.assertFalse(self.folder.list()["entries"])
        for name in ("alias.txt", "redirect/private.txt", "pipe.txt"):
            with self.assertRaises(ReaderError):
                self.folder.read(name)
        with self.assertRaises(ReaderError):
            self.folder.write("redirect/outside.md", "no")
        self.assertFalse((self.base / "outside.md").exists())
        with self.assertRaises(ReaderError):
            SharedFolder(self.path / "redirect")
