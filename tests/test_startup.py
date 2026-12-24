"""Start the real server, then reopen it from a different working directory."""

import http.client
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from document import ROOT
from reader import default_data_dir, open_browser, parse_args


class Startup(unittest.TestCase):
    @patch("reader.sys.platform", "win32")
    @patch("reader.os.startfile", create=True)
    def test_windows_default_browser_and_fallback(self, startfile):
        link = "http://127.0.0.1:45683/start/example"
        self.assertTrue(open_browser(link))
        startfile.assert_called_once_with(link)
        startfile.side_effect = OSError("no default browser")
        self.assertFalse(open_browser(link))

    def test_demo_isolation(self):
        app = parse_args([])
        demo = parse_args(["--demo"])
        self.assertEqual((app.source.name, app.port), ("demo.json", 45683))
        self.assertEqual(
            (demo.source.name, demo.port), ("model-disagreement.json", 45685)
        )
        self.assertEqual(demo.data_dir, app.data_dir / "Demo")
        custom = parse_args(["--demo", "--data-dir", "scratch", "--port", "45686"])
        self.assertEqual((custom.data_dir, custom.port), (Path("scratch"), 45686))

    @patch("reader.sys.platform", "win32")
    def test_windows_profile(self):
        with patch.dict(os.environ, LOCALAPPDATA="用户 data"):
            self.assertEqual(
                default_data_dir(), Path("用户 data") / "WeiW Reader Standalone"
            )
            del os.environ["LOCALAPPDATA"]
            self.assertEqual(
                default_data_dir(),
                Path.home() / "AppData" / "Local" / "WeiW Reader Standalone",
            )

    def test_reopen_demo(self):
        self.reopen(demo=True)

    def test_reopen_custom_file(self):
        self.reopen(demo=False)

    def test_reopen_workspace(self):
        self.reopen(demo=False, workspace=True)

    def reopen(self, demo, workspace=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cwd = Path(tmp.name)
        app = cwd / "演示 & Reader"
        app.mkdir()
        for pattern in (
            "*.py",
            "*.cmd",
            "*.command",
            "examples/*.json",
            "examples/*.cmd",
            "examples/*.command",
            "frontend/*",
            "prompts/*.md",
        ):
            for path in ROOT.glob(pattern):
                if path.is_file():
                    dest = app / path.relative_to(ROOT)
                    dest.parent.mkdir(exist_ok=True, parents=True)
                    shutil.copy2(path, dest)
        source = cwd / "我的 讲稿.json"
        source.write_bytes((app / "examples" / "demo.json").read_bytes())
        if workspace:
            source = cwd / "我的 文档.md"
            source.write_text("工作台启动测试", encoding="utf-8")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        data = cwd / "测试 历史"
        args = ["--port", str(port), "--data-dir", str(data), "--no-open"]
        direct = ["--demo" if demo else str(source), *args]
        server = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(app / "reader.py"), *direct],
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        self.addCleanup(server.communicate, timeout=5)
        self.addCleanup(server.kill)
        key = data / f"start-{port}.key"
        deadline = time.monotonic() + 10
        while not key.exists():
            if server.poll() is not None:
                self.fail(server.communicate()[0].decode("utf-8", "replace"))
            self.assertLess(time.monotonic(), deadline, "Reader failed to start")
            time.sleep(0.02)
        original = key.read_bytes()
        if os.name == "nt":
            launcher = app / ("examples/start-demo.cmd" if demo else "start-reader.cmd")
            if workspace:
                launcher = app / "open-workspace.cmd"
            cmd = subprocess.list2cmdline(
                [str(launcher), *args] if demo else [str(launcher), *direct]
            )
            command = f'cmd.exe /d /s /c "{cmd}"'
        elif sys.platform == "darwin":
            command = (
                [str(app / "examples/打开示例.command"), *args]
                if demo
                else [str(app / "启动工作台.command"), *direct]
            )
            if workspace:
                command = [str(app / "open-workspace.command"), *direct]
        else:
            command = [sys.executable, str(app / "reader.py"), *direct]
        reopened = subprocess.run(
            command,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=15,
        )
        self.assertEqual(
            reopened.returncode, 0, reopened.stdout.decode("utf-8", "replace")
        )
        entry = key.read_bytes()
        self.assertNotEqual(original, entry)
        self.assertIn(b"/start/" + entry, reopened.stdout)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
        self.addCleanup(conn.close)
        conn.request("GET", "/start/" + entry.decode())
        reply = conn.getresponse()
        self.assertEqual(reply.status, 303)
        reply.read()
        cookie = reply.headers["Set-Cookie"].split(";")[0]
        conn.request("GET", "/", headers={"Cookie": cookie})
        body = conn.getresponse().read().decode()
        expected = "两块样品，先测哪一块？" if demo else "从一个选区开始"
        self.assertIn("工作台启动测试" if workspace else expected, body)
        self.assertFalse(key.exists())
