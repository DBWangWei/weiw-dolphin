"""Exercise Canvas requests through the workspace and a simulated Codex CLI."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from errors import ReaderError
from workspace import Workspace


def suggestion(op, text="", query="", color=""):
    return dict(op=op, text=text, query=query, color=color)


class CanvasActions(unittest.TestCase):
    original = "🧪 ABC 和 ABC"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "讲稿.md"
        self.path.write_text(self.original, encoding="utf-8")
        for mock in (
            patch("codex_client._environment", return_value={}),
            patch("codex_client._command", return_value=["codex"]),
            patch("codex_client._launch", self.launch),
        ):
            mock.start()
            self.addCleanup(mock.stop)
        self.w = Workspace([self.path], self.path.parent / "state")
        self.addCleanup(self.w.close)

    def launch(self, args, tmp, env, prompt):
        self.payload = json.loads(prompt.rsplit("\n\n", 1)[-1])
        self.schema = json.loads((Path(tmp) / "reply.json").read_text(encoding="utf-8"))
        (Path(tmp) / "last.json").write_text(json.dumps(self.reply), encoding="utf-8")
        return 0, b""

    def doc(self):
        return self.w.view()["documents"][0]

    def request(self, action, **fields):
        doc = self.doc()
        data = dict(
            action=action,
            documentId=doc["documentId"],
            base=doc["version"],
            opened=doc["opened"],
            view="preview",
        )
        return self.w.action(dict(data, **fields))

    def send(self, job, action, **fields):
        # Also exercise a nonconforming CLI attempting to write from a question.
        self.reply = dict(
            answer="建议",
            canvasAction=action,
            edits=[dict(id="selection", text="不应写入")],
        )
        data = dict(
            message="建议一个操作",
            job=job,
            suggestAction=True,
            scope="selection",
            selection=dict(start=8, end=11, text="ABC"),
        )
        self.request("send", **dict(data, **fields))

    def ask(self, job, action, **fields):
        self.send(job, action, **fields)
        return self.result(job)

    def result(self, job):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = self.w.view()
            item = next(j for j in state["chat"] + state["jobs"] if j["id"] == job)
            if item["status"] not in ("queued", "running"):
                return item
            time.sleep(0.01)
        self.fail("Unfinished Codex task")

    def test_action_schema_is_opt_in_and_suggestions_are_inert(self):
        self.w.action(dict(action="policy", policy="never"))
        action = suggestion("highlight", text="重点", color="purple")
        question = self.ask("plain", action, suggestAction=False)
        self.assertEqual(question["status"], "done")
        self.assertNotIn("suggestion", question)
        self.assertNotIn("canvasAction", self.schema["properties"])
        self.assertNotIn("canvasActions", self.payload)

        item = self.ask("mark", action)
        self.assertEqual(item["kind"], "question")
        self.assertEqual(
            item["suggestion"], dict(op="highlight", text="重点", color="purple")
        )
        self.assertEqual(self.payload["allowed"], [])
        self.assertIn("highlight", self.payload["canvasActions"])
        self.assertNotIn("replaceAll", self.payload["canvasActions"])
        self.assertNotIn("edits", self.schema["properties"])
        self.assertIn("canvasAction", self.schema["required"])
        schema = self.schema["properties"]["canvasAction"]
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(set(schema["required"]), {"op", "query", "text", "color"})
        proposal = self.ask("edit", suggestion("replace", text="DEF"))
        self.assertEqual(proposal["suggestion"], dict(op="replace", text="DEF"))
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)
        self.assertEqual(self.doc()["version"], 0)
        self.assertEqual(self.doc()["annotations"]["items"], [])

    def test_unmapped_selection_and_visible_text_never_authorize_content_edits(self):
        item = self.ask(
            "show",
            suggestion("makeVisible", query="ABC"),
            scope="visible",
            visible="ABC",
            selection=None,
        )
        self.assertEqual(item["suggestion"], dict(op="makeVisible", query="ABC"))
        self.assertIsNone(item["target"])
        self.assertNotIn("document", self.payload)
        self.assertNotIn("replace", self.payload["canvasActions"])
        item = self.ask("unmapped", suggestion("delete"), selection=dict(text="A + B"))
        self.assertEqual(item["status"], "error")
        self.assertNotIn("highlight", self.payload["canvasActions"])
        self.assertIsNone(self.ask("nothing", suggestion("none"))["suggestion"])

    def test_invalid_actions_never_reach_chat_or_disk(self):
        for n, action in enumerate(
            (
                dict(suggestion("delete"), start=0),
                suggestion("replaceAll", query="ABC", text="DEF"),
                suggestion("move"),
                suggestion("highlightAll", color="green", query=" "),
                suggestion("highlightAll", color="red", query="ABC"),
                suggestion("noteAll", color="purple", query="ABC"),
                dict(suggestion("strikeAll", color="blue", query="ABC"), start=0),
                suggestion("highlight", color="red"),
                suggestion("note", color="yellow"),
                suggestion("find", query=" "),
                suggestion("insertAfter", text="\0"),
                None,
            )
        ):
            with self.subTest(n=n):
                self.assertEqual(self.ask(f"bad{n}", action)["status"], "error")
        self.assertFalse(self.w.view()["chat"])
        self.assertEqual(self.doc()["version"], 0)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)

    def test_no_actions_for_revisions_original_pdf_or_followups(self):
        self.ask("plain", suggestion("none"), suggestAction=False)
        for opts in (
            dict(message="Revise: 改写"),
            dict(view="original"),
            dict(answerId="plain"),
        ):
            with self.subTest(opts=opts), self.assertRaises(ReaderError):
                self.ask("denied", suggestion("delete"), **opts)

    def test_adopt_uses_logged_suggestion_once_and_ignores_client_target(self):
        self.ask("abc", suggestion("note", color="purple", text="选择第二个"))
        data = dict(suggestionId="abc", revision=self.doc()["annotations"]["revision"])
        self.request("adopt", **data, start=2, end=5, text="错误文字")
        [mark] = self.doc()["annotations"]["items"]
        self.assertEqual((mark["start"], mark["note"]), (8, "选择第二个"))
        self.request("close")
        self.w.open_file(self.path)
        with self.assertRaises(ReaderError):
            self.request(
                "adopt",
                suggestionId="abc",
                revision=self.doc()["annotations"]["revision"],
            )
        self.assertTrue(self.w.view()["chat"][0]["adopted"])

    def test_move_and_replace_all_preserve_exact_untouched_annotations(self):
        self.w.action(dict(action="policy", policy="never"))
        for start in (2, 8):
            self.request(
                "annotate",
                op="add",
                kind="underline",
                color="green",
                revision=self.doc()["annotations"]["revision"],
                start=start,
                end=start + 3,
                quote="ABC",
            )
        self.request(
            "canvasEdit",
            op="move",
            start=8,
            end=11,
            destination=0,
            view="source",
            quote="ABC",
        )
        self.assertEqual(self.doc()["text"], "ABC🧪 ABC 和 ")
        self.request(
            "canvasEdit", op="replaceAll", whole=True, query="🧪", text="试\r\n"
        )
        first, second = self.doc()["annotations"]["items"]
        self.assertEqual((first["start"], second["start"]), (6, 0))
        self.assertFalse(first["orphaned"] or second["orphaned"])
        self.request("canvasEdit", op="replaceAll", whole=True, query="ABC", text="XX")
        self.assertTrue(all(i["orphaned"] for i in self.doc()["annotations"]["items"]))

    def test_agent_marks_all_even_without_selection_or_full_prompt(self):
        self.w.action(dict(action="policy", policy="never"))
        action = suggestion("highlightAll", query="abc", color="green")
        item = self.ask("first", action, scope="visible", visible="🧪", selection=None)
        self.assertEqual(self.payload["context"], "🧪")
        self.assertIn("highlightAll", self.payload["canvasActions"])
        self.assertNotIn("replaceAll", self.payload["canvasActions"])
        self.assertIsNone(item["target"])
        self.assertEqual(item["suggestion"]["count"], 2)
        self.assertEqual(item["suggestion"]["first"], dict(start=2, end=5))
        self.assertEqual(self.doc()["annotations"]["items"], [])
        revision = self.doc()["annotations"]["revision"]
        self.request(
            "adopt", suggestionId="first", revision=revision, query="和", color="blue"
        )
        marks = self.doc()["annotations"]["items"]
        self.assertEqual(
            [(m["start"], m["color"]) for m in marks], [(2, "green"), (8, "green")]
        )
        self.ask("again", action, scope="document", selection=None)
        with self.assertRaises(ReaderError):
            self.request("adopt", suggestionId="again", revision=revision)
        self.request(
            "adopt",
            suggestionId="again",
            revision=self.doc()["annotations"]["revision"],
        )
        self.request("close")
        self.w.open_file(self.path)
        self.assertEqual(self.doc()["annotations"]["items"], marks)
        self.assertEqual(self.doc()["version"], 0)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)
        self.assertEqual(
            {j["id"]: j["added"] for j in self.w.view()["chat"]},
            {"first": 2, "again": 0},
        )
        with self.assertRaises(ReaderError):
            self.request(
                "adopt",
                suggestionId="first",
                revision=self.doc()["annotations"]["revision"],
            )

    def test_batch_no_match_never_offers_adoption_or_runs_regex(self):
        item = self.ask(
            "missing", suggestion("underlineAll", query="A.C", color="pink")
        )
        self.assertIsNone(item["suggestion"])
        self.assertIn("没有找到", item["answer"])
        self.assertFalse(self.path.with_name(self.path.name + ".weiw.json").exists())

    def test_batch_suggestions_expire_if_document_changes_before_reply_or_adoption(
        self,
    ):
        action = suggestion("noteAll", query="ABC", text="复核", color="blue")
        self.ask("ready", action)
        with self.w.lock:
            self.send("late", action)
            self.request(
                "canvasEdit", op="replace", start=0, end=1, quote="🧪", text="ABC"
            )
        self.assertEqual(self.result("late")["status"], "error")
        with self.assertRaises(ReaderError):
            self.request(
                "adopt",
                suggestionId="ready",
                revision=self.doc()["annotations"]["revision"],
            )
        self.assertEqual(self.doc()["annotations"]["items"], [])

    def test_document_suggestion_goes_through_preview_lock_and_history(self):
        item = self.ask(
            "all",
            suggestion("replaceAll", query="ABC", text="DEF"),
            scope="document",
            selection=None,
        )
        self.assertIn("replaceAll", self.payload["canvasActions"])
        self.assertNotIn("delete", self.payload["canvasActions"])
        self.assertEqual(self.doc()["version"], 0)
        state = self.request("canvasEdit", whole=True, **item["suggestion"])
        (pending,) = state["jobs"]
        expected = self.original.replace("ABC", "DEF")
        self.assertEqual(
            pending["preview"],
            dict(scope="document", before=self.original, after=expected),
        )
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)
        with self.assertRaises(ReaderError):
            self.request("canvasEdit", op="delete", start=2, end=5, quote="ABC")
        self.assertEqual(
            self.ask("still-readable", suggestion("none"))["status"], "done"
        )
        self.request("confirm", job=pending["id"])
        with self.assertRaises(ReaderError):
            self.request("confirm", job=pending["id"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), expected)
        self.assertEqual(self.doc()["history"][-1]["kind"], "canvas")
        self.request("restore", version=0)
        self.assertEqual(self.doc()["version"], 2)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)

    def test_queued_suggestion_loses_its_target_if_text_changes(self):
        # Hold the worker at submission until a local edit replaces its selection.
        with self.w.lock:
            self.send("stale", suggestion("delete"))
            self.request(
                "canvasEdit", op="replace", start=8, end=11, quote="ABC", text="DEF"
            )
        item = self.result("stale")
        self.assertEqual(item["status"], "done")
        self.assertEqual(self.payload["selected"], "ABC")
        self.assertIsNone(item["target"])
        self.assertEqual(self.doc()["text"], "🧪 ABC 和 DEF")
        self.assertEqual(self.doc()["version"], 1)

    def test_selection_preview_reserves_only_target_and_rebases(self):
        self.w.action(dict(action="policy", policy="always"))
        target = dict(start=8, end=11, quote="ABC")
        state = self.request("canvasEdit", op="insertAfter", text="。", **target)
        (pending,) = state["jobs"]
        self.assertEqual(pending["preview"]["after"], "ABC。")
        with self.assertRaises(ReaderError):
            self.request("canvasEdit", op="delete", **target)
        self.w.action(dict(action="policy", policy="never"))
        self.request("canvasEdit", op="delete", start=2, end=5, quote="ABC")
        self.request("confirm", job=pending["id"])
        self.assertEqual(self.doc()["text"], "🧪  和 ABC。")

    def test_insertions_preserve_anchor_and_question_across_reopen(self):
        target = dict(start=8, end=11, quote="ABC")
        revision = self.doc()["annotations"]["revision"]
        self.request(
            "annotate",
            op="add",
            revision=revision,
            kind="underline",
            color="green",
            **target,
        )
        self.ask("prior", suggestion("hide"))
        self.request("canvasEdit", op="insertBefore", text="🔍", **target)
        self.request(
            "canvasEdit", op="insertAfter", text="！", start=9, end=12, quote="ABC"
        )
        doc = self.doc()
        self.assertEqual(doc["text"], "🧪 ABC 和 🔍ABC！")
        for at, entry in zip([8, 12], doc["history"][-2:]):
            self.assertEqual(entry["span"], dict(start=at, end=at, length=1))
        self.request("close")
        self.w.open_file(self.path)
        self.assertEqual(
            self.doc()["annotations"]["items"], doc["annotations"]["items"]
        )
        (mark,) = self.doc()["annotations"]["items"]
        self.assertFalse(mark["orphaned"])
        self.assertEqual((mark["start"], mark["end"]), (9, 12))
        item = next(j for j in self.w.view()["chat"] if j["id"] == "prior")
        self.assertEqual(item["suggestion"], dict(op="hide"))
        self.assertEqual(item["target"], dict(version=2, start=9, end=12))
        with self.assertRaises(ReaderError):
            self.request(
                "canvasEdit",
                op="delete",
                opened=doc["opened"],
                start=9,
                end=12,
                quote="ABC",
            )
