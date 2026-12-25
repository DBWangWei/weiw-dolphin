"""Check CanvasActions in the real browser with synthetic files and a stub model."""

import json
import unittest
from importlib.util import find_spec
from unittest.mock import patch

from playwright.sync_api import expect

from tests.workspace_browser import WorkspaceBrowserCase


class ActionTests(WorkspaceBrowserCase):
    def test_find_bar_marks_all_literal_matches_without_codex(self):
        p = self.page
        p.click("#findText")
        p.click('#colors [data-color="green"]')
        p.fill("#searchInput", "abc")
        expect(p.locator("#markMatches")).to_be_disabled()
        p.fill("#searchInput", "ABC")
        p.click("#markMatches")
        expect(p.locator("#searchCount")).to_have_text("1 处 · 新增 1")
        expect(
            p.locator('.canvas-mark[data-kind="highlight"][data-color="green"]')
        ).to_be_visible()
        p.click("#markMatches")
        expect(p.locator("#searchCount")).to_have_text("1 处 · 新增 0")
        expect(p.locator("#annotationList b")).to_have_text("1")
        self.assertEqual(self.a.read_text(encoding="utf-8"), self.source)
        self.model.assert_not_called()

    def test_marks_reopen_edit_delete_and_preserve_source(self):
        p = self.page
        note = "核对定义 <script>throw 1</script>"
        self.select("ABC")
        p.click('#colors [data-color="purple"]')
        p.click("#highlightText")
        expect(p.locator('.canvas-mark[data-color="purple"]')).to_be_visible()
        self.select("了解详情")
        p.click("#noteText")
        p.fill("#noteBody", note)
        p.click("#saveNoteText")
        expect(p.locator("#annotationList b")).to_have_text("2")
        sidecar = self.a.with_name(self.a.name + ".weiw.json")
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        self.assertEqual(data["items"][1]["note"], note)
        p.click(".close-tab")
        expect(p.locator("#canvasTools")).to_be_hidden()
        with patch("workspace.choose_files", return_value=[self.a]):
            p.click("#firstOpen")
            expect(p.locator('.canvas-mark[data-kind="note"]')).to_be_visible()
        p.click("#annotationList")
        row = p.locator(".mark-row").filter(has_text=note)
        row.get_by_text("编辑").click()
        p.select_option("#noteKind", "underline")
        p.select_option("#noteColor", "green")
        p.click("#saveNoteText")
        mark = p.locator('.canvas-mark[data-kind="underline"][data-color="green"]')
        expect(mark).to_be_visible()
        p.click("#annotationList")
        row.get_by_text("定位").click()
        expect(p.locator('.canvas-mark[data-kind="focus"]')).to_be_visible()
        p.click("#annotationList")
        row.get_by_text("编辑").click()
        p.click("#removeNote")
        expect(p.locator("#annotationList b")).to_have_text("1")
        expect(mark).to_have_count(0)
        self.assertEqual(self.a.read_text(encoding="utf-8"), self.source)
        self.assertEqual(len(self.w.view()["documents"][0]["history"]), 1)
        self.model.assert_not_called()

    def test_note_reader_on_narrow_screen_keyboard_and_masked_hover(self):
        p = self.page
        p.set_viewport_size(dict(width=320, height=640))
        note = "首行\n" + "A" * 7000 + "\n末行"
        p.evaluate(
            """text => canvasActions.annotate(canvasActions.find("ABC")[0],text,"blue")""",
            note,
        )
        expect(p.locator("#annotationList b")).to_have_text("1")
        p.click("#annotationList")
        p.get_by_role("button", name="阅读", exact=True).press("Enter")
        panel = p.get_by_role("dialog", name="阅读批注")
        body = panel.get_by_role("region", name="批注全文")
        expect(body).to_be_focused()
        expect(panel).to_be_in_viewport(ratio=1)
        self.assertEqual(body.text_content(), note)
        self.assertTrue(body.evaluate("el=>el.scrollWidth<=el.clientWidth"))
        p.keyboard.press("End")
        p.wait_for_function(
            """() => document.querySelector('.canvas-mark-tooltip [role="region"]').scrollTop>0"""
        )
        p.keyboard.press("Escape")
        expect(panel).to_have_count(0)
        expect(p.locator("#annotationList")).to_be_focused()
        p.keyboard.press("Enter")
        p.get_by_role("button", name="阅读", exact=True).click()
        expect(body).to_be_visible()
        self.assertEqual(body.evaluate("el=>el.scrollTop"), 0)
        panel.get_by_role("button", name="关闭批注").click()
        expect(panel).to_have_count(0)
        p.evaluate('canvasActions.hide(canvasActions.find("ABC")[0])')
        rect = p.locator('.canvas-mark[data-kind="hidden"]').bounding_box()
        p.mouse.move(rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2)
        expect(panel).to_have_count(0)

    def test_unsaved_preview_and_failed_annotation_keep_the_right_text(self):
        p = self.page
        self.select("ABC")
        p.click("#highlightText")
        expect(p.locator(".canvas-mark")).to_have_count(1)
        p.click("#sourceView")
        p.fill("#canvas textarea", "新前言" + self.source)
        p.click("#previewView")
        expect(p.locator(".canvas-mark")).to_have_count(0)
        p.once("dialog", lambda dialog: dialog.accept())
        p.click("#discardDraft")
        expect(p.locator(".canvas-mark")).to_have_count(1)
        self.select("了解详情")
        p.click("#noteText")
        p.fill("#noteBody", "不要丢失的笔记")
        sidecar = self.a.with_name(self.a.name + ".weiw.json")
        sidecar.write_bytes(b"external changes")
        p.click("#saveNoteText")
        expect(p.locator("#noteDialog .save-error")).to_be_visible()
        expect(p.locator("#noteBody")).to_have_value("不要丢失的笔记")
        self.assertEqual(sidecar.read_bytes(), b"external changes")

    def test_reveal_steps_are_local_and_filter_visible_context(self):
        p = self.page
        masks = p.locator('.canvas-mark[data-kind="hidden"]')
        for i, text in enumerate(("ABC", "了解详情"), 1):
            self.select(text)
            p.click("#hideText")
            expect(masks).to_have_count(i)
        expect(p.locator("#quote")).to_be_hidden()
        p.fill("#query", "概括可见文字")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_count(1)
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertIn("请参照", payload["context"])
        self.assertNotIn("ABC", payload["context"])
        self.assertNotIn("了解详情", payload["context"])
        self.assertIn(
            "ABC",
            p.evaluate(
                "async () => (await canvasActions.read('document','markdown')).text"
            ),
        )
        self.another()
        expect(masks).to_have_count(2)
        p.click("#revealNext")
        expect(masks).to_have_count(1)
        self.assertIn(
            "ABC",
            p.evaluate("async () => (await canvasActions.read('visible','text')).text"),
        )
        p.evaluate("canvasActions.makeVisible('了解详情')")
        expect(masks).to_have_count(0)
        p.evaluate("""async () => {
          const a = canvasActions;
          await a.hide(a.find("分析")[0]);
          await a.makeVisible(a.getLocation());
          await a.hide(a.find("ABC")[0]);
        }""")
        p.click("#revealHidden")
        expect(masks).to_have_count(0)
        self.select("ABC")
        p.click("#hideText")
        expect(masks).to_have_count(1)
        p.reload()
        expect(p.locator("#canvas")).to_contain_text("ABC")
        expect(masks).to_have_count(0)

    def test_adopt_suggestion_targets_original_tab_and_quote(self):
        p = self.page
        self.another()
        self.model.return_value = dict(
            answer="建议加注。",
            canvasAction=dict(op="strike", color="blue", text="待删", query=""),
        )
        self.select("ABC")
        p.fill("#query", "蓝色删除线，备注待删")
        p.click("#agentAction")
        p.locator(".file-tab").last.click()
        self.select("参考值")
        expect(p.locator(".adoptAction")).to_be_visible()
        self.assertFalse(list(self.a.parent.glob("*.weiw.json")))
        p.click(".adoptAction")
        expect(p.locator('.canvas-mark[data-kind="strike"]')).to_be_visible()
        data = p.evaluate("canvasActions.listAnnotations()")
        self.assertEqual((data[0]["quote"], data[0]["note"]), ("ABC", "待删"))
        expect(p.locator(".adoptAction")).to_be_disabled()
        p.locator(".file-tab").last.click()
        self.assertEqual(p.evaluate("canvasActions.listAnnotations()"), [])
        expect(p.locator("#quoteText")).to_have_text("参考值")
        self.assertEqual(self.a.read_text(encoding="utf-8"), self.source)

    def test_act_goes_directly_to_review_and_can_be_resubmitted_after_discard(self):
        p = self.page
        p.select_option("#policy", "always")
        self.model.return_value = dict(
            answer="建议后插",
            canvasAction=dict(op="insertAfter", color="", text="后缀", query=""),
        )
        self.select("ABC")
        p.fill("#query", "补上后缀")
        p.click("#agentAction")
        p.click(".reviewChange")
        expect(p.locator(".adoptAction")).to_have_count(0)
        p.click("#discard")
        expect(p.locator(".reviewChange")).to_have_count(0)
        self.assertEqual(self.a.read_text(encoding="utf-8"), self.source)
        self.select("ABC")
        p.fill("#query", "补上后缀")
        p.press("#query", "Control+Enter")
        p.click(".reviewChange")
        p.click("#approve")
        expect(p.locator("#version")).to_have_text("v1")
        p.reload()
        expect(p.locator(".reviewChange")).to_have_count(0)
        self.assertEqual(self.a.read_text(encoding="utf-8").count("后缀"), 1)

    def test_edit_and_search_require_current_mount_and_respect_policy(self):
        p = self.page
        self.select("ABC")
        p.evaluate("window.old = canvasActions; window.part = old.getSelection()")
        p.click("#editText")
        p.select_option("#editKind", "insertAfter")
        p.fill("#editBody", "🧪")
        p.click("#applyText")
        expect(p.locator("#canvas")).to_contain_text("ABC🧪")
        old = p.evaluate("""() => {
          try { old.delete(part); return false } catch { return true }
        }""")
        self.assertTrue(old)
        p.click("#findText")
        p.fill("#searchInput", "详情")
        p.click("#searchNext")
        expect(p.locator('.canvas-mark[data-kind="focus"]')).to_be_visible()
        p.click("#replaceMatches")
        p.fill("#editBody", "细节")
        p.click("#applyText")
        p.click(".reviewChange")
        expect(p.locator("#after")).to_contain_text("细节")
        self.assertIn("详情", self.a.read_text(encoding="utf-8"))
        p.click("#approve")
        expect(p.locator("#canvas")).to_contain_text("细节")
        p.evaluate("canvasActions.makeVisible('./a')")
        expect(p.locator("#sourceView")).to_have_attribute("aria-pressed", "true")
        expect(p.locator("#quoteText")).to_have_text("./a")
        self.model.assert_not_called()

    def test_html_escaped_insertion_and_unmapped_markup(self):
        p = self.page
        self.another()
        p.locator(".file-tab").last.click()
        self.select("参考值")
        p.click("#underlineText")
        expect(p.locator('.canvas-mark[data-kind="underline"]')).to_be_visible()
        p.evaluate("""async () => {
          const a = canvasActions;
          await a.insertBefore(a.find("参考值")[0], "<b>");
        }""")
        self.assertEqual(
            self.b.read_text(encoding="utf-8"), "<p>&lt;b&gt;参考值 32</p>"
        )
        expect(p.locator('.canvas-mark[data-kind="underline"]')).to_be_visible()
        p.evaluate("canvasActions.makeVisible('<p>')")
        expect(p.locator("#sourceView")).to_have_attribute("aria-pressed", "true")

    @unittest.skipUnless(find_spec("pymupdf"), "Optional PDF adapter not installed")
    def test_pdf_marks_zoom_and_visible_projection(self):
        import pymupdf

        p = self.page
        path = self.a.parent / "marks.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page(width=480, height=680)
            page.insert_text((44, 126), "FRONT ABC", fontsize=17)
            original = doc.tobytes()
        path.write_bytes(original)
        with patch("workspace.choose_files", return_value=[path]):
            p.click("#openFile")
            expect(p.locator(".textLayer span").first).to_be_in_viewport()
        self.select("ABC", ".textLayer")
        p.click("#highlightText")
        mark = p.locator('.canvas-mark[data-kind="highlight"]').first
        expect(mark).to_be_visible()
        width = mark.bounding_box()["width"]
        p.click(".pdf-zoom-in")
        p.wait_for_function(
            """w => document.querySelector('.canvas-mark[data-kind=highlight]')
            ?.getBoundingClientRect().width > w""",
            arg=width,
        )
        self.select("ABC", ".textLayer")
        p.click("#hideText")
        expect(p.locator('.canvas-mark[data-kind="hidden"]').first).to_be_visible()
        text = p.evaluate(
            "async () => (await canvasActions.read('visible','text')).text"
        )
        self.assertIn("FRONT", text)
        self.assertNotIn("ABC", text)
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse(path.with_name("marks.revised.pdf").exists())
