"""Check CLI arguments and startup failures without launching a real model."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import codex_client
from errors import ReaderError


class Launcher(unittest.TestCase):
    @patch("codex_client.sys.platform", "darwin")
    @patch("codex_client.subprocess.run")
    @patch("codex_client._invoke")
    def test_rosetta_loader_retry(self, invoke, hardware):
        hardware.return_value.stdout = b"1\n"
        invoke.side_effect = [
            (1, b"Missing optional dependency @openai/codex-darwin-x64"),
            (0, b""),
        ]
        cli = ["codex", "exec"]
        self.assertEqual(codex_client._launch(cli, ".", {}, "example"), (0, b""))
        self.assertEqual(invoke.call_args.args[0], ["/usr/bin/arch", "-arm64", *cli])

    @patch("codex_client._invoke", return_value=(1, b"network failure"))
    def test_no_retry_after_request_failure(self, invoke):
        codex_client._launch(["codex", "exec"], ".", {}, "example")
        invoke.assert_called_once()

    @patch("codex_client.codex_home", return_value=Path("/unused"))
    @patch("codex_client._command", return_value=["codex"])
    def test_prompt_is_stdin_and_schema_matches_mode(self, *mocks):
        def fake(cli, tmp, env, prompt):
            self.assertEqual(prompt, "test-input")
            self.assertNotIn(prompt, cli)
            self.assertIn("--ephemeral", cli)
            self.assertIn("memories", cli)
            self.assertEqual(cli[cli.index("--sandbox") + 1], "read-only")
            self.assertEqual(cli[-1], "-")
            schema = json.loads((Path(tmp) / "reply.json").read_text(encoding="utf-8"))
            self.assertEqual(set(schema["properties"]), fields)
            (Path(tmp) / "last.json").write_text('{"answer":"ok"}', encoding="utf-8")
            return 0, b""

        for rev, learn, fields in [
            (False, False, {"answer"}),
            (True, True, {"answer", "edits", "signals"}),
        ]:
            with patch("codex_client._launch", side_effect=fake):
                self.assertEqual(
                    codex_client.run_codex("test-input", rev, learn), {"answer": "ok"}
                )

    def test_profile_priority_and_invalid_override(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ):
            home = Path(tmp)
            default, pro = home / ".codex", home / ".codexpro"
            default.mkdir()
            pro.mkdir()
            os.environ.pop("CODEX_HOME", None)
            with patch("codex_client.Path.home", return_value=home):
                self.assertEqual(codex_client.codex_home(), default)
                (pro / "auth.json").touch()
                self.assertEqual(codex_client.codex_home(), pro)
                (default / "config.toml").touch()
                self.assertEqual(codex_client.codex_home(), default)
                (pro / "config.toml").touch()
                self.assertEqual(codex_client.codex_home(), pro)
                os.environ["CODEX_HOME"] = str(default)
                self.assertEqual(codex_client.codex_home(), default)
                for invalid in ("relative", str(home / "missing")):
                    os.environ["CODEX_HOME"] = invalid
                    with self.assertRaisesRegex(ReaderError, "CODEX_HOME"):
                        codex_client.codex_home()

    @patch("codex_client.WINDOWS", True)
    def test_windows_executable_and_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(
                os.environ,
                PATH=tmp,
                CODEX_HOME=tmp,
                SYSTEMROOT=tmp,
                APPDATA=tmp,
                USERPROFILE=tmp,
                LOCALAPPDATA=tmp,
                UNRELATED_SECRET="private",
            ):
                env = codex_client._environment()
            exe = Path(tmp) / "codex.exe"
            exe.touch()
            self.assertEqual(codex_client._command(env), [str(exe)])
            for key in ("SYSTEMROOT", "USERPROFILE", "LOCALAPPDATA"):
                self.assertEqual(env[key], tmp)
            self.assertNotIn("UNRELATED_SECRET", env)
            self.assertEqual(env["PATH"].split(os.pathsep)[-1], str(Path(tmp) / "npm"))
            exe.unlink()
            (Path(tmp) / "codex.cmd").touch()
            with self.assertRaisesRegex(ReaderError, "codex.exe"):
                codex_client._command({"PATH": tmp})

    @patch("codex_client.WINDOWS", True)
    def test_windows_npm_shim_direct_node_utf8_round_trip(self):
        node = shutil.which("node.exe" if os.name == "nt" else "node")
        if not node:
            self.skipTest("Node.js is required for the npm integration test")
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "用户 & data"
            npm = appdata / "npm"
            entry = npm / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
            entry.parent.mkdir(parents=True)
            (npm / "codex.cmd").write_text("@exit /b 1", encoding="ascii")
            entry.write_text(
                """const fs = require("fs");
                if (!process.argv.includes('approval_policy="never"')) process.exit(1);
                const output = process.argv[process.argv.indexOf("-o") + 1];
                fs.writeFileSync(output, JSON.stringify({answer: fs.readFileSync(0, "utf8")}));""",
                encoding="utf-8",
            )
            if os.name != "nt":
                (npm / "node.exe").symlink_to(node)
            message = "改写讲稿 🧪 & %PATH% | ^"
            with patch.dict(
                os.environ,
                CODEX_HOME=tmp,
                APPDATA=str(appdata),
                PATH=os.pathsep.join([str(npm), str(Path(node).parent)]),
            ):
                self.assertEqual(
                    codex_client.run_codex(message, False), {"answer": message}
                )

    @patch("codex_client.WINDOWS", True)
    @patch("codex_client.subprocess.run", side_effect=OSError)
    @patch("codex_client.subprocess.Popen")
    def test_windows_timeout_targets_tree_then_falls_back(self, popen, stop):
        proc = popen.return_value
        proc.pid = 123
        proc.poll.return_value = None
        proc.communicate.side_effect = subprocess.TimeoutExpired("codex", 150)
        with self.assertRaisesRegex(ReaderError, "超时"):
            codex_client._invoke(["codex.exe"], ".", {"SYSTEMROOT": "Windows"}, "test")
        cmd = stop.call_args.args[0]
        self.assertEqual(Path(cmd[0]).name, "taskkill.exe")
        self.assertEqual(cmd[1:], ["/PID", "123", "/T", "/F"])
        proc.kill.assert_called_once()
        proc.communicate.assert_called_with(timeout=5)
