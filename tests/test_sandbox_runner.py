"""Exercise the real isolation boundary on equipped hosts, fail closed elsewhere."""

import io
import json
import os
import shlex
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sandbox_runner as runner
from errors import ReaderError


class SandboxValidation(unittest.TestCase):
    def test_no_backend_never_falls_back_to_host_execution(self):
        with (
            patch.object(runner, "backend", return_value=""),
            patch("subprocess.Popen") as process,
        ):
            with self.assertRaises(ReaderError):
                with runner.Sandbox({}, python=True, bash=True):
                    self.fail("No secure backend available")
            process.assert_not_called()

    def test_file_names_and_size_limits(self):
        for name in ("", ".", "..", "a/b", r"..\escape", "/outside", ".profile", None):
            with self.subTest(name=name), self.assertRaises(ReaderError):
                runner.Sandbox({name: "hello"}, python=True, bash=False)
        with (
            patch.object(runner, "_MAX_FILE", 4),
            patch.object(runner, "_MAX_INPUT", 6),
        ):
            for files in ({"a": "中文"}, {"a": "test", "b": "old"}):
                with self.assertRaises(ReaderError):
                    runner.Sandbox(files, python=True, bash=False)

    def test_mac_read_defends_against_unsafe_files(self):
        if os.name != "posix":
            self.skipTest("POSIX file check")
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder, "record")
            data.write_text("example", encoding="utf-8")
            link = Path(folder, "symlink")
            link.symlink_to(data)
            hard = Path(folder, "hard")
            os.link(data, hard)
            fifo = Path(folder, "fifo")
            os.mkfifo(fifo)
            for path in (link, hard, fifo, Path(folder)):
                with self.subTest(path=path), self.assertRaises(ReaderError):
                    runner._read_mac(path, 100)


class DockerContract(unittest.TestCase):
    def test_cli_is_opt_in_and_requires_installed_docker(self):
        with (
            patch.object(runner.sys, "platform", "linux"),
            patch.dict(os.environ, {"WEIW_READER_DOCKER": "0"}),
            patch.object(
                runner.shutil, "which", return_value="/usr/bin/docker"
            ) as which,
            patch.object(runner.subprocess, "run") as probe,
        ):
            self.assertEqual(runner.backend(), "")
            probe.assert_not_called()
            os.environ["WEIW_READER_DOCKER"] = "1"
            probe.return_value.returncode = 1
            self.assertEqual(runner.backend(), "")
            probe.return_value.returncode = 0
            self.assertEqual(runner.backend(), "Docker + Landlock")
            self.assertEqual(
                probe.call_args.args[0][-3:], ["image", "inspect", runner._IMAGE]
            )
            which.return_value = None
            self.assertEqual(runner.backend(), "")

    def test_isolated_docker_command_and_temporary_content(self):
        with (
            patch.object(runner, "backend", return_value=runner._DOCKER),
            patch.object(runner.shutil, "which", return_value="/usr/bin/docker"),
            patch.object(runner.subprocess, "run") as commands,
            patch.object(runner._Container, "execute") as execute,
        ):
            commands.return_value.returncode = 0
            execute.return_value = (0, b"", b"")
            with runner.Sandbox({"source.txt": "机密"}, python=True, bash=False) as box:
                create = commands.call_args.args[0]
                for arg in (
                    "--network=none",
                    "--read-only",
                    "--cap-drop=ALL",
                    "--pids-limit=2",
                    "--pull=never",
                    "--security-opt=no-new-privileges",
                    "--tmpfs",
                    "--user=65534:65534",
                    "--rm",
                    "--ipc=none",
                ):
                    self.assertIn(arg, create)
                self.assertIn("noexec", create[create.index("--tmpfs") + 1])
                self.assertFalse(
                    any(arg.startswith(("-v", "--mount", "--volume")) for arg in create)
                )
                self.assertNotIn("机密", " ".join(create))
                self.assertEqual(
                    json.loads(execute.call_args.kwargs["data"]), {"source.txt": "机密"}
                )
                execute.return_value = (0, b"42\n", b"")
                self.assertEqual(box.run("python", "print(42)")["stdout"], "42\n")
                execute.assert_called_with("python", data=b"print(42)")
                execute.return_value = (3, b"", b"")
                self.assertIsNone(box.read("missing", 3))
                execute.return_value = (4, b"", b"")
                with self.assertRaises(ReaderError):
                    box.read("link", 4)
            self.assertEqual(
                commands.call_args.args[0][-3:],
                ["rm", "-f", create[create.index("--name") + 1]],
            )

    def test_no_interpolation_in_exec_and_landlock_failure(self):
        compile(runner._CONTAINER_HELPER, "<trusted container bootstrap>", "exec")
        with (
            patch.object(runner.shutil, "which", return_value="/usr/bin/docker"),
            patch.object(runner.subprocess, "Popen") as launch,
        ):
            proc = launch.return_value.__enter__.return_value
            proc.stdout, proc.stderr = io.BytesIO(b"hello"), io.BytesIO(b"")
            proc.returncode = 125
            script = b"print('private-test-input')"
            with self.assertRaises(ReaderError):
                runner._Container().run("python", script)
            command = launch.call_args.args[0]
            self.assertNotIn("private-test-input", " ".join(command))
            self.assertIn(runner._CONTAINER_HELPER, command)
            self.assertEqual(command[-1], "python")

    def test_container_failure_always_requests_cleanup(self):
        with (
            patch.object(runner, "backend", return_value=runner._DOCKER),
            patch.object(runner.shutil, "which", return_value="/usr/bin/docker"),
            patch.object(runner.subprocess, "run") as commands,
            patch.object(runner, "_run_mac") as native,
        ):
            commands.return_value.returncode = 1
            with self.assertRaises(ReaderError):
                with runner.Sandbox({}, python=True, bash=False):
                    self.fail("Docker failed to start")
            self.assertIn("rm", commands.call_args.args[0])
            native.assert_not_called()


@unittest.skipUnless(runner.backend(), "Requires an available sandbox")
class SandboxTools(unittest.TestCase):
    def test_python_loop_and_cross_step_files(self):
        module = """
from pathlib import Path
source = Path('source.txt').read_text(encoding='utf-8')
def highlight(start, end):
    with open('actions.jsonl', 'a', encoding='utf-8') as out:
        print(start, end, source[start:end], file=out)
"""
        with runner.Sandbox(
            {"source.txt": "例 prime 和 prime", "canvas.py": module},
            python=True,
            bash=True,
        ) as box:
            result = box.run(
                "python",
                """
import re
from canvas import source, highlight
for match in re.finditer("prime", source):
    highlight(*match.span())
print(source)
""",
            )
            self.assertEqual(
                result, dict(status=0, stdout="例 prime 和 prime\n", stderr="")
            )
            self.assertEqual(box.read("actions.jsonl", 100), "2 7 prime\n10 15 prime\n")
            result = box.run(
                "bash",
                'while read a b term; do printf "%s " "$a"; done < actions.jsonl > lines',
            )
            self.assertEqual(result["status"], 0, result)
            self.assertEqual(box.read("lines", 5), "2 10 ")
            self.assertIsNone(box.read("absent", 10))
            result = box.run("python", "print(open('lines').read())")
            self.assertEqual(result["stdout"], "2 10 \n")
        with self.assertRaises(ReaderError):
            box.read("source.txt", 100)
        with self.assertRaises(ReaderError):
            box.run("bash", "echo x")
        with runner.Sandbox({}, python=False, bash=True) as new_box:
            self.assertIsNone(new_box.read("lines", 5))

    def test_invalid_code_names_and_disabled_tools(self):
        with self.assertRaises(ReaderError):
            with runner.Sandbox({}, python=False, bash=False):
                self.fail("All tools disabled")
        with runner.Sandbox({"a": "中文"}, python=True, bash=False) as box:
            for name, code in (
                ("bash", "echo test"),
                ("other", "x"),
                ([], "x"),
                ("python", "\ud800"),
                ("python", "   "),
                ("python", "a\x00b"),
                ("python", "好" * 22000),
            ):
                with self.subTest(tool=name), self.assertRaises(ReaderError):
                    box.run(name, code)
            for name, limit in (("../outside", 10), ("a", 5), ("a", -1), ("a", True)):
                with self.assertRaises(ReaderError):
                    box.read(name, limit)
            self.assertEqual(box.read("a", 6), "中文")
            self.assertEqual(
                box.run("python", r"open('data', 'wb').write(b'\xff')")["status"], 0
            )
            with self.assertRaises(ReaderError):
                box.read("data", 2)
        with runner.Sandbox({}, python=False, bash=True) as box:
            with self.assertRaises(ReaderError):
                box.run("python", "print(1)")

    def test_python_no_host_environment_files_network_or_subprocess(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, {"WEIW_HOST_SECRET": "not-for-sandbox"}),
            runner.Sandbox({}, python=True, bash=False) as box,
        ):
            secret = Path(folder, "secret.txt")
            secret.write_text("private", encoding="utf-8")
            target = Path(folder, "attempt.txt")
            result = box.run(
                "python",
                f"""
import os, socket, subprocess
assert 'WEIW_HOST_SECRET' not in os.environ
def denied(op):
    try:
        op()
    except OSError:
        return
    raise AssertionError('access unexpectedly succeeded')
denied(lambda: open({str(secret)!r}, 'r'))
denied(lambda: open({str(target)!r}, 'w'))
denied(lambda: socket.create_connection(('127.0.0.1', 1), timeout=.2))
denied(lambda: subprocess.run(['/bin/bash', '-c', 'echo test']))
print('ok')
""",
            )
            self.assertEqual(result, dict(status=0, stdout="ok\n", stderr=""))
            self.assertFalse(target.exists())

    def test_bash_no_host_files_or_python(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            runner.Sandbox({}, python=False, bash=True) as box,
        ):
            source = Path(folder, "secret.txt")
            source.write_text("private\n", encoding="utf-8")
            target = Path(folder, "attempt.txt")
            for cmd in (
                "read value < " + shlex.quote(str(source)),
                "echo test > " + shlex.quote(str(target)),
                "exec /usr/bin/python3 -c 'print(123)'",
                "exec /usr/local/bin/python3 -c 'print(123)'",
            ):
                with self.subTest(cmd=cmd):
                    result = box.run("bash", cmd)
                    self.assertNotEqual(result["status"], 0, result)
                    self.assertNotIn("private", result["stdout"])
            self.assertFalse(target.exists())

    def test_wall_time_and_bounded_streams(self):
        with runner.Sandbox({}, python=True, bash=False) as box:
            result = box.run(
                "python",
                "import sys; print('x'*100000); print('y'*100000, file=sys.stderr); sys.exit(9)",
            )
            self.assertEqual(result["status"], 9)
            for stream in ("stdout", "stderr"):
                self.assertLess(len(result[stream]), 33000)
                self.assertIn("截断", result[stream])
            with (
                patch.object(runner, "_WALL_SECONDS", 0.3),
                self.assertRaises(ReaderError),
            ):
                box.run("python", "import time; time.sleep(30)")

    @unittest.skipUnless(runner.backend() == "macOS Seatbelt", "macOS only")
    def test_mac_no_fork_symlinks_or_socket_creation_and_cleanup(self):
        with runner.Sandbox({}, python=True, bash=False) as box:
            root = box._root
            result = box.run(
                "python",
                """
import os, socket
for op in (lambda: socket.socket().bind(('127.0.0.1', 0)),
           lambda: os.symlink('/etc/hosts', 'link'),
           lambda: os.fork() or os._exit(1)):
    try:
        op()
    except PermissionError:
        continue
    raise AssertionError('operation unexpectedly succeeded')
""",
            )
            self.assertEqual(result["status"], 0, result)
            self.assertFalse((root / "link").exists())
        self.assertFalse(root.exists())
