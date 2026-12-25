"""Program internet permissions and actual usage indicators, with no external traffic."""

import threading
from unittest.mock import patch

from playwright.sync_api import expect

from errors import ReaderError
from tests.workspace_browser import WorkspaceBrowserCase


class NetworkBrowserTests(WorkspaceBrowserCase):
    def setUp(self):
        with patch("sandbox_runner.backend", return_value="测试沙箱"):
            super().setUp()

    def test_each_enable_requires_a_separate_warning(self):
        p = self.page
        p.click("#agentSettings")
        dialog = p.locator("#agentNetworkDialog")
        for program, tool in (("Python", "requests"), ("Bash", "curl")):
            parent = p.locator("#agent" + program)
            control = p.locator("#agent" + program + "Network")
            expect(control).not_to_be_checked()
            expect(control).to_be_disabled()
            parent.check()
            control.check()
            expect(dialog).to_be_visible()
            expect(dialog).to_contain_text(tool)
            expect(dialog).to_contain_text("敏感信息")
            expect(p.locator("#agentNetworkCancel")).to_be_focused()
            p.click("#agentNetworkCancel")
            expect(control).not_to_be_checked()
            control.check()
            p.click("#agentNetworkConfirm")
            expect(control).to_be_checked()
            control.uncheck()
            control.check()
            expect(dialog).to_be_visible()
            p.keyboard.press("Escape")
            expect(control).not_to_be_checked()
            control.check()
            p.click("#agentNetworkConfirm")
            parent.uncheck()
            expect(control).not_to_be_checked()
            expect(control).to_be_disabled()
            parent.check()
            expect(control).not_to_be_checked()
            control.check()
            p.click("#agentNetworkConfirm")
        with p.expect_response(lambda r: r.url.endswith("/action")) as request:
            p.click("#agentSave")
        body = request.value.request.post_data_json
        self.assertEqual(
            set(body["networkConfirmed"]), {"pythonNetwork", "bashNetwork"}
        )
        self.assertFalse(body["web"])
        expect(p.locator("#agentSettingsDialog")).to_be_hidden()
        expect(p.locator("#agentUsage")).to_be_hidden()
        p.reload()
        p.click("#agentSettings")
        expect(p.locator("#agentBashNetwork")).to_be_checked()
        expect(p.locator("#agentPythonNetwork")).to_be_checked()
        p.uncheck("#agentPythonNetwork")
        p.check("#agentWeb")
        with p.expect_response(lambda r: r.url.endswith("/action")) as request:
            p.click("#agentSave")
        body = request.value.request.post_data_json
        self.assertEqual(body["networkConfirmed"], [])
        self.assertTrue(body["bashNetwork"] and body["web"])
        self.assertFalse(body["pythonNetwork"])
        expect(p.locator("#agentUsage")).to_be_hidden()
        self.model.assert_not_called()

    def test_usage_updates_live_in_chat_and_log_and_survives_failure(self):
        p = self.page
        self.another()
        release = threading.Event()

        def respond(*args, event, **kwargs):
            event(
                "web.request", dict(action="search", query="weather", status="started")
            )
            for tool, action in (("python", "requests"), ("bash", "curl")):
                info = dict(
                    tool=tool, action=action, method="GET", url="https://example.org/"
                )
                event("network.request", info)
                event("network.sent", info)
                event(
                    "network.result", dict(info, sent=True, status="ok", httpStatus=200)
                )
            release.wait(15)
            raise ReaderError("模拟超时")

        self.model.side_effect = respond
        p.fill("#query", "查看网站")
        p.click("#submitChat")
        usage = p.locator("#agentUsage")
        badges = p.locator("#messages .network-use")
        try:
            expect(usage).to_contain_text("Python / Bash 已联网")
            expect(badges).to_contain_text("已用网页搜索")
            expect(p.locator("#messages .progress")).to_be_visible()
            for panel in (usage, badges):
                expect(panel.locator("[data-network=network]")).to_have_css(
                    "background-color", "rgb(181, 27, 50)"
                )
                expect(panel.locator("[data-network=web]")).to_have_css(
                    "background-color", "rgb(255, 219, 67)"
                )
        finally:
            release.set()
        expect(p.locator("#messages .error")).to_contain_text("模拟超时")
        expect(badges).to_contain_text("Bash 已联网")
        badges.locator("[data-network=network]").click()
        expect(p.locator("#agentLogType")).to_have_value("network")
        rows = p.locator("#agentLogEvents details:visible")
        expect(rows).to_have_count(6)
        expect(rows.first).to_contain_text("curl")
        rows.first.locator("summary").click()
        expect(rows.first).to_contain_text("https://example.org/")
        expect(rows.first).to_contain_text("200")
        p.click("#agentLogClose")
        usage.locator("[data-network=web]").click()
        expect(p.locator("#agentLogType")).to_have_value("web")
        expect(rows).to_have_count(1)
        expect(rows.first).to_contain_text("weather")
        p.click("#agentLogClose")
        p.locator(".file-tab").last.click()
        expect(usage).to_be_hidden()
        p.locator(".file-tab").first.click()
        expect(usage).to_contain_text("Python / Bash 已联网")
        p.set_viewport_size({"width": 320, "height": 580})
        self.assertTrue(usage.evaluate("el => el.scrollWidth <= el.clientWidth"))

    def test_blocked_attempt_does_not_claim_internet_access(self):
        def respond(*args, event, **kwargs):
            info = dict(
                tool="python", action="requests", method="GET", url="https://localhost/"
            )
            event("network.request", info)
            event(
                "network.result",
                dict(info, sent=False, status="error", message="已阻止"),
            )
            return dict(answer="未发出")

        self.model.side_effect = respond
        p = self.page
        p.fill("#query", "检查网址")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_text("未发出")
        expect(p.locator("#agentUsage")).to_be_hidden()
        expect(p.locator("#messages .network-use")).to_be_hidden()
        p.click(".job-log")
        p.select_option("#agentLogType", "network")
        rows = p.locator("#agentLogEvents details:visible")
        expect(rows).to_have_count(2)
        expect(rows.first).to_contain_text("未发出")
        expect(p.locator("#agentLogEvents [data-network]")).to_have_count(0)

    def test_web_is_yellow_only_and_remembered_when_file_reopens(self):
        def respond(*args, event, **kwargs):
            event(
                "web.result",
                dict(
                    status="completed", action="open_page", url="https://example.org/"
                ),
            )
            return dict(answer="已查阅")

        self.model.side_effect = respond
        p = self.page
        p.fill("#query", "阅读此网页")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_text("已查阅")
        p.locator(".close-tab").click()
        expect(p.locator("#agentUsage")).to_be_hidden()
        with patch("workspace.choose_files", return_value=[self.a]):
            p.click("#openFile")
            expect(p.locator("#agentUsage [data-network=web]")).to_be_visible()
        expect(p.locator("#messages [data-network=web]")).to_be_visible()
        expect(p.locator("[data-network=network]")).to_have_count(0)
