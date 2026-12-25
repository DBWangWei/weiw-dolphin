"""Authenticated native actions only for recorded user-visible shared files."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import file_links
from errors import ReaderError
from workspace import Workspace


class FileLinks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.folder = root / "共享文件 01"
        (self.folder / "Alon's notes").mkdir(parents=True)
        self.relative = "Alon's notes/报告 $(date) 1.md"
        self.path = self.folder / self.relative
        self.source = root / "source.md"
        self.source.write_bytes(b"source")
        self.w = Workspace([self.source], root / "data")
        self.addCleanup(self.w.close)
        (doc,) = self.w.view()["documents"]
        self.key = doc["documentId"]
        self.base = dict(documentId=self.key, opened=doc["opened"])
        with patch("workspace.choose_shared_folder", return_value=self.folder):
            self.w.action(dict(self.base, action="pickShared"))
        self.w.action(
            dict(
                self.base,
                action="agentSettings",
                session=False,
                python=False,
                bash=False,
                autoMarks=False,
                shared=True,
                web=False,
                revision=0,
                sharedPath=str(self.folder),
            )
        )
        folder = self.w._active_folder(self.w.agents[self.key])
        self.receipt = dict(
            folder.write(self.relative, "work"),
            folder=str(self.folder),
            folderIdentity=folder.identity,
        )
        self.entry = dict(id="ready", documentId=self.key, sharedWrites=[self.receipt])
        self.w.chat["ready"] = self.entry
        self.request = dict(
            self.base, action="sharedFile", operation="open_file", job="ready", index=0
        )
        launch = patch("file_links._launch")
        self.launch = launch.start()
        self.addCleanup(launch.stop)

    def test_render_and_open_running_or_completed_receipt(self):
        public = file_links.describe(self.receipt)
        self.assertEqual(public["fullPath"], str(self.path))
        self.assertEqual(public["directory"], str(self.path.parent))
        self.assertNotIn("folderIdentity", public)
        self.w.action(self.request)
        self.launch.assert_called_once_with(self.path, "open_file")
        self.w.jobs["ready"] = self.w.chat.pop("ready")
        self.w.action(dict(self.request, operation="edit_file"))
        self.launch.assert_called_with(self.path, "edit_file")
        self.w.action(dict(self.request, operation="copy_path", copied=True))
        self.assertEqual(self.launch.call_count, 2)
        records = self.w.agent_log(f"documentId={self.key}&job=ready&after=0")["events"]
        self.assertEqual(
            [r["kind"] for r in records], ["shared.request", "shared.result"] * 3
        )
        self.assertEqual(records[-1]["data"]["path"], self.relative)

    def test_reject_unbound_requests(self):
        for kw in (
            {"path": str(self.path)},
            {"operation": "launch"},
            {"operation": "copy_path"},
            {"index": True},
            {"index": -1},
            {"index": 1},
            {"job": "other"},
            {"opened": -1},
        ):
            with self.subTest(kw=kw), self.assertRaises(ReaderError):
                self.w.action(dict(self.request, **kw))
        self.entry["documentId"] = "wrong"
        with self.assertRaises(ReaderError):
            self.w.action(self.request)
        self.launch.assert_not_called()

    def test_changed_file_can_be_revealed_but_not_launched(self):
        self.path.write_bytes(b"new version")
        with self.assertRaisesRegex(ReaderError, "改变"):
            self.w.action(self.request)
        self.launch.assert_not_called()
        self.w.open_file(self.path)
        self.w.action(dict(self.request, operation="reveal_file"))
        self.launch.assert_called_once_with(self.path, "reveal_file")
        records = self.w.agent_log(f"documentId={self.key}&job=ready&after=0")["events"]
        self.assertEqual(records[1]["data"]["status"], "error")

    def test_disabled_replaced_and_deleted_files(self):
        self.w.agents[self.key]["shared"] = False
        with self.assertRaisesRegex(ReaderError, "未启用"):
            self.w.action(self.request)
        self.w.agents[self.key]["shared"] = True
        self.receipt["folderIdentity"] = "replaced"
        with self.assertRaisesRegex(ReaderError, "共享目录已切换"):
            self.w.action(self.request)
        self.receipt.pop("folderIdentity")
        self.receipt.pop("sha256")
        self.w.action(self.request)
        self.launch.assert_called_once()
        self.path.unlink()
        with self.assertRaisesRegex(ReaderError, "找不到"):
            self.w.action(self.request)
        self.launch.assert_called_once()

    @unittest.skipIf(os.name == "nt", "Requires Unix file modes")
    def test_executables_and_symlinks_rejected(self):
        self.path.chmod(0o700)
        with self.assertRaises(ReaderError):
            self.w.action(self.request)
        self.path.unlink()
        self.path.symlink_to(self.source)
        with self.assertRaises(ReaderError):
            self.w.action(dict(self.request, operation="reveal_file"))
        self.launch.assert_not_called()


class NativeDispatch(unittest.TestCase):
    def test_mac_paths_are_literal_arguments(self):
        path = Path.cwd() / "a b's $(date) #α.md"
        with (
            patch("file_links.sys.platform", "darwin"),
            patch("file_links.subprocess.run") as run,
        ):
            for operation, flags in (
                ("open_file", []),
                ("edit_file", ["-e"]),
                ("reveal_file", ["-R"]),
            ):
                file_links._launch(path, operation)
                self.assertEqual(
                    run.call_args.args[0], ["/usr/bin/open", *flags, str(path)]
                )
                self.assertFalse(run.call_args.kwargs.get("shell"))

    def test_windows_dispatch(self):
        path = Path.cwd() / "a b's $(date) #α.md"
        root = Path.cwd() / "Windows"
        with (
            patch("file_links.sys.platform", "win32"),
            patch.dict(os.environ, SYSTEMROOT=str(root)),
            patch("file_links.os.startfile", create=True) as startfile,
            patch("file_links.subprocess.Popen") as popen,
        ):
            file_links._launch(path, "open_file")
            startfile.assert_called_once_with(str(path), "open")
            file_links._launch(path, "edit_file")
            popen.assert_called_once_with(
                [str(root / "System32" / "notepad.exe"), str(path)]
            )
            file_links._launch(path, "reveal_file")
            popen.assert_called_with(
                [str(root / "explorer.exe"), "/select,", str(path)]
            )
