import random
import unittest

from ranges import (
    RangeConflict,
    apply_patches,
    make_patches,
    overlaps,
    rebase_parts,
    rebase_patches,
    replacement_patches,
)


def span(start, end, key="p"):
    return {"id": key, "start": start, "end": end}


def edit(start, end, text, key="p"):
    return dict(span(start, end, key), text=text)


def event(version, before, after, patches=None, kind="revision", target=None):
    return dict(
        version=version,
        kind=kind,
        target=target,
        request={} if patches is None else {"patches": patches},
        changes=[dict(id="p", before=before, after=after)],
    )


class TestRanges(unittest.TestCase):
    def test_overlap(self):
        selected = [span(2, 6), span(1, 3, "q")]
        for part in [
            span(1, 3),
            span(5, 8),
            span(2, 6),
            span(1, 9),
            span(3, 5),
            span(3, 3),
            span(0, 2, "q"),
        ]:
            self.assertTrue(overlaps(selected, [part]), part)
            self.assertTrue(overlaps([part], selected), part)
        for part in [span(0, 2), span(6, 8), span(2, 2), span(6, 6), span(0, 10, "r")]:
            self.assertFalse(overlaps(selected, [part]), part)

    def test_precise_repeat_and_deletion(self):
        blocks = {"p": "ABCABCABC"}
        # Every ABC deletion generates the same output, but must lock a distinct copy.
        for start in (0, 3, 6):
            selection = [span(start, start + 3)]
            patches = make_patches(blocks, {"p": "ABCABC"}, selection)
            self.assertEqual(patches, [edit(start, start + 3, "")])
            self.assertEqual(apply_patches(blocks, patches), {"p": "ABCABC"})
        hist = [event(1, blocks["p"], "ABCABC", [edit(3, 6, "")])]
        self.assertEqual(rebase_parts([span(6, 9)], hist, 0), [span(3, 6)])
        with self.assertRaises(RangeConflict):
            rebase_parts([span(3, 6)], hist, 0)

    def test_disjoint_revisions_either_order(self):
        blocks = {"p": "猫🔥甲乙ABC试验", "q": "原样保留"}
        a = make_patches(blocks, {"p": "猫🔥第一部分ABC试验"}, [span(2, 4)])
        b = make_patches(blocks, {"p": "猫🔥甲乙😀试验"}, [span(4, 7)])
        for first, second in [(a, b), (b, a)]:
            intermediate = apply_patches(blocks, first)
            history = [event(1, blocks["p"], intermediate["p"], first)]
            adjusted = rebase_patches(second, history, 0)
            self.assertIsNot(adjusted[0], second[0])
            self.assertEqual(
                apply_patches(intermediate, adjusted), {"p": "猫🔥第一部分😀试验"}
            )
        self.assertEqual(a, [edit(2, 4, "第一部分")])
        self.assertEqual(b, [edit(4, 7, "😀")])

    def test_context_changes_and_legacy_history(self):
        blocks = {"p": "x ABC 123 DEF y", "q": "联系"}
        updates = {"p": "prefix ABC 123 GHI end", "q": "连接"}
        patches = make_patches(blocks, updates, [span(10, 13)])
        self.assertEqual(apply_patches(blocks, patches), updates)
        for saved in (None, patches):
            hist = [event(1, blocks["p"], updates["p"], saved)]
            self.assertEqual(rebase_parts([span(6, 9)], hist, 0), [span(11, 14)])
            with self.assertRaises(RangeConflict):
                rebase_patches([edit(9, 12, "xyz")], hist, 0)
        # In an old record without an exact patch we cannot identify which copy was removed.
        with self.assertRaises(RangeConflict):
            rebase_parts([span(1, 2)], [event(1, "xababy", "xaby")], 0)

    def test_multiple_edits_per_event_and_boundaries(self):
        old = "0123456789"
        edits = [edit(4, 4, "🙂"), edit(0, 2, "X"), edit(7, 7, "more")]
        new = apply_patches({"p": old}, edits)["p"]
        self.assertEqual(new, "X23🙂456more789")
        hist = [event(1, old, new, edits)]
        self.assertEqual(
            rebase_parts([span(4, 7), span(2, 4), span(7, 10)], hist, 0),
            [span(4, 7), span(1, 3), span(11, 14)],
        )
        with self.assertRaises(RangeConflict):
            rebase_parts([span(3, 5)], hist, 0)
        with self.assertRaises(RangeConflict):
            rebase_patches([edit(4, 4, "another")], hist, 0)

    def test_undo_redo_restore(self):
        quote = [span(1, 4)]
        shifted = [span(3, 6)]
        hist = [
            event(1, "xABCy", "xxxABCy", [edit(0, 1, "xxx")]),
            event(2, "xxxABCy", "xxxGHIy", [edit(3, 6, "GHI")]),
            event(3, "xxxGHIy", "xxxABCy", kind="undo", target=1),
            event(4, "xxxABCy", "xxxGHIy", kind="redo", target=2),
            event(5, "xxxGHIy", "xABCy", kind="restore", target=0),
        ]
        for n in (2, 4):
            with self.assertRaises(RangeConflict):
                rebase_parts(quote, hist[:n], 0)
        self.assertEqual(rebase_parts(quote, hist[:3], 0), shifted)
        self.assertEqual(rebase_parts(shifted, hist[:3], 1), shifted)
        self.assertEqual(rebase_parts(quote, hist, 0), quote)
        self.assertEqual(rebase_parts(quote, hist, 5), quote)
        # Old history may omit target, but exact original block recovery is sufficient.
        hist[-1].pop("target")
        self.assertEqual(rebase_parts(quote, hist, 0), quote)

    def test_exact_replacement_preserves_unicode_whitespace(self):
        blocks = {"p": "😀前ABCABC后", "q": "保留"}
        selected = [span(5, 8)]
        patches = replacement_patches(blocks, selected, " GHI\n甲 ")
        self.assertEqual(patches, [edit(5, 8, " GHI\n甲 ")])
        self.assertEqual(apply_patches(blocks, patches), {"p": "😀前ABC GHI\n甲 后"})
        self.assertEqual(replacement_patches(blocks, selected, "ABC"), [])
        self.assertEqual(blocks["p"], "😀前ABCABC后")

    def test_cross_paragraph_substitution(self):
        blocks = {"p": "前A", "q": "B", "r": "C后", "s": "无关"}
        selected = [span(1, 2), span(0, 1, "q"), span(0, 1, "r")]
        info = {k: {"group": "1:speech"} for k in blocks}
        for text, expected in [
            ("GHI", {"p": "前GHI后", "q": "", "r": ""}),
            ("G\nHI", {"p": "前G", "q": "", "r": "HI后"}),
            ("G\nH\nI", {"p": "前G", "q": "H", "r": "I后"}),
            ("G\nH\nI\nJ", {"p": "前G", "q": "H", "r": "I\nJ后"}),
        ]:
            patches = replacement_patches(blocks, selected, text, info)
            self.assertEqual(apply_patches(blocks, patches), expected)
        info["r"]["group"] = "1:reason"
        patches = replacement_patches(blocks, selected, "GHI", info)
        self.assertEqual(
            apply_patches(blocks, patches), {"p": "前GHI", "q": "", "r": "后"}
        )
        patches = replacement_patches(blocks, selected[::2], "GHI")
        self.assertEqual(apply_patches(blocks, patches), {"p": "前GHI", "r": "后"})
        self.assertEqual(selected[-1], span(0, 1, "r"))

    def test_bad_changes_fail_closed(self):
        for patches in (
            [edit(-1, 1, "X")],
            [edit(1, 4, "X")],
            [edit(2, 1, "X")],
            [edit(0, 2, "X"), edit(1, 3, "Y")],
            [edit(2, 2, "X"), edit(2, 2, "Y")],
        ):
            with self.assertRaises(RangeConflict):
                apply_patches({"p": "ABC"}, patches)
        with self.assertRaises(RangeConflict):
            rebase_parts([span(1, 2)], [event(1, "ABC", "XBC", [edit(0, 1, "Y")])], 0)
        with self.assertRaises(RangeConflict):
            rebase_parts(
                [span(1, 2)], [event(1, "ABC", "XBC"), event(2, "YBC", "ZBC")], 0
            )

    def test_generated_round_trips(self):
        rng = random.Random(917)
        for _ in range(300):
            old, new = (
                "".join(rng.choices("甲甲乙丙Aa💬\n", k=rng.randrange(35)))
                for _ in range(2)
            )
            blocks = {"p": old, "q": "untouched"}
            a, b = sorted((rng.randrange(len(old) + 1), rng.randrange(len(old) + 1)))
            patches = make_patches(blocks, {"p": new}, [span(a, b)])
            self.assertEqual(
                {**blocks, **apply_patches(blocks, patches)},
                {"p": new, "q": "untouched"},
            )


if __name__ == "__main__":
    unittest.main()
