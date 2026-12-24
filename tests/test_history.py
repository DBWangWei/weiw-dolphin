import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from history import Conflict, Journal


class ReaderLogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "修订.sqlite"
        self.init = {"s01.p1": "标题", "s01.p2": "段落", "s02.p1": "甲乙"}
        self.request = {
            "message": "Revise: 修改",
            "quote": "标",
            "page": 1,
            "ids": ["s01.p1"],
            "offset": [0, 1],
        }
        self.j = Journal(self.path, self.init)

    def edit(self, base, a, b=None):
        updates = {"s01.p1": a}
        if b is not None:
            updates["s01.p2"] = b
        return self.j.record(base, "revision", self.request, "已修改", updates)

    def test_initial_and_chats(self):
        s = self.j.state()
        self.assertEqual(s["blocks"], self.init)
        self.assertEqual(s["version"], 0)
        self.assertEqual(s["history"][0]["kind"], "initial")
        self.assertFalse(s["canUndo"] or s["canRedo"])
        self.assertIsNotNone(datetime.fromisoformat(s["history"][0]["time"]).tzinfo)
        self.j.record(
            0, "question", {**self.request, "message": "为什么？"}, "解释", {}
        )
        s2 = self.edit(0, "标题")
        self.assertEqual(s["history"], s2["history"])
        self.assertEqual(len(s2["chat"]), 2)
        self.assertEqual(s2["chat"][1]["request"], self.request)
        self.assertEqual(self.j.state(), json.loads(json.dumps(s2)))

    def test_undo_redo_across_restart(self):
        a = self.edit(0, "A", "B")
        self.assertEqual(
            a["history"][1]["changes"],
            [
                {"id": "s01.p1", "before": "标题", "after": "A"},
                {"id": "s01.p2", "before": "段落", "after": "B"},
            ],
        )
        b = self.edit(1, "C")
        self.assertEqual(self.j.move(2, "undo")["blocks"], a["blocks"])
        s = self.j.move(3, "undo")
        self.assertEqual(s["blocks"], self.init)
        self.assertFalse(s["canUndo"])
        self.assertTrue(s["canRedo"])
        self.edit(4, "标题")
        self.j = Journal(self.path, self.init)
        self.assertEqual(self.j.move(4, "redo")["blocks"], a["blocks"])
        t = self.j.move(5, "redo")
        self.assertEqual(t["blocks"], b["blocks"])
        self.assertFalse(t["canRedo"])
        self.assertEqual([r["target"] for r in t["history"][3:]], [1, 0, 1, 2])

    def test_branch_restore_undo(self):
        a = self.edit(0, "one")
        b = self.edit(1, "two")
        self.j.move(2, "undo")
        c = self.edit(3, "three", "reworded")
        self.assertFalse(c["canRedo"])
        x = self.j.move(4, "restore", 2)
        self.assertEqual(x["blocks"], b["blocks"])
        self.assertEqual(self.j.move(5, "undo")["blocks"], c["blocks"])
        self.assertEqual(self.j.move(6, "undo")["blocks"], a["blocks"])
        self.j.move(7, "restore", 0)
        self.assertEqual(self.j.state()["blocks"], self.init)
        r = self.j.move(8, "restore", 6)
        self.assertEqual(r["blocks"], c["blocks"])
        self.assertEqual(r["history"][:5], c["history"])
        self.assertEqual(r["chat"], c["chat"])
        self.assertEqual(self.j.move(9, "restore", 9), r)
        self.assertEqual(self.j.move(9, "undo")["blocks"], self.init)

    def test_transactional_rejection(self):
        before = self.edit(0, "a")
        with self.assertRaises(Conflict):
            self.edit(0, "conflict")
        with self.assertRaises(Conflict):
            self.j.move(0, "undo")
        for bad in (
            lambda: self.j.record(
                1, "question", self.request, "ok", {"s01.p1": "edit"}
            ),
            lambda: self.j.record(1, "revision", self.request, "ok", {"bad": "edit"}),
            lambda: self.j.record(1, "revision", {"ids": ["bad"]}, "", {}),
            lambda: self.j.record(1, "revision", {"bad": object()}, "", {}),
            lambda: self.edit(1, 42),
            lambda: self.edit(True, "no"),
            lambda: self.j.move(1, "redo"),
            lambda: self.j.move(1, "restore", -1),
            lambda: self.j.move(1, "restore", True),
            lambda: self.j.move(1, "restore", 2),
            lambda: Journal(self.path, {"one": "foreign content"}),
        ):
            with self.assertRaises(ValueError):
                bad()
        self.assertEqual(before, self.j.state())

    def test_concurrent_requests(self):
        def attempt(value):
            try:
                self.edit(0, str(value))
                return True
            except Conflict:
                return False

        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(attempt, range(8))), 1)
        state = self.j.state()
        self.assertEqual(state["version"], 1)
        self.assertEqual(len(state["chat"]), 1)


if __name__ == "__main__":
    unittest.main()
