"""PDF positions are visual metadata only, never a replacement target."""

import unittest
from importlib.util import find_spec

from pdf_reflow import _line_offsets, page_geometry


class GeometryTests(unittest.TestCase):
    def test_matching_page_preserves_duplicate_lines(self):
        self.assertEqual(list(_line_offsets("samesame", ["same", "same"])), [0, 4])

    def test_reordered_page_matches_distinct_lines_but_skips_ambiguous_ones(self):
        rows = ["same", "leftOpenAI", "rightOpenAI", "same", "label"]
        text = "rightOpenAIsamesameleftOpenAIlabel"
        self.assertEqual(
            list(_line_offsets(text, rows)),
            [None, text.index("left"), 0, None, text.index("label")],
        )
        # Even a unique line in the canonical text is unsafe if the PDF
        # has two identical candidate lines, and vice versa.
        self.assertEqual(list(_line_offsets("abc", ["abc", "abc"])), [None, None])
        self.assertEqual(list(_line_offsets("abcabc", ["abc"])), [None])

    def test_overlapping_candidates_do_not_compete_for_the_same_offset(self):
        self.assertEqual(
            list(_line_offsets("ABCBtail", ["AB", "BC", "tail"])), [None, None, 4]
        )

    @unittest.skipUnless(find_spec("pymupdf"), "Optional PDF adapter not installed")
    def test_rotated_and_cropped_character_boxes_use_page_offsets(self):
        import pymupdf

        for angle in (0, 90, 180, 270):
            with self.subTest(angle=angle), pymupdf.open() as doc:
                page = doc.new_page(width=640, height=780)
                page.insert_text((145, 105), "ABC, ABC.")
                page.set_cropbox(pymupdf.Rect(10, 20, 590, 735))
                page.set_rotation(angle)
                expected = page.search_for("ABC")[1] * page.rotation_matrix
                lines = page_geometry(doc.tobytes(), 1, "ABC,\n  ABC.", 12)
                boxes = [b for line in lines for b in line if 19 <= b[0] < 22]
                self.assertEqual([b[0] for b in boxes], [19, 20, 21])
                w, h = page.rect.width, page.rect.height
                actual = [
                    min(b[1] for b in boxes) * w,
                    min(b[2] for b in boxes) * h,
                    max(b[3] for b in boxes) * w,
                    max(b[4] for b in boxes) * h,
                ]
                for x, y in zip(actual, expected):
                    self.assertAlmostEqual(x, y, delta=0.01)
