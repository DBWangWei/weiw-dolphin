"""Check CLI arguments and startup failures without launching a real model."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import codex_client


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
    @patch("codex_client.shutil.which", return_value="codex")
    def test_prompt_is_stdin_and_schema_matches_mode(self, *mocks):
        def fake(cli, tmp, env, prompt):
            self.assertEqual(prompt, "test-input")
            self.assertNotIn(prompt, cli)
            self.assertIn("--ephemeral", cli)
            self.assertIn("memories", cli)
            self.assertEqual(cli[cli.index("--sandbox") + 1], "read-only")
            self.assertEqual(cli[-1], "-")
            schema = json.loads((Path(tmp) / "reply.json").read_text())
            self.assertEqual(set(schema["properties"]), fields)
            (Path(tmp) / "last.json").write_text('{"answer":"ok"}')
            return 0, b""

        for rev, learn, fields in [
            (False, False, {"answer"}),
            (True, True, {"answer", "edits", "signals"}),
        ]:
            with patch("codex_client._launch", side_effect=fake):
                self.assertEqual(
                    codex_client.run_codex("test-input", rev, learn), {"answer": "ok"}
                )
