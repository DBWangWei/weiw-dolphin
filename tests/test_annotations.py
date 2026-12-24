"""Persistence, anchors and failure isolation for local annotation sidecars."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from annotations import MAX_ITEMS, AnnotationStore, mark_ranges
from errors import ReaderError
from file_store import StoredFile


class MatchTests(unittest.TestCase):
    def test_pdf_layout_whitespace_and_case_but_never_between_pages(self):
        a = "🧪 ABELIAN\n  group, abelian"
        b = "group and abelian\u00a0group."
        doc = SimpleNamespace(
            format="pdf",
            text=a + "\n\n" + b,
            pdf_spans=[[0, len(a)], [len(a) + 2, len(a) + 2 + len(b)]],
        )
        ranges = mark_ranges(doc, "abelian group")
        self.assertEqual(
            [doc.text[i:j] for i, j in ranges],
            ["ABELIAN\n  group", "abelian\u00a0group"],
        )
        self.assertEqual(mark_ranges(doc, "abelian group", exact=True), [])

    def test_limit_counts_real_non_overlapping_matches(self):
        doc = SimpleNamespace(format="markdown", text="x" * (MAX_ITEMS + 1))
        with self.assertRaises(ReaderError):
            mark_ranges(doc, "x")
        self.assertEqual(len(mark_ranges(doc, "xx")), MAX_ITEMS // 2)


class Annotations(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.path = self.root / "第一稿 讲稿.md"
        self.path.write_bytes("🧪 ABC 和 ABC\r\n结论\r\n".encode("utf-8"))
        self.sidecar = self.path.with_name(self.path.name + ".weiw.json")
        self.open()

    def open(self, path=None):
        self.doc = StoredFile(path or self.path, self.root / "data")
        self.addCleanup(self.doc.close)
        self.store = AnnotationStore(self.doc)

    def edit(self, op, **kwargs):
        self.store.edit(dict(op=op, revision=self.store.view()["revision"], **kwargs))

    def add(self, **kwargs):
        fields = dict(start=8, end=11, quote="ABC", kind="highlight")
        self.edit("add", **dict(fields, **kwargs))
        return self.store.view()["items"][-1]

    def replace(self, a, b, value, *, notify=True):
        self.doc.commit(
            self.doc.version,
            self.doc.text[:a] + value + self.doc.text[b:],
            "revision",
            span=dict(start=a, end=b, length=len(value)),
        )
        if notify:
            self.store.changed()

    def batch(self, ranges, **kwargs):
        request = dict(revision=self.store.revision, kind="highlight", color="green")
        return self.store.add_many(ranges=ranges, **dict(request, **kwargs))

    def test_batch_persists_distinct_matches_once_without_changing_source(self):
        original = self.path.read_bytes()
        self.add(color="green")
        self.add(start=2, end=5, quote="ABC", color="blue")
        self.add(start=2, end=5, quote="ABC", color="green", kind="underline")
        self.add(start=2, end=5, quote="ABC", color="green", note="笔记")
        prior = self.store.view()
        hits = [(2, 5), (8, 11), (2, 5), (0, 1)]
        with patch.object(self.store, "_save", wraps=self.store._save) as save:
            self.assertEqual(self.batch(hits), 2)
            applied = self.store.view()
            self.assertNotEqual(applied["revision"], prior["revision"])
            self.assertEqual(applied["items"][:4], prior["items"])
            self.assertEqual([r["quote"] for r in applied["items"][4:]], ["ABC", "🧪"])
            self.assertEqual(self.batch(hits), 0)
            self.assertEqual(self.batch([]), 0)
            self.assertEqual(self.store.view(), applied)
            save.assert_called_once()
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.doc.version, 0)
        self.doc.close()
        self.open()
        self.assertEqual(self.store.view()["items"], applied["items"])

    def test_batch_orphan_at_same_range_is_not_a_duplicate(self):
        self.add(color="green")
        self.replace(8, 11, "DEF")
        self.assertEqual(self.batch([(8, 11)]), 1)
        old, new = self.store.view()["items"]
        self.assertTrue(old["orphaned"])
        self.assertFalse(new["orphaned"])
        self.assertEqual((old["quote"], new["quote"]), ("ABC", "DEF"))

    def test_batch_rejects_invalid_or_stale_input_without_partial_writes(self):
        stale = self.store.revision
        self.add()
        before, data = self.store.view(), self.sidecar.read_bytes()
        for fields in (
            dict(revision=stale),
            dict(kind="note", note=" "),
            dict(color="unknown"),
            dict(note="a" * 8001),
            dict(kind="unknown"),
        ):
            with self.subTest(fields=list(fields)), self.assertRaises(ReaderError):
                self.batch([(2, 5)], **fields)
        for bad in ((-1, 2), (2, 2), (True, 5), (8, 100), (1, 2), (8,), None):
            with self.subTest(bad=bad), self.assertRaises(ReaderError):
                self.batch([(2, 5), bad])
        self.assertEqual(self.store.view(), before)
        self.assertEqual(self.sidecar.read_bytes(), data)
        self.replace(0, 1, "X", notify=False)
        with self.assertRaises(ReaderError):
            self.batch([(2, 5)])
        self.assertEqual(self.sidecar.read_bytes(), data)

    def test_batch_capacity_counts_only_new_marks_and_aborts_on_overflow(self):
        self.replace(0, 0, "X" * (MAX_ITEMS + 1))
        hits = [(i, i + 1) for i in range(MAX_ITEMS + 1)]
        with self.assertRaises(ReaderError):
            self.batch(hits)
        self.assertFalse(self.sidecar.exists())
        self.assertEqual(self.store.view()["items"], [])
        self.assertEqual(self.batch(hits[:-1]), MAX_ITEMS)
        self.assertEqual(self.batch(hits[:-1]), 0)
        before, data = self.store.view(), self.sidecar.read_bytes()
        with self.assertRaises(ReaderError):
            self.batch(hits)
        self.assertEqual(self.store.view(), before)
        self.assertEqual(self.sidecar.read_bytes(), data)

    def test_batch_disk_failure_keeps_existing_marks_and_revision(self):
        self.add(color="green")
        before, data = self.store.view(), self.sidecar.read_bytes()
        for failure in (
            patch("annotations.os.replace", side_effect=OSError("disk full")),
            patch("annotations._MAX_BYTES", len(data) + 1),
        ):
            with failure, self.assertRaises(ReaderError):
                self.batch([(0, 1), (2, 5)])
            self.assertEqual(self.store.view(), before)
            self.assertEqual(self.sidecar.read_bytes(), data)
            self.assertFalse(list(self.root.glob(".weiw-annotations-*")))
        self.sidecar.write_bytes(b"external changes")
        for hits in ([(8, 11)], [(2, 5), (8, 11)]):
            with self.assertRaises(ReaderError):
                self.batch(hits)
        self.assertEqual(self.store.view(), before)
        self.assertEqual(self.sidecar.read_bytes(), b"external changes")

    def test_roundtrip_is_separate_and_portable(self):
        original = self.path.read_bytes()
        self.assertFalse(self.sidecar.exists())
        for i, kind in enumerate(("highlight", "underline", "strike", "note")):
            self.add(
                kind=kind, color=("yellow", "blue", "green", "pink")[i], note="说明 📝"
            )
        first = self.store.view()["items"][0]
        self.edit("update", id=first["id"], color="purple", note="修改")
        self.assertEqual(self.store.view()["items"][0]["start"], 8)
        self.assertEqual(self.store.view()["items"][0]["color"], "purple")
        self.edit("remove", id=first["id"])
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.doc.version, 0)
        saved = self.sidecar.read_text(encoding="utf-8")
        self.assertNotIn(str(self.root), saved)
        self.assertNotIn("结论", saved)
        expected = self.store.view()["items"]
        self.doc.close()
        self.open()
        self.assertEqual(self.store.view()["items"], expected)
        relocated = self.root / "另存.md"
        relocated.write_bytes(original.replace(b"\r\n", b"\n"))
        shutil.copyfile(self.sidecar, relocated.with_name("另存.md.weiw.json"))
        self.open(relocated)
        self.assertEqual(self.store.view()["items"], expected)
        self.assertFalse(any(i["orphaned"] for i in expected))

    def test_stale_and_incorrect_inputs_are_rejected(self):
        bad = [
            dict(start=True),
            dict(end=11.0),
            dict(start=-1),
            dict(quote="XYZ"),
            dict(kind="note", note="  "),
            dict(note="a" * 8001),
            dict(color="#ffff00"),
            dict(kind="unknown"),
            dict(note="\0"),
        ]
        for fields in bad:
            with self.subTest(fields=list(fields)), self.assertRaises(ReaderError):
                self.add(**fields)
        self.assertFalse(self.sidecar.exists())
        old = self.store.view()["revision"]
        item = self.add()
        saved = self.sidecar.read_bytes()
        with self.assertRaises(ReaderError):
            self.store.edit(dict(op="remove", id=item["id"], revision=old))
        with self.assertRaises(ReaderError):
            self.edit("update", id=item["id"], kind="note")
        with self.assertRaises(ReaderError):
            self.edit("remove", id="unknown")
        self.assertEqual(self.sidecar.read_bytes(), saved)

    def test_exact_disjoint_span_rebases_even_duplicate_text(self):
        self.add()
        self.replace(0, 4, "🧪 ABC ")
        self.replace(10, 10, "🖊️")
        self.replace(15, 15, "！")
        actual = self.store.view()["items"][0]
        self.assertEqual(actual["start"], 12)
        self.assertEqual(self.doc.text[actual["start"] : actual["end"]], "ABC")
        self.assertFalse(actual["orphaned"])
        self.doc.close()
        self.open()
        self.assertEqual(self.store.view()["items"][0], actual)

    def test_overlap_orphans_and_exact_restore_revives(self):
        self.add()
        self.replace(8, 11, "DEF")
        orphan = self.store.view()["items"][0]
        self.assertTrue(orphan["orphaned"])
        self.assertEqual(orphan["quote"], "ABC")
        self.doc.close()
        self.open()
        self.assertTrue(self.store.view()["items"][0]["orphaned"])
        self.doc.commit(1, self.doc.at(0), "restore")
        self.store.changed()
        self.assertFalse(self.store.view()["items"][0]["orphaned"])

    def test_manual_save_keeps_only_unambiguous_anchors(self):
        duplicate = self.add()
        self.add(start=12, end=14, quote="结论", kind="note", note="修改")
        self.doc.commit(0, "前言\n" + self.doc.text, "edit")
        self.store.changed()
        lost, kept = self.store.view()["items"]
        self.assertTrue(lost["orphaned"])
        self.assertEqual(kept["start"], 15)
        self.assertFalse(kept["orphaned"])
        self.edit("remove", id=duplicate["id"])
        self.assertEqual(self.store.view()["items"], [kept])

    def test_external_source_change_never_uses_stale_offsets(self):
        self.add()
        self.path.write_bytes("🧪 ABC 和 ABC 和 ABC\n".encode())
        with self.assertRaises(ReaderError):
            self.add()
        before = self.sidecar.read_bytes()
        self.doc.close()
        self.open()
        self.assertTrue(self.store.view()["items"][0]["orphaned"])
        self.assertEqual(before, self.sidecar.read_bytes())

    def test_save_interruption_recovers_from_verified_history(self):
        self.add()
        self.replace(0, 0, "新", notify=False)
        self.doc.close()
        self.open()
        item = self.store.view()["items"][0]
        self.assertEqual(item["start"], 9)
        self.assertFalse(item["orphaned"])

    def test_recovery_does_not_rewrite_invalid_prior_anchor(self):
        self.add()
        self.replace(0, 0, "新", notify=False)
        self.doc.close()
        data = json.loads(self.sidecar.read_bytes())
        data["items"][0]["quote"] = "DEF"
        damaged = json.dumps(data).encode()
        self.sidecar.write_bytes(damaged)
        self.open()
        self.assertTrue(self.store.view()["warning"])
        with self.assertRaises(ReaderError):
            self.add()
        self.assertEqual(self.sidecar.read_bytes(), damaged)

    def test_stale_sidecar_rejected_and_source_commit_not_undone(self):
        item = self.add()
        external = AnnotationStore(self.doc)
        external.edit(
            dict(
                revision=external.view()["revision"],
                op="update",
                id=item["id"],
                color="orange",
            )
        )
        saved = self.sidecar.read_bytes()
        with self.assertRaises(ReaderError):
            self.edit("remove", id=item["id"])
        self.replace(0, 0, "新")
        self.assertIn("正文已保存", self.store.view()["warning"])
        self.assertEqual(self.doc.version, 1)
        self.assertEqual(self.sidecar.read_bytes(), saved)
        self.doc.close()
        self.open()
        current = self.store.view()["items"][0]
        self.assertEqual((current["color"], current["start"]), ("orange", 9))

    def test_invalid_sidecar_preserved(self):
        self.add()
        data = json.loads(self.sidecar.read_text(encoding="utf-8"))
        for other in (
            b"<invalid>",
            b"{}",
            b"\xff",
            b"[]",
            json.dumps(dict(data, version=2)).encode(),
            json.dumps(dict(data, items=data["items"] * 2)).encode(),
            json.dumps(
                dict(data, items=[dict(data["items"][0], quote="DEF")])
            ).encode(),
        ):
            with self.subTest(sample=other[:40]):
                self.sidecar.write_bytes(other)
                self.store = AnnotationStore(self.doc)
                self.assertTrue(self.store.view()["warning"])
                with self.assertRaises(ReaderError):
                    self.add()
                self.assertEqual(other, self.sidecar.read_bytes())

    def test_external_creation_and_failed_replace_do_not_clobber(self):
        self.sidecar.write_bytes(b"unrelated")
        with self.assertRaises(ReaderError):
            self.add()
        self.assertEqual(self.sidecar.read_bytes(), b"unrelated")
        self.sidecar.unlink()
        self.add()
        saved, view = self.sidecar.read_bytes(), self.store.view()
        with patch("annotations.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(ReaderError):
                self.add()
        self.assertEqual(self.store.view(), view)
        self.assertEqual(self.sidecar.read_bytes(), saved)
        self.assertFalse(list(self.root.glob(".weiw-annotations-*")))

    @unittest.skipIf(os.name == "nt", "Special file tests require POSIX permissions")
    def test_symlink_hardlink_and_pipe_are_refused(self):
        self.add()
        target = self.root / "保留文件"
        self.sidecar.rename(target)
        original = target.read_bytes()
        for create in (
            lambda: self.sidecar.symlink_to(target),
            lambda: os.link(target, self.sidecar),
            lambda: os.mkfifo(self.sidecar),
        ):
            create()
            self.store = AnnotationStore(self.doc)
            self.assertTrue(self.store.view()["warning"])
            with self.assertRaises(ReaderError):
                self.add()
            self.sidecar.unlink()
            self.assertEqual(target.read_bytes(), original)
