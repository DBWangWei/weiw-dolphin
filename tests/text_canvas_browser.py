"""Exercise the text adapters without network, a model or a running server."""

import os
import unittest

from playwright.sync_api import sync_playwright

from document import asset


class TextCanvasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(channel=os.getenv("WEIW_TEST_BROWSER"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        p = self.page = self.browser.new_page(viewport={"width": 750, "height": 500})
        self.addCleanup(p.close)
        self.errors = []
        p.on("pageerror", lambda err: self.errors.append(str(err)))
        p.on("request", lambda req: self.errors.append(req.url))
        p.route("**/*", lambda route: route.abort())
        p.set_content('<div id="canvas" style="height:320px;width:540px"></div>')
        p.add_style_tag(content=asset("text_canvas.css"))
        p.add_script_tag(content=asset("text_canvas.js"))

    def tearDown(self):
        self.assertFalse(self.errors)

    def mount(self, text, fmt="markdown", view="preview"):
        self.page.evaluate(
            """([text, format, view]) => {
              window.c?.dispose();
              window.c = createTextCanvas(document.querySelector('#canvas'),
                {documentId:'demo', name:'样品', format, version:2, text},view,
                value=>window.draft=value);
            }""",
            [text, fmt, view],
        )

    def select(self, selector):
        return self.page.locator(selector).evaluate(
            """el => {
              const n = el.firstChild;
              getSelection().setBaseAndExtent(n,0,n,n.length);
              return c.getSelection();
            }"""
        )

    def test_markdown_repeated_label_and_source_edit(self):
        text = (
            "# 甲\n\n🧪 ABC **粗体** [ABC](report.pdf)\n\n- 项目\n\n~~~\n<b>x</b>\n~~~"
        )
        self.mount(text)
        p = self.page
        self.assertEqual(p.locator("h1").text_content(), "甲")
        self.assertEqual(p.locator("li").text_content(), "项目")
        self.assertEqual(p.locator("pre").text_content(), "<b>x</b>\n")
        q = self.select("a")
        i = text.rindex("ABC")
        self.assertEqual(q["range"]["anchor"], {"start": i, "end": i + 3})
        self.assertEqual(q["text"], "ABC")
        self.assertEqual(p.evaluate("c.read('document','markdown')")["text"], text)
        self.assertNotIn("report.pdf", p.evaluate("c.read('visible','text')")["text"])
        self.mount(text, view="source")
        self.assertTrue(p.evaluate("loc => c.reveal(loc)", q["location"]))
        t = p.locator("textarea")
        t.focus()
        t.evaluate("(el,i) => el.setSelectionRange(i+1,i+4)", i)
        self.assertEqual(p.evaluate("c.getSelection().range"), q["range"])
        t.fill("new draft")
        self.assertEqual(p.evaluate("window.draft"), "new draft")
        self.assertEqual(p.evaluate("c.getText()"), "new draft")

    def test_html_is_inert_and_mixed_selection_is_question_only(self):
        text = (
            "<head><script>window.bad=1</script></head>"
            '<img src="https://example.org/bad.png" onerror="window.bad=1">'
            '<p onclick="window.bad=1">🧪 A &amp; <strong>ABC</strong></p>'
            '<iframe src="https://example.org/">secret</iframe>'
        )
        self.mount(text, "html")
        p = self.page
        self.assertFalse(
            p.locator("article img, article script, article iframe, [onclick]").count()
        )
        self.assertEqual(p.evaluate("c.read('document','text')")["text"], "🧪 A & ABC")
        q = self.select("strong")
        self.assertEqual(q["range"]["anchor"]["start"], text.index("ABC"))
        quote = p.evaluate("""() => {
            const n = document.querySelector("p").firstChild;
            getSelection().setBaseAndExtent(n,0,document.querySelector("strong").firstChild,3);
            return c.getSelection();
        }""")
        self.assertEqual(quote["text"], "🧪 A & ABC")
        self.assertIsNone(quote["range"])
        p.locator("strong").click()
        self.assertIsNone(p.evaluate("window.bad"))

    def test_long_wrapped_viewport_is_clipped_in_both_views(self):
        text = "首行 " + "一二三🧪五六七八九十 " * 200 + " 末行"
        p = self.page
        for view in ("preview", "source"):
            with self.subTest(view=view):
                self.mount(text, "text", view)
                first = p.evaluate("c.getLocation()")
                initial = p.evaluate("c.read('visible','text')")
                self.assertIn("首行", initial["text"])
                self.assertNotIn("末行", initial["text"])
                p.locator("#canvas > :first-child").evaluate(
                    "el=>el.scrollTop=el.scrollHeight"
                )
                current = p.evaluate("c.read('visible','text')")["text"]
                bounds = p.evaluate("c.visibleRange()")
                self.assertIn("末行", current)
                self.assertNotIn("首行", current)
                self.assertEqual(text[bounds["start"] : bounds["end"]], current)
                self.assertTrue(p.evaluate("loc=>c.reveal(loc)", first))
                self.assertEqual(p.evaluate("c.getLocation()"), first)
                self.assertFalse(
                    p.evaluate(
                        "loc=>c.reveal(loc)",
                        dict(first, ref=dict(first["ref"], version=1)),
                    )
                )


if __name__ == "__main__":
    unittest.main()
