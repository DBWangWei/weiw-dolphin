"""Exercise the local media player with silent fixtures and a stub Codex CLI."""

import json
import shutil
import subprocess
import unittest
import wave
from unittest.mock import patch

from playwright.sync_api import expect

from tests.workspace_browser import WorkspaceBrowserCase


class MediaBrowserTests(WorkspaceBrowserCase):
    def open_media(self, path, tag):
        p = self.page
        player = p.locator("#canvas " + tag)
        with patch("workspace.choose_files", return_value=[path]):
            p.click("#openFile")
            expect(player).to_be_visible()
        p.wait_for_function(
            """tag => {
              const el = document.querySelector('#canvas ' + tag);
              return el?.readyState >= 1 || !!el?.error;
            }""",
            arg=tag,
        )
        self.assertIsNone(player.evaluate("el => el.error?.message"))
        expect(p.locator("#mediaSelect")).to_be_enabled()
        return player

    def open_audio(self):
        path = self.home.parent / "录音 01.wav"
        with wave.open(str(path), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(8000)
            output.writeframes(bytes(6 * 8000 * 2))
        player = self.open_media(path, "audio")
        expect(player).to_have_js_property("duration", 6)
        return path

    def at_time(self, ms):
        # A newly remounted canvas may report its pending seek target before
        # the player has loaded metadata. Verify the actual playback position.
        expect(self.page.locator("#mediaSelect")).to_be_enabled()
        self.page.wait_for_function(
            """t => {
              const player = document.querySelector('#canvas audio, #canvas video');
              return player?.readyState >= 1 && Math.abs(player.currentTime * 1000 - t) <= 5
                && Math.abs(canvasActions.getLocation()?.anchor.timeMs - t) <= 5;
            }""",
            arg=ms,
        )

    def test_audio_plays_seeks_and_switches_tabs_without_resuming(self):
        p = self.page
        self.open_audio()
        for control in ("#sourceView", "#history", "#canvasTools"):
            expect(p.locator(control)).to_be_hidden()
        expect(p.locator("#whole")).to_be_disabled()
        p.evaluate("canvasActions.seek(1.125)")
        self.at_time(1125)
        p.evaluate("canvasActions.play()")
        p.wait_for_function(
            "() => document.querySelector('#canvas audio').currentTime > 1.2"
        )
        p.evaluate("canvasActions.pause()")
        expect(p.locator("#canvas audio")).to_have_js_property("paused", True)

        p.evaluate("window.oldPlayer = document.querySelector('#canvas audio')")
        p.evaluate("canvasActions.play()")
        p.locator(".file-tab").first.click()
        expect(p.locator("#canvas")).to_contain_text("ABC")
        self.assertTrue(p.evaluate("oldPlayer.paused"))
        expect(p.locator("#sourceView")).to_be_visible()
        p.locator(".file-tab").last.click()
        expect(p.locator("#canvas audio")).to_have_js_property("duration", 6)
        expect(p.locator("#canvas audio")).to_have_js_property("paused", True)
        self.model.assert_not_called()

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg needed to create silent WebM")
    def test_video_decodes_plays_and_accepts_a_time_selection(self):
        path = self.home.parent / "片段.webm"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=teal:size=160x90:rate=10:duration=3",
                "-c:v",
                "libvpx",
                "-an",
                str(path),
            ],
            check=True,
            timeout=15,
        )
        video = self.open_media(path, "video")
        expect(video).to_have_js_property("videoWidth", 160)
        p = self.page
        p.evaluate("canvasActions.play()")
        p.wait_for_function("document.querySelector('#canvas video').currentTime > 0")
        p.evaluate("canvasActions.pause()")
        p.evaluate("canvasActions.seek(1)")
        self.at_time(1000)
        p.evaluate("canvasActions.selectTime(0.5, 1.75)")
        selected = p.evaluate("canvasActions.getSelection()")
        self.assertEqual(selected["kind"], "timeRange")
        self.assertEqual((selected["startMs"], selected["endMs"]), (500, 1750))
        expect(p.locator("#quote")).to_be_visible()
        self.model.assert_not_called()

    def test_drag_clip_play_to_end_and_no_stale_handles(self):
        p = self.page
        self.open_audio()
        box = p.locator(".media-track").bounding_box()
        y = box["y"] + box["height"] / 2
        p.mouse.move(box["x"] + box["width"] / 5, y)
        p.mouse.down()
        p.mouse.move(box["x"] + box["width"] / 10, y, steps=5)
        p.mouse.up()
        r = p.evaluate("canvasActions.getSelection()")
        self.assertAlmostEqual(r["startMs"], 600, delta=15)
        self.assertAlmostEqual(r["endMs"], 1200, delta=15)
        p.click("#mediaPreview")
        p.wait_for_function("""() => {
          const audio=document.querySelector('#canvas audio');
          return audio.paused && audio.currentTime > 1.15;
        }""")
        self.at_time(r["endMs"])
        p.fill("#mediaNote", "切换后保留草稿")
        p.evaluate("window.stale = canvasActions")
        p.locator(".file-tab").first.click()
        self.assertFalse(
            p.evaluate(
                "() => {try { stale.seek(1); return true; } catch {return false;} }"
            )
        )
        p.locator(".file-tab").last.click()
        self.at_time(r["endMs"])
        expect(p.locator("#mediaNote")).to_have_value("切换后保留草稿")
        self.assertEqual(p.evaluate("canvasActions.getSelection()"), r)
        p.click("#mediaClear")
        expect(p.locator("#quote")).to_be_hidden()
        self.assertEqual(p.evaluate("canvasActions.getSelection()"), None)

    def test_switch_back_while_a_time_note_is_saving(self):
        p = self.page
        self.open_audio()
        p.evaluate("""() => {
          canvasActions.selectTime(1, 3);
          const send = window.fetch.bind(window);
          window.fetch = async (url, options) => {
            if (url === '/action' && JSON.parse(options.body).action === 'annotate') {
              await new Promise(resolve => { window.resumeSave = resolve; });
            }
            return send(url, options);
          };
        }""")
        p.fill("#mediaNote", "只保存一次")
        p.click("#mediaSave")
        p.wait_for_function("!!window.resumeSave")
        p.locator(".file-tab").first.click()
        p.locator(".file-tab").last.click()
        expect(p.locator("#mediaNote")).to_be_disabled()
        expect(p.locator("#mediaSave")).to_be_disabled()
        p.evaluate("resumeSave()")
        expect(p.locator("#mediaNote")).to_be_enabled()
        expect(p.locator("#mediaNote")).to_have_value("")
        expect(p.locator(".media-mark")).to_have_count(1)
        expect(p.locator(".media-mark")).to_contain_text("只保存一次")
        self.model.assert_not_called()

    def test_time_notes_persist_and_navigate_without_modifying_audio(self):
        p = self.page
        path = self.open_audio()
        original = path.read_bytes()
        p.fill("#mediaStart", "0.625")
        p.fill("#mediaEnd", "2.75")
        p.click("#mediaSelect")
        p.fill("#mediaNote", "待复核")
        p.click("#mediaSave")
        mark = p.locator(".media-mark")
        expect(mark).to_contain_text("待复核")
        p.click(".media-edit")
        note = "核对这一段" + "。定义与示例" * 100 + "。下一段"
        p.fill("#mediaNote", note)
        p.click("#mediaSave")
        expect(mark).to_contain_text("核对这一段")
        p.get_by_role("button", name="关闭 " + path.name).click()
        expect(p.locator("#canvas")).to_contain_text("ABC")
        self.open_media(path, "audio")
        expect(mark).to_contain_text("核对这一段")
        (item,) = p.evaluate("canvasActions.listAnnotations()")
        self.assertEqual((item["startMs"], item["endMs"]), (625, 2750))
        self.assertEqual(item["note"], note)
        p.evaluate("canvasActions.seek(4)")
        p.click(".media-locate")
        self.at_time(625)
        p.once("dialog", lambda dialog: dialog.accept())
        p.click(".media-remove")
        expect(mark).to_have_count(0)
        self.assertEqual(p.evaluate("canvasActions.listAnnotations()"), [])
        self.assertEqual(path.read_bytes(), original)
        self.model.assert_not_called()

    def test_ask_and_act_expose_only_media_operations_and_pin_the_original_range(self):
        p = self.page
        path = self.open_audio()
        p.fill("#query", "这段录音多长？")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_count(1)
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(payload["media"]["durationMs"], 6000)
        self.assertNotIn("canvasActions", payload)
        self.assertNotIn("document", payload)
        self.assertNotIn("ticket=", str(payload))
        self.assertNotIn(str(path.parent), str(payload))
        expect(p.locator(".wholeAnswer:enabled")).to_have_count(0)

        self.model.return_value = dict(
            answer="建议跳转。",
            canvasAction=dict(op="seek", query="1.25", text="", color=""),
        )
        expect(p.locator("#actAccess")).to_have_value("view")
        p.fill("#query", "跳到 1.25 秒")
        p.click("#agentAction")
        expect(p.locator(".adoptAction")).to_be_enabled()
        p.locator(".file-tab").first.click()
        p.locator(".adoptAction").click()
        self.at_time(1250)
        ops = json.loads(self.model.call_args.args[0].splitlines()[-1])["canvasActions"]
        self.assertIn("seek", ops)
        self.assertIn("play", ops)
        self.assertNotIn("pause", ops)
        self.assertNotIn("note", ops)
        self.assertNotIn("replace", ops)

        self.model.return_value = dict(
            answer="建议保存时间段批注。",
            canvasAction=dict(op="note", text="复习定义", color="green", query=""),
        )
        p.evaluate("canvasActions.selectTime(1.25, 2.75)")
        p.select_option("#actAccess", "annotate")
        p.fill("#query", "用绿色批注提醒我复习定义。")
        p.click("#agentAction")
        expect(p.locator(".reply")).to_have_count(3)
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertIn("note", payload["canvasActions"])
        self.assertEqual(payload["media"]["selection"], dict(startMs=1250, endMs=2750))
        self.assertEqual(p.evaluate("canvasActions.listAnnotations()"), [])
        p.evaluate("canvasActions.selectTime(3, 4)")
        p.locator(".adoptAction").last.click()
        expect(p.locator(".media-mark")).to_contain_text("复习定义")
        (item,) = p.evaluate("canvasActions.listAnnotations()")
        self.assertEqual(
            (item["startMs"], item["endMs"], item["color"]), (1250, 2750, "green")
        )


if __name__ == "__main__":
    unittest.main()
