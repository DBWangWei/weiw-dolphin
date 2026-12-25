"""Replay Codex JSONL events with no real network, profile or CLI."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import codex_client
from errors import ReaderError


class WebAccessTests(unittest.TestCase):
    thread = "12345678-abcd-1234-5678-0123456789ab"

    def setUp(self):
        self.calls = []
        self.events = []
        self.items = []
        for obj, kw in [
            ("_environment", dict(return_value={})),
            ("_command", dict(return_value=["codex"])),
            ("_launch", dict(side_effect=self.launch)),
        ]:
            mock = patch.object(codex_client, obj, **kw)
            self.addCleanup(mock.stop)
            mock.start()

    def launch(self, args, tmp, env, prompt):
        schema = json.loads(Path(tmp, "reply.json").read_text(encoding="utf-8"))
        self.calls.append((args, schema["properties"]))
        events = [dict(type="thread.started", thread_id=self.thread), *self.items]
        Path(tmp, "events.jsonl").write_text(
            "\n".join(map(json.dumps, events)), encoding="utf-8"
        )
        response = dict(answer="ok")
        if "tool" in schema["properties"]:
            response.update(tool=dict(name="none", code=""))
        Path(tmp, "last.json").write_text(json.dumps(response), encoding="utf-8")
        return 0, b""

    def call(self, **kwargs):
        return codex_client.run_codex(
            "test", False, event=lambda k, v: self.events.append((k, v)), **kwargs
        )

    def test_web_is_explicit_each_turn_and_independent_of_other_tools(self):
        session = {}
        self.call(session=session)
        self.call(session=session, web=True)
        shared = ("shared_list", "shared_read", "shared_write")
        self.call(session=session, web=False, tools=shared)
        for i, (cli, props) in enumerate(self.calls):
            self.assertIn(
                'web_search="live"' if i == 1 else 'web_search="disabled"', cli
            )
            self.assertEqual("resume" in cli, i != 0)
            self.assertIn("permissions.weiw.network.enabled=false", cli)
            self.assertIn(
                'permissions.weiw.filesystem={":workspace_roots"="read"}', cli
            )
            self.assertIn("mcp_servers={}", cli)
            for feature in ("unified_exec", "shell_tool", "hooks", "browser_use"):
                self.assertEqual(cli[cli.index(feature) - 1], "--disable")
            self.assertEqual(
                cli[cli.index("code_mode_host") - 1],
                "--enable" if i == 1 else "--disable",
            )
            if i == 2:
                enum = props["tool"]["properties"]["name"]["enum"]
                self.assertEqual(enum, ["none", *shared])
            else:
                self.assertNotIn("tool", props)
        for invalid in (1, None, "false"):
            with self.assertRaises(ReaderError):
                self.call(web=invalid)
        self.assertEqual(len(self.calls), 3)

    def test_log_real_event_shapes_without_copying_other_cli_fields(self):
        url = "https://example.org/"
        page = dict(title="Example Domain", url=url, domain="example.org", snippet="…")
        queries = ["IANA example domains", "reserved domains IANA"]
        self.items = [
            dict(type="item.completed", item=dict(type="reasoning", text="private")),
            dict(
                type="item.started",
                item=dict(
                    type="web_search", id="item_1", action=dict(type="other"), query=""
                ),
            ),
            dict(
                type="item.completed",
                item=dict(
                    type="web_search",
                    id="item_1",
                    query=queries[0] + " ...",
                    call_id="private",
                    action=dict(type="search", queries=queries, extra="private"),
                    results=[dict(page, ref_id="private"), "private"],
                ),
            ),
            dict(
                type="item.completed",
                item=dict(
                    type="web_search",
                    id="item_2",
                    action=dict(type="open_page", url=url),
                ),
            ),
            dict(
                type="item.completed",
                item=dict(
                    type="web_search",
                    id="item_3",
                    action=dict(type="find_in_page", url=url, pattern="documentation"),
                ),
            ),
            dict(
                type="item.failed",
                item=dict(
                    type="web_search",
                    id="item_4",
                    query="older query",
                    message="private",
                ),
            ),
        ]
        self.call(web=True)
        events = [(k, v) for k, v in self.events if k.startswith("web.")]
        self.assertEqual([k for k, _ in events], ["web.request"] + ["web.result"] * 4)
        start, search, opened, found, failed = (v for _, v in events)
        self.assertEqual(start["itemId"], search["itemId"])
        self.assertEqual(search["queries"], queries)
        self.assertEqual(search["results"], [page])
        self.assertEqual(opened["url"], url)
        self.assertEqual(found["pattern"], "documentation")
        self.assertEqual(failed["query"], "older query")
        self.assertEqual(failed["status"], "failed")
        self.assertNotIn("private", str(self.events))

    def test_reject_reply_that_claims_disabled_native_search(self):
        self.items = [
            dict(type="item.completed", item=dict(type="web_search", query="query"))
        ]
        with self.assertRaisesRegex(ReaderError, "未授权"):
            self.call()
        self.assertIn("web.result", [k for k, _ in self.events])
