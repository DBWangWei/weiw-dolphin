"""Local edit plans are pure, version-bound and usable with Workspace.propose."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from canvas_edits import plan_edit
from errors import ReaderError


def changes(offsets, old, new):
    return dict(
        op="patches",
        whole=True,
        changes=[
            dict(op="replace", start=i, end=i + len(old), quote=old, text=new)
            for i in offsets
        ],
    )


class CanvasEdits(unittest.TestCase):
    def setUp(self):
        self.doc = SimpleNamespace(text="🧪 ABC 与 ABC", version=7, format="markdown")
        self.selection = dict(start=8, end=11, quote="ABC")

    def test_local_edit_uses_the_exact_occurrence_and_keeps_the_input(self):
        for op, replacement in [
            ("replace", "前\n后"),
            ("insertBefore", "前\n后ABC"),
            ("insertAfter", "ABC前\n后"),
            ("delete", ""),
        ]:
            with self.subTest(op=op):
                raw = dict(self.selection, op=op)
                if op != "delete":
                    raw["text"] = "前\r\n后"
                scope, span, text = plan_edit(self.doc, raw)
                self.assertEqual(scope, "selection")
                self.assertEqual(span, {"version": 7, "start": 8, "end": 11})
                self.assertEqual(text, replacement)
                self.assertEqual(self.doc.text, "🧪 ABC 与 ABC")
                self.assertEqual(self.doc.version, 7)

    def test_html_preview_escapes_only_the_supplied_fragment(self):
        self.doc.format = "html"
        self.doc.text = "<p>abc &amp; xyz</p>"
        raw = dict(start=3, end=16, quote="abc &amp; xyz", text="<br>&", view="preview")
        for op, expected in [
            ("insertBefore", "&lt;br&gt;&amp;abc &amp; xyz"),
            ("insertAfter", "abc &amp; xyz&lt;br&gt;&amp;"),
            ("replace", "&lt;br&gt;&amp;"),
        ]:
            with self.subTest(op=op):
                self.assertEqual(plan_edit(self.doc, dict(raw, op=op))[2], expected)
        raw.update(op="replace", view="source")
        self.assertEqual(plan_edit(self.doc, raw)[2], "<br>&")

    def test_document_edits_keep_raw_source_and_bind_all_of_it(self):
        self.doc.format = "html"
        self.doc.text = "<p>aaa AaA</p>"
        whole = {"version": 7, "start": 0, "end": len(self.doc.text), "whole": True}
        edits = [
            (dict(op="replace", text="<em>你\r好</em>"), "<em>你\n好</em>"),
            (
                changes([3], "aa", "<b>X</b>"),
                "<p><b>X</b>a AaA</p>",
            ),
            (changes([3, 4, 5, 8], "a", ""), "<p> AA</p>"),
        ]
        for raw, expected in edits:
            with self.subTest(raw=raw):
                self.assertEqual(
                    plan_edit(self.doc, dict(raw, whole=True)),
                    ("document", whole, expected),
                )

    def test_replace_all_is_literal_and_does_not_rescan_replacements(self):
        self.doc.text = ".*\n.*\n.*"
        raw = changes([0, 3], ".*\n", ".*.*")
        self.assertEqual(plan_edit(self.doc, raw)[2], ".*" * 5)

    def test_move_is_an_atomic_reorder_in_pre_edit_coordinates(self):
        self.doc.text = "🧪ABC中文"
        span = dict(version=7, start=0, end=6, whole=True)
        raw = dict(op="move", view="source", start=1, end=4, quote="ABC")
        for dest, expected in [(0, "ABC🧪中文"), (5, "🧪中ABC文"), (6, "🧪中文ABC")]:
            with self.subTest(dest=dest):
                self.assertEqual(
                    plan_edit(self.doc, dict(raw, destination=dest)),
                    ("document", span, expected),
                )

    def test_reject_move_inside_range_at_edges_or_without_change(self):
        self.doc.text = "ABCABC"
        raw = dict(op="move", view="source", start=0, end=3, quote="ABC")
        for dest in (None, -1, 0, 1, 2, 3, 6, 7, 4.0, "4", False):
            with self.subTest(dest=dest), self.assertRaises(ReaderError):
                plan_edit(self.doc, dict(raw, destination=dest))
        with self.assertRaises(ReaderError):
            plan_edit(self.doc, dict(raw, destination=5, view="preview"))

    def test_reject_mismatched_ranges_malformed_input_and_ungranted_scope(self):
        raw = dict(self.selection, op="replace", text="DEF")
        for changes in (
            {"start": True},
            {"start": -1},
            {"start": 8.0},
            {"end": 12},
            {"end": 8, "quote": ""},
            {"start": 9, "end": 8},
            {"quote": "abc"},
            {"quote": None},
            {"text": []},
            {"text": "bad\0"},
            {"text": "\ud800"},
            {"op": "run"},
            {"op": ["replace"]},
            {"view": "original"},
            {"whole": 1},
            {"op": "insertBefore", "text": ""},
            {"op": "insertAfter", "whole": True},
            {"op": "delete", "whole": True},
        ):
            with self.subTest(changes=changes), self.assertRaises(ReaderError):
                plan_edit(self.doc, dict(raw, **changes))
        for invalid in (None, {}, "delete", {"op": "replace", "whole": True}):
            with self.subTest(raw=invalid), self.assertRaises(ReaderError):
                plan_edit(self.doc, invalid)
        for op in ("insertAfter", "insertBefore", "move", "delete", "replace"):
            with self.subTest(op=op), self.assertRaises(ReaderError):
                plan_edit(self.doc, dict(op=op, text="x", view="source"))

    def test_explicit_disjoint_exact_ranges_and_document_permission_required(self):
        raw = changes([2, 8], "ABC", "DEF")
        for data in [
            dict(raw, whole=False),
            dict(raw, whole="true"),
            dict(raw, changes=[]),
            changes([2, 2], "ABC", "DEF"),
            changes([8, 2], "ABC", "DEF"),
            changes([2], "XYZ", "123"),
            changes([8], "ABC", "ABC"),
            changes([8], "ABC", False),
        ]:
            with self.subTest(data=data), self.assertRaises(ReaderError):
                plan_edit(self.doc, data)

    def test_limit_applies_to_final_size_including_escaped_text(self):
        self.doc.text = "aaa"
        self.doc.format = "html"
        with patch("canvas_edits.MAX_TEXT", 6):
            for raw in [
                dict(op="replace", whole=True, text="a" * 7),
                changes([0, 1, 2], "a", "xxx"),
                dict(op="insertBefore", start=0, end=1, quote="a", text="abcd"),
                dict(op="replace", start=0, end=1, quote="a", text="&"),
            ]:
                with self.subTest(raw=raw), self.assertRaises(ReaderError):
                    plan_edit(self.doc, raw)
            self.assertEqual(
                plan_edit(self.doc, changes([0, 1, 2], "a", "xx"))[2],
                "xxxxxx",
            )
