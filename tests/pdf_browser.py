"""Drive the bundled PDF.js in the authenticated workspace, without a Codex account."""

import json
import unittest
from importlib.util import find_spec
from unittest.mock import patch

from playwright.sync_api import expect

from pdf_reflow import extract_pdf
from tests.workspace_browser import WorkspaceBrowserCase


@unittest.skipUnless(find_spec("pymupdf"), "Optional PDF adapter not installed")
class PdfBrowserTests(WorkspaceBrowserCase):
    def setUp(self):
        import pymupdf

        super().setUp()
        self.pdf = self.home.parent / "样品对比.pdf"
        with pymupdf.open() as doc:
            for label in ("FRONT", "BACK"):
                page = doc.new_page(width=480, height=680)
                # A vector element that cannot come from the extracted text.
                page.draw_rect((32, 40, 448, 80), color=None, fill=(0, 0.45, 0.5))
                page.insert_text((44, 126), label + " ABC", fontsize=17)
                page.insert_text((44, 160), "样品对比", fontname="china-s", fontsize=13)
            self.original = doc.tobytes()
        self.pdf.write_bytes(self.original)
        self.open_pdf()

    def open_pdf(self):
        with patch("workspace.choose_files", return_value=[self.pdf]):
            self.page.click("#openFile")
            expect(self.page.locator(".pdf-page-number")).to_have_value("1")
        self.on_page(1, "FRONT")

    def on_page(self, number, label):
        expect(self.page.locator(".pdf-page-number")).to_have_value(str(number))
        layer = f'.pdf-page[data-page="{number}"] .textLayer'
        text = self.page.locator(layer + " span").filter(has_text=label).first
        expect(text).to_be_in_viewport()
        return layer

    def test_hover_long_note_scrolls_independently_and_retains_selection(self):
        p = self.page
        note = "核对标题\n" + ("测试文字与 <em> 标签。\n" * 360) + "批注结尾"
        p.evaluate(
            """text => canvasActions.annotate(canvasActions.find("FRONT")[0],text,"blue")""",
            note,
        )
        mark = p.locator('.pdf-page .canvas-mark[data-kind="note"]')
        expect(mark).to_be_visible()
        self.select("ABC", '.pdf-page[data-page="1"] .textLayer')
        rect = mark.bounding_box()
        p.mouse.move(rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2)
        panel = p.get_by_role("dialog", name="阅读批注")
        body = panel.get_by_role("region", name="批注全文")
        expect(panel).to_be_in_viewport(ratio=1)
        self.assertEqual(body.text_content(), note)
        expect(panel.locator("em")).to_have_count(0)
        box = body.bounding_box()
        p.mouse.move(
            box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=14
        )
        p.mouse.wheel(0, 100000)
        p.wait_for_function("""() => {
            const el = document.querySelector('.canvas-mark-tooltip [role="region"]');
            return el && el.scrollTop > 0 && el.scrollHeight-el.scrollTop<=el.clientHeight+2;
        }""")
        expect(panel).to_be_visible()
        self.assertEqual(mark.bounding_box(), rect)
        expect(p.locator("#quoteText")).to_have_text("ABC")
        p.keyboard.press("Escape")
        expect(panel).to_be_hidden()
        expect(p.locator("#quoteText")).to_have_text("ABC")
        self.assertEqual(self.pdf.read_bytes(), self.original)

    def test_theme_does_not_move_or_recolor_pdf_annotation_data(self):
        p = self.page
        p.evaluate("""async () => {
          const [r] = canvasActions.find("FRONT");
          await canvasActions.highlight(r, "green");
        }""")
        sheet = p.locator('.pdf-page[data-page="1"] canvas')

        def green_box():
            # ResizeObserver may replace the mark between a visibility check
            # and bounding_box(). Sample visibility and geometry in one frame.
            return p.wait_for_function(
                """() => {
                  const marks = document.querySelectorAll('.pdf-page .canvas-mark[data-color="green"]');
                  if (marks.length !== 1 || getComputedStyle(marks[0]).visibility !== 'visible') return false;
                  const rect = marks[0].getBoundingClientRect();
                  return rect.width && rect.height && rect.toJSON();
                }"""
            ).json_value()

        box = green_box()
        expect(sheet).to_have_css("mix-blend-mode", "multiply")
        p.click("#theme")
        p.click('[data-theme-id="dark"]')
        expect(sheet).not_to_have_css("filter", "none")
        self.assertEqual(box, green_box())
        p.click("#theme")
        p.click('[data-theme-id="light"]')
        expect(sheet).to_have_css("mix-blend-mode", "normal")
        expect(sheet).to_have_css("filter", "none")
        self.assertEqual(box, green_box())
        self.assertEqual(self.pdf.read_bytes(), self.original)

    def test_pdf_render_zoom_navigation_and_visible_context(self):
        p = self.page
        first = '.pdf-page[data-page="1"] canvas'
        # Read a pixel inside the teal rectangle in PDF coordinates. A blank
        # canvas, even next to a successfully loaded text layer, must fail.
        p.wait_for_function(
            """selector => {
              const c = document.querySelector(selector);
              if (!c?.width || !c.height) return false;
              const [r,g,b,a] = c.getContext('2d').getImageData(
                c.width / 2, c.height * 60 / 680, 1, 1).data;
              return a > 200 && r < 40 && g > 80 && b > 80;
            }""",
            arg=first,
        )
        width = p.locator(first).bounding_box()["width"]
        p.click(".pdf-zoom-in")
        p.wait_for_function(
            "([s,w]) => document.querySelector(s)?.getBoundingClientRect().width > w",
            arg=[first, width],
        )
        p.click(".pdf-zoom-out")
        self.on_page(1, "FRONT")
        p.fill("#query", "概括屏幕上的文字。")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_text("DEF GHI")
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertIn("FRONT", payload["context"])
        self.assertNotIn("BACK", payload["context"])
        p.click(".pdf-next")
        self.on_page(2, "BACK")
        p.click(".pdf-prev")
        self.on_page(1, "FRONT")
        self.assertEqual(self.pdf.read_bytes(), self.original)

    def test_offscreen_phrase_mark_navigates_zooms_and_reopens(self):
        import pymupdf

        p = self.page
        path = self.pdf.with_name("术语.pdf")
        with pymupdf.open() as doc:
            doc.new_page(width=480, height=960).insert_text((44, 126), "Introduction")
            doc.new_page(width=480, height=960).insert_text(
                (44, 730), "Example: an abelian group.", fontsize=17
            )
            original = doc.tobytes()
        path.write_bytes(original)

        def open_at_start():
            with patch("workspace.choose_files", return_value=[path]):
                p.click("#openFile")
                self.on_page(1, "Introduction")
            # The search target has no mounted text layer or canvas yet.
            expect(p.locator('.pdf-page[data-page="2"] .textLayer')).to_have_count(0)

        open_at_start()
        start = extract_pdf(original).index("abelian group")
        mark = dict(
            kind="highlight",
            start=start,
            end=start + len("abelian group"),
            color="green",
            note="",
        )
        with patch(
            "agent_runtime.run_turn",
            return_value=(
                dict(answer="建议标记。"),
                dict(op="marks", marks=[mark], count=1),
            ),
        ) as model:
            p.check("#whole")
            p.select_option("#actAccess", "annotate")
            p.fill("#query", "自动把所有提到abelian group的地方用绿色highlight")
            p.click("#agentAction")
            expect(p.locator(".suggestion")).to_contain_text("批注 · 1 处")
            expect(p.locator(".mark-preview")).to_contain_text("第 2 页")
        expect(p.locator("#annotationList b")).to_have_text("0")
        p.click(".mark-preview summary")
        p.click(".mark-preview button")
        expect(p.locator(".pdf-page-number")).to_have_value("2")
        expect(p.locator("#annotationList b")).to_have_text("0")
        p.click(".pdf-prev")
        self.on_page(1, "Introduction")
        p.click(".adoptAction")
        expect(p.locator(".batchInfo")).to_have_text("新增 1 处批注")
        selector = '.pdf-page[data-page="2"] .canvas-mark[data-kind="highlight"][data-color="green"]'
        mark = p.locator(selector)
        expect(mark).to_be_in_viewport()
        expect(p.locator(".pdf-page-number")).to_have_value("2")
        width = mark.bounding_box()["width"]
        p.click(".pdf-zoom-in")
        p.wait_for_function(
            "([s,w]) => document.querySelector(s)?.getBoundingClientRect().width > w",
            arg=[selector, width],
        )
        p.locator(".close-tab").last.click()
        expect(p.locator(".file-tab").filter(has_text=path.name)).to_have_count(0)
        open_at_start()
        p.evaluate("canvasActions.makeVisible('abelian group')")
        expect(mark).to_be_in_viewport()
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse(path.with_suffix(".revised.pdf").exists())
        model.assert_called_once()

    def test_highlights_follow_pdf_word_spacing_at_fit_width_and_zoom(self):
        import pymupdf

        p = self.page
        path = self.pdf.with_name("spacing.pdf")
        with pymupdf.open() as doc:
            page = doc.new_page(width=520, height=720)
            page.insert_text((36, 92), "Word spacing", fontname="helv")
            stream = page.get_contents()[0]
            # Change word spacing (Tw) only before the same word on each line.
            # PDF.js can fit the width of the full line while misplacing a substring.
            doc.update_stream(
                stream,
                doc.xref_stream(stream)
                + b"""
                BT /helv 16 Tf 36 570 Td
                1.44 Tw (We met the new team at ) Tj 0 Tw (OpenAI, then reviewed the plan.) Tj
                0 -30 Td
                -1.44 Tw (We met the new team at ) Tj 0 Tw (OpenAI, then reviewed the plan.) Tj
                ET""",
            )
            hits = page.search_for("OpenAI")
            size = page.rect
            self.assertEqual(len(hits), 2)
            doc.save(path)

        with patch("workspace.choose_files", return_value=[path]):
            p.click("#openFile")
            self.on_page(1, "OpenAI")
        p.evaluate(
            'async () => {for (const r of canvasActions.find("OpenAI")) await canvasActions.highlight(r,"green");}'
        )
        marks = p.locator('.pdf-page .canvas-mark[data-kind="highlight"]')
        canvas = p.locator(".pdf-page canvas")
        initial_width = canvas.bounding_box()["width"]
        for zoom in (False, True):
            if zoom:
                p.click(".pdf-zoom-in")
            expect(marks).to_have_count(2)
            # Compare to PDF coordinates, independent of the browser's text layer.
            sheet = canvas.bounding_box()
            if zoom:
                self.assertGreater(sheet["width"], initial_width)
            sx, sy = size.width / sheet["width"], size.height / sheet["height"]
            for i, hit in enumerate(hits):
                with self.subTest(zoom=zoom, line=i):
                    box = marks.nth(i).bounding_box()
                    left = (box["x"] - sheet["x"]) * sx
                    right = left + box["width"] * sx
                    mid = (box["y"] - sheet["y"] + box["height"] / 2) * sy
                    self.assertAlmostEqual(left, hit.x0, delta=1.5)
                    self.assertAlmostEqual(right, hit.x1, delta=1.5)
                    self.assertAlmostEqual(mid, (hit.y0 + hit.y1) / 2, delta=3)

    def test_pdf_marks_on_reordered_page_do_not_authorize_selection_edits(self):
        import pymupdf

        p = self.page
        path = self.pdf.with_name("out-of-order.pdf")
        with pymupdf.open() as doc:
            page = doc.new_page(width=480, height=960)
            # The PDF paints its last line first. PDF.js follows drawing order,
            # while the canonical text is sorted from top to bottom.
            page.insert_text((44, 830), "A unique OpenAI example.", fontsize=17)
            page.insert_text((44, 90), "Introduction", fontsize=17)
            doc.save(path)
        with patch("workspace.choose_files", return_value=[path]):
            p.click("#openFile")
            layer = self.on_page(1, "Introduction")
        self.select("Introduction", layer)
        expect(p.locator("#scope")).to_contain_text("只读选区")
        p.fill("#query", "改写")
        expect(p.locator("#agentAction")).to_be_disabled()
        p.evaluate(
            'async () => {for (const r of canvasActions.find("OpenAI")) await canvasActions.highlight(r,"green");}'
        )
        p.evaluate('canvasActions.makeVisible("OpenAI")')
        expect(p.locator("#previewView")).to_have_attribute("aria-pressed", "true")
        mark = p.locator('.pdf-page .canvas-mark[data-color="green"]')
        expect(mark).to_be_in_viewport()
        focus = p.locator('.pdf-page .canvas-mark[data-kind="focus"]')
        expect(focus).to_be_in_viewport()
        self.assertEqual(mark.bounding_box(), focus.bounding_box())
        self.model.assert_not_called()

    def test_original_comparison_is_read_only_and_revision_can_be_reopened(self):
        p = self.page
        p.click("#sourceView")
        p.fill("#canvas textarea", "改写后的内容 REVISED")
        p.click("#saveSource")
        expect(p.locator("#version")).to_have_text("v1")
        p.click("#previewView")
        self.on_page(1, "REVISED")
        p.click("#originalView")
        layer = self.on_page(1, "FRONT")
        self.select("ABC", layer)
        p.fill("#query", "这里是什么意思？")
        expect(p.locator("#agentAction")).to_be_disabled()
        expect(p.locator("#whole")).to_be_disabled()
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_count(1)
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertNotIn("REVISED", str(payload))
        self.assertIn("ABC", str(payload))
        self.assertEqual(payload["allowed"], [])
        expect(p.locator(".wholeAnswer")).to_be_disabled()
        p.locator(".close-tab").last.click()
        expect(p.locator(".pdf-page")).to_have_count(0)
        with patch("workspace.choose_files", return_value=[self.pdf]):
            p.click("#openFile")
            self.on_page(1, "REVISED")
        self.assertEqual(self.pdf.read_bytes(), self.original)

    def test_first_jump_waits_for_pdf_and_keeps_only_nearby_pages(self):
        import pymupdf

        p = self.page
        other = self.pdf.with_name("多页文档.pdf")
        with pymupdf.open() as doc:
            for n in range(1, 41):
                doc.new_page().insert_text((30, 72), f"Label {n} ABC")
            doc.save(other)
        requests = []
        p.route("**/pdf/**/current", lambda route: requests.append(route))
        with patch("workspace.choose_files", return_value=[other]):
            p.click("#openFile")
            expect(p.locator(".pdf-page-number")).to_be_disabled()
        p.wait_for_function("document.querySelector('.pdf-status') !== null")
        self.assertEqual(len(requests), 1)
        requests[0].continue_()
        p.fill(".pdf-page-number", "33")
        p.press(".pdf-page-number", "Enter")
        layer = self.on_page(33, "Label 33")
        self.select("ABC", layer)
        p.fill("#query", "这一处是哪一页？")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_count(1)
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertTrue(payload["before"].rstrip().endswith("Label 33"))
        self.assertLess(p.locator(".pdf-page canvas").count(), 8)

    def test_landscape_example_page_selection_and_return_from_source(self):
        from document import ROOT

        p = self.page
        example = ROOT / "examples/workspace/predictions.pdf"
        copy = self.pdf.with_name("示例.pdf")
        copy.write_bytes(example.read_bytes())
        with patch("workspace.choose_files", return_value=[copy]):
            p.click("#openFile")
            self.on_page(1, "先测哪一块")
        p.fill(".pdf-page-number", "2")
        p.press(".pdf-page-number", "Enter")
        layer = self.on_page(2, "核对实验建议")
        self.select("实测有助于判断", layer)
        p.fill("#query", "改得简明一些")
        expect(p.locator("#agentAction")).to_be_enabled()
        p.click("#sourceView")
        expect(p.locator("#canvas textarea")).to_be_visible()
        p.click("#previewView")
        self.on_page(2, "核对实验建议")
        self.assertEqual(copy.read_bytes(), example.read_bytes())

    def test_pdf_endpoint_checks_token_version_file_type_and_open_handle(self):
        p = self.page
        md, pdf = self.w.view()["documents"]

        def fetch(file, suffix="current", token=True):
            url = p.url + "pdf/{documentId}/{opened}/{version}/".format(**file) + suffix
            return p.request.get(
                url, headers={"X-Reader": self.w.token} if token else {}
            )

        lines = fetch(pdf, "geometry/1").json()["lines"]
        chars = [pdf["text"][box[0]] for line in lines for box in line]
        self.assertIn("FRONTABC", "".join(chars))
        self.assertEqual(fetch(pdf, "geometry/2", token=False).status, 403)
        for suffix in ("geometry/3", "geometry/0", "geometry/-1", "geometry/1/2"):
            self.assertEqual(fetch(pdf, suffix).status, 409)
        self.assertEqual(fetch(pdf).body(), self.original)
        self.assertEqual(fetch(pdf, token=False).status, 403)
        for invalid in (md, dict(pdf, version=42), dict(pdf, opened=2222)):
            self.assertEqual(fetch(invalid).status, 409)
            self.assertEqual(fetch(invalid, "geometry/1").status, 409)
        self.assertEqual(fetch(pdf, "source.txt").status, 409)
        self.pdf.write_bytes(b"external")
        self.assertEqual(fetch(pdf).status, 409)
        self.assertEqual(fetch(pdf, "original").status, 409)
        self.assertEqual(fetch(pdf, "geometry/1").status, 409)

    def test_pdf_without_text_still_renders(self):
        import pymupdf

        p = self.page
        scan = self.pdf.with_name("仅图形.pdf")
        with pymupdf.open() as doc:
            page = doc.new_page(width=380, height=280)
            page.draw_rect((40, 40, 180, 130), fill=(0, 0.5, 0.7))
            doc.save(scan)
        with patch("workspace.choose_files", return_value=[scan]):
            p.click("#openFile")
            expect(p.locator("#sourceView")).to_be_hidden()
        expect(p.locator(".pdf-page .textLayer")).to_have_count(1)
        expect(p.locator(".pdf-page canvas")).to_be_visible()
        expect(p.locator("#query")).to_be_disabled()
        self.assertFalse(scan.with_suffix(".revised.pdf").exists())

    def test_pdf_repeated_quote_on_second_page_reflows_copy_only(self):
        p = self.page
        p.click(".pdf-next")
        layer = self.on_page(2, "BACK")
        self.select("ABC", layer)
        p.fill("#query", "这里可以怎么改？")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_text("DEF GHI")
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(payload["selected"], "ABC")
        self.assertIn("BACK", payload["before"])

        p.locator(".file-tab").first.click()
        expect(p.locator("#canvas .pdf-page")).to_have_count(0)
        p.click(".wholeAnswer")
        expect(p.locator("#answerOriginal")).to_have_text("ABC")
        p.fill("#answerDraft", "XYZ")
        p.click("#applyAnswer")
        expect(p.locator("#messages")).to_contain_text("已写入")
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(self.a.read_text(encoding="utf-8"), self.source)
        self.assertEqual(self.pdf.read_bytes(), self.original)
        output = self.pdf.with_suffix(".revised.pdf")
        text = extract_pdf(output.read_bytes())
        self.assertIn("FRONT ABC", text)
        self.assertIn("BACK XYZ", text)

        p.locator(".file-tab").last.click()
        expect(p.locator("#canvas .textLayer").first).to_contain_text("XYZ")
        p.click("#sourceView")
        source = p.locator("#canvas textarea")
        self.assertIn("BACK XYZ", source.input_value())
        source.fill(source.input_value() + "\nNEW EDIT")
        p.click("#saveSource")
        expect(p.locator("#version")).to_have_text("v2")
        p.click("#previewView")
        expect(p.locator("#canvas .textLayer").first).to_contain_text("NEW EDIT")
        self.assertIn("NEW EDIT", extract_pdf(output.read_bytes()))
        self.assertEqual(self.pdf.read_bytes(), self.original)


if __name__ == "__main__":
    unittest.main()
