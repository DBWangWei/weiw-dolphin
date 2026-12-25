"""Exercise the per-file log and settings through the authenticated workspace."""

import threading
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
