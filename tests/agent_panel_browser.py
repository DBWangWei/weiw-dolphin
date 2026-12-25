"""Exercise the per-file log and settings through the authenticated workspace."""

import threading
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect

from tests.workspace_browser import WorkspaceBrowserCase


class AgentPanelTests(WorkspaceBrowserCase):
    def setUp(self):
        # Enable the settings UI on every OS. No tools or real CLI are invoked.
        with patch("sandbox_runner.backend", return_value="测试沙箱"):
            super().setUp()

    def test_settings_saved_per_file_and_session_reset(self):
        p = self.page
        self.another()
        p.click("#agentSettings")
        for name in ("Session", "Python", "Bash", "Auto"):
            expect(p.locator("#agent" + name)).not_to_be_checked()
        for name in ("Session", "Python", "Auto"):
            p.check("#agent" + name)
        p.click("#agentSave")
        expect(p.locator("#agentSummary")).to_have_text("持续会话 · Python · 自动批注")
        p.locator(".file-tab").last.click()
        expect(p.locator("#agentSummary")).to_have_text("独立会话 · 工具关闭")
        p.locator(".file-tab").first.click()

        finished = threading.Event()

        def delayed(*args, session, **kwargs):
            session["id"] = "12345678-1234-1234-1234-123456789012"
            finished.wait(timeout=10)
            return {"answer": "演示回复"}

        self.model.side_effect = delayed
        p.fill("#query", "解释 ABC")
        p.click("#submitChat")
        try:
            p.click("#agentSettings")
            expect(p.locator("#agentSave")).to_be_disabled()
            expect(p.locator("#agentSession")).to_be_disabled()
        finally:
            finished.set()
        expect(p.locator("#agentReset")).to_be_enabled()
        p.click("#agentReset")
        p.click("#agentSave")
        expect(p.locator("#agentSettingsDialog")).not_to_be_visible()
        # A chat card can point back to another file, including a reset session.
        p.locator(".file-tab").last.click()
        p.click(".job-log")
        expect(p.locator("#agentLogName")).to_have_text(self.a.name)
        p.select_option("#agentLogType", "model")
        rows = p.locator("#agentLogEvents details:visible")
        expect(rows).to_have_count(2)
        expect(rows.first).to_contain_text("演示回复")
        rows.last.locator("summary").click()
        expect(rows.last.locator("pre").last).to_have_text(self.model.call_args.args[0])
        p.keyboard.press("Escape")
        p.reload()
        p.click("#agentSettings")
        expect(p.locator("#agentReset")).to_be_disabled()
        expect(p.locator("#agentSession")).to_be_checked()
        expect(p.locator("#agentPython")).to_be_checked()
        expect(p.locator("#agentBash")).not_to_be_checked()
        expect(p.locator("#agentAuto")).to_be_checked()

    def test_log_paging_job_filter_refresh_and_literal_code(self):
        p = self.page
        key = next(iter(self.w.docs))
        append = self.w.journal.append
        for i in range(40):
            append(key, "older", "info", str(i))
        code = 'print("<img src=x onerror=alert()>")'
        append(key, "newer", "tool", dict(name="python", code=code))
        p.click("#agentLog")
        rows = p.locator("#agentLogEvents details")
        expect(rows).to_have_count(40)
        p.click("#agentLogMore")
        expect(rows).to_have_count(41)
        p.fill("#agentLogSearch", "onerror")
        expect(p.locator("#agentLogEvents details:visible")).to_have_count(1)
        rows.first.locator("summary").click()
        expect(rows.first.locator("pre").last).to_have_text(code)
        expect(p.locator("#agentLogEvents img")).to_have_count(0)
        p.get_by_role("button", name="仅看此任务").click()
        expect(rows).to_have_count(1)
        append(key, "newer", "output", dict(status=0, stdout="完成"))
        append(key, "older", "error", "其他任务")
        expect(rows).to_have_count(2)
        expect(rows.first).to_contain_text("完成")
        p.click("#agentLogAll")
        p.select_option("#agentLogType", "error")
        expect(p.locator("#agentLogEvents details:visible")).to_have_count(1)
        expect(rows.first).to_contain_text("其他任务")
        p.keyboard.press("Escape")
        expect(p.locator("#agentLogDialog")).not_to_be_visible()

    def test_narrow_layout_keeps_chat_and_quote_controls_accessible(self):
        p = self.page
        self.select("ABC")
        for width, height in [(375, 740), (320, 600)]:
            p.set_viewport_size(dict(width=width, height=height))
            for selector in (
                "#chatScroll",
                "#submitChat",
                "#agentSettings",
                "#agentLog",
            ):
                expect(p.locator(selector)).to_be_in_viewport()
            for button, dialog in [
                ("#agentSettings", "#agentSettingsDialog"),
                ("#agentLog", "#agentLogDialog"),
            ]:
                p.click(button)
                expect(p.locator(dialog)).to_be_visible()
                self.assertTrue(
                    p.locator(dialog).evaluate("el => el.scrollWidth <= el.clientWidth")
                )
                p.keyboard.press("Escape")

    def test_short_reply_shows_action_scope_and_never_assumes_consent(self):
        p = self.page
        self.assertFalse(
            p.evaluate("Object.keys(canvasActions).some(key=>key.endsWith('All'))")
        )
        self.model.side_effect = [
            dict(
                answer="建议用红色，是否继续？",
                canvasAction=dict(op="none", text="", query="", color=""),
            ),
            dict(
                answer="建议标记。",
                canvasAction=dict(op="highlight", text="", query="", color="red"),
            ),
        ]
        p.fill("#query", "标记术语")
        p.click("#agentAction")
        expect(p.locator(".no-action")).to_contain_text("未写入")
        self.select("ABC")
        p.fill("#query", "ok")
        expect(p.locator("#submitChat")).to_contain_text("继续动作")
        p.click("#submitChat")
        expect(p.locator(".adoptAction")).to_be_visible()
        self.assertIn("建议用红色", self.model.call_args[0][0])
        expect(p.locator("#annotationList b")).to_have_text("0")
        p.click(".adoptAction")
        expect(p.locator('.canvas-mark[data-color="red"]')).to_be_visible()
        expect(p.locator(".result").last).to_have_text("已保存")

    def test_missing_post_receipt_reconciles_task_without_resending(self):
        p = self.page

        def drop(route):
            route.fetch()
            route.abort("failed")

        p.route("**/action", drop)
        p.fill("#query", "原文的缩写是什么？")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_contain_text("DEF GHI")
        expect(p.locator("#query")).to_have_value("")
        self.model.assert_called_once()

    def test_log_docks_without_blocking_selection_chat_or_tab_switch(self):
        p = self.page
        self.another()
        p.click("#agentLog")
        log = p.locator("#agentLogDialog")
        expect(log).to_be_visible()
        self.assertFalse(p.locator("dialog:modal").count())
        self.assertGreaterEqual(
            log.bounding_box()["x"],
            p.locator("aside").evaluate("e => e.getBoundingClientRect().right") - 1,
        )
        self.select("ABC")
        p.fill("#query", "这是什么意思？")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_contain_text("DEF GHI")
        expect(log.locator(".copy-prompt")).to_have_count(1)
        expect(log.locator("#agentLogName")).to_have_text(self.a.name)
        p.locator(".file-tab").last.click()
        expect(log.locator("#agentLogName")).to_have_text(self.b.name)
        expect(log.locator(".copy-prompt")).to_have_count(0)
        p.click(".job-log")
        expect(log.locator("#agentLogName")).to_have_text(self.a.name)
        expect(log.locator(".copy-prompt")).to_have_count(1)
        p.locator(".close-tab").first.click()
        expect(log).not_to_be_visible()

    def test_copy_exact_prompt_and_path_without_wrappers_or_truncation(self):
        p = self.page
        key = next(iter(self.w.docs))
        raw = "A\n\n" + '汉字 🧪 <&> {"path":"a\\\\b"}\n' * 4000 + " END\n"
        self.w.journal.append(key, "demo", "request", dict(turn=2, prompt=raw))
        self.w.journal.append(key, "demo", "response", dict(answer="done"))
        # Capture browser writes without changing the developer's actual clipboard.
        p.evaluate(
            "Object.defineProperty(navigator, 'clipboard', {value:{writeText:async text=>{window.copied = text}}})"
        )
        p.click("#agentLog")
        p.select_option("#agentLogType", "request")
        row = p.locator("#agentLogEvents details:visible")
        expect(row).to_have_count(1)
        row.locator(".copy-prompt").click()
        self.assertEqual(p.evaluate("window.copied"), raw)
        self.assertFalse(row.evaluate("e=>e.open"))
        row.locator("summary").click()
        self.assertEqual(row.locator(".log-prompt").text_content(), raw)
        p.click("#agentLogFile")
        path = Path(p.locator("#agentLogPath").text_content())
        self.assertEqual(path, self.home.resolve() / "files" / key / "agent.log")
        self.assertIn(raw.encode(), path.read_bytes())
        p.click("#agentLogCopyPath")
        self.assertEqual(p.evaluate("window.copied"), str(path))

    def test_detached_log_keeps_its_filter_and_receives_live_events(self):
        p = self.page
        p.fill("#query", "第一问")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_count(1)
        p.click("#agentLog")
        p.select_option("#agentLogType", "request")
        p.click("#agentLogEvents details:visible summary")
        expect(p.locator(".log-prompt")).to_have_count(1)
        with p.expect_popup() as popup:
            p.click("#agentLogDetach")
        other = popup.value
        self.addCleanup(other.close)
        other.on("pageerror", lambda err: self.errors.append(str(err)))
        expect(p.locator("#agentLogDialog")).to_have_count(0)
        expect(other.locator(".log-prompt")).to_be_visible()
        expect(other.locator("#agentLogType")).to_have_value("request")
        self.assertEqual(other.url, "about:blank")
        self.assertIsNone(other.evaluate("window.opener"))
        p.fill("#query", "第二问")
        p.click("#submitChat")
        expect(other.locator(".copy-prompt")).to_have_count(2)
        other.evaluate(
            "Object.defineProperty(navigator, 'clipboard', {value:{writeText:async()=>{throw Error('denied')}}})"
        )
        other.locator(".copy-prompt").first.click()
        expect(other.locator(".log-prompt")).to_have_count(2)
        self.assertEqual(
            other.evaluate("window.getSelection().toString()"),
            self.model.call_args.args[0],
        )
        other.click("#agentLogDetach")
        expect(p.locator("#agentLogType")).to_have_value("request")
        expect(p.locator(".log-prompt")).to_have_count(2)
        with p.expect_popup() as popup:
            p.click("#agentLogDetach")
        popup.value.close()
        expect(p.locator("#agentLog")).to_have_attribute("aria-expanded", "false")
        p.click("#agentLog")
        expect(p.locator("#agentLogDialog")).to_be_visible()
        p.click("#agentLogClose")
        expect(p.locator("#agentLogDialog")).not_to_be_visible()

    def test_popup_blocker_keeps_log_and_draft(self):
        p = self.page
        p.fill("#query", "保留这个草稿")
        p.click("#agentLog")
        p.evaluate("() => { window.open=()=>null; }")
        p.click("#agentLogDetach")
        expect(p.locator("#alert")).to_contain_text("拦截")
        expect(p.locator("#agentLogDialog")).to_be_visible()
        expect(p.locator("#query")).to_have_value("保留这个草稿")
