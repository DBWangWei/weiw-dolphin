"""Preference inference, persistence and ordering tests using isolated files."""

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from errors import ReaderError
from preferences import Preferences, _now, _signals


def pairs(m, x=()):
    return {p["key"]: p["value"] for p in _signals(m, x)}


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.f = Path(tmp.name) / "preferences.json"
        self.b = Preferences(self.f, "a")
        self.b.import_history([])

    def learn(self, m, t=None):
        self.b.learn({"message": m}, [], t or _now())

    def active(self, b=None):
        return {p["key"]: p["value"] for p in Preferences.active((b or self.b).state())}

    def change(self, **kw):
        self.b.manual(dict(kw, rev=self.b.state()["rev"]))

    def test_mix(self):
        self.assertEqual(
            pairs("以后请用中文回答，先讲直觉，再给公式，把 MI 统一译为互信息。"),
            {"回答语言": "中文", "解释顺序": "先讲直觉，再给公式", "MI": "互信息"},
        )
        self.assertEqual(
            pairs("以后，请将‘估计’统一写成‘估算’，‘方差’写成‘方差系数’。"),
            {"估计": "估算", "方差": "方差系数"},
        )
        for m in (
            "Always reply in English even when my input is in Chinese",
            "以后即使我用中文提问，也用英文回答",
        ):
            self.assertEqual(pairs(m)["回答语言"], "英文")

    def test_source(self):
        self.assertFalse(
            pairs("It says: 分布平稳 → 固有随机特征 and 显著漂移 → 可约认知特征.")
        )
        self.assertFalse(pairs("分布平稳 → 固有随机特征"))
        self.assertEqual(
            pairs(
                "Remember that all the question and revision text must be in mandarin."
            ),
            {"回答语言": "中文", "修订语言": "中文"},
        )
        self.assertEqual(pairs("以后只用英文修订。"), {"修订语言": "英文"})

    def test_exclusion(self):
        for m in (
            "为什么默认用英文回答？",
            "Why do you always reply in English?",
            "以后用英文回答。仅此一次。",
            "以后用中文回答，联系电话是16612345678",
            "Never save the preference. Always use English.",
            "请解释这句要求：‘以后用中文答复。每次都先给结论。’",
            "以后不要用英文回答",
            "这次用中文",
            "帮我列出所有回答",
            "请把这段翻译成英文",
        ):
            self.assertFalse(pairs(m), m)

    def test_evidence(self):
        m = "我喜欢段落以问题开头。"
        p = {"kind": "style", "key": "结构", "value": "段落以问题开头", "evidence": m}
        self.assertEqual(pairs(m, [p]), {"结构": p["value"]})
        self.assertFalse(pairs("解释一下。", [p]))
        self.assertFalse(pairs(m, [dict(p, value="其它")]))
        self.assertFalse(pairs(m, [dict(p, key="运行命令")]))

    def test_scopes(self):
        self.learn("我喜欢先给结论。以后把 MI 统一译为互信息。以后用中文回答。")
        self.assertNotIn("MI", self.active(Preferences(self.f, "b")))
        self.assertEqual(self.active()["MI"], "互信息")
        self.change(
            op="put",
            item={
                "id": "",
                "kind": "style",
                "scope": "document",
                "key": "回答语言",
                "value": "英文",
            },
        )
        self.assertEqual(self.active()["回答语言"], "英文")
        self.assertEqual(self.active(Preferences(self.f, "b"))["回答语言"], "中文")
        if os.name != "nt":
            self.assertEqual(self.f.stat().st_mode & 0o777, 0o600)

    def test_capitals(self):
        self.learn("以后把 Pa 统一译为“帕斯卡”。以后把 pA 统一译为“皮安”。")
        self.assertEqual(self.active(), {"Pa": "帕斯卡", "pA": "皮安"})

    def test_concurrency(self):
        # Do not rely on separate calls to the system clock being distinguishable.
        a, b, c = (f"2025-01-01T00:00:0{i}.000000+00:00" for i in range(3))
        self.learn("请用中文回答", c)
        self.learn("以后用英文回答", b)
        self.learn("以后用中文回答", a)
        self.assertEqual(self.active()["回答语言"], "英文")
        a = _now()
        self.change(op="remove", id=self.b.state()["items"][0]["id"])
        self.learn("以后用英文回答", a)
        self.assertFalse(self.active())

    def test_same_clock_tick_preserves_submission_order(self):
        with patch("preferences.datetime") as clock:
            clock.now.return_value = datetime.now(timezone.utc)
            first, second = _now(), _now()
        self.assertLess(first, second)
        self.learn("以后用中文回答", second)
        self.learn("以后用英文回答", first)
        self.assertEqual(self.active(), {"回答语言": "中文"})

    def test_same_time_across_readers_respects_manual_deletion(self):
        self.learn("以后用英文回答")
        other = Preferences(self.f, "other")
        before = other.state()["rev"]
        stamp = _now()
        with patch("preferences._now", return_value=stamp):
            self.change(op="remove", id=self.b.state()["items"][0]["id"])
        request = {"message": "以后用英文回答"}
        other.learn(request, [], stamp, submitted_rev=before)
        self.assertFalse(self.active())
        other.learn(request, [], stamp, submitted_rev=other.state()["rev"])
        self.assertEqual(self.active(), {"回答语言": "英文"})

    def test_repeat(self):
        for i in range(2):
            self.learn("请用中文回答")
        self.assertFalse(self.active())
        self.learn("请用中文回答")
        self.assertEqual(self.active()["回答语言"], "中文")
        for i in range(3):
            self.learn("请用英文回答")
        self.assertEqual(self.active()["回答语言"], "英文")
        self.learn("以后用中文回答")
        for i in range(4):
            self.learn("请用英文回答")
        self.assertEqual(self.active()["回答语言"], "中文")

    def test_ignore(self):
        self.learn("请用中文回答")
        self.change(op="dismiss", item=self.b.state()["pending"][0])
        for i in range(4):
            self.learn("请用中文回答")
        self.assertFalse(self.b.state()["pending"])
        self.assertFalse(self.active())
        self.learn("以后用中文回答")
        self.assertEqual(self.active()["回答语言"], "中文")

    def test_corrupt(self):
        data = json.loads(self.f.read_text(encoding="utf-8"))
        data["global"] = [{}]
        self.f.write_text(json.dumps(data))
        with self.assertRaises(ReaderError):
            self.b.state()
        self.assertEqual(json.loads(self.f.read_text(encoding="utf-8")), data)

    def test_manual(self):
        stale = self.b.state()["rev"]
        self.change(
            op="put",
            item={
                "id": "",
                "kind": "term",
                "scope": "document",
                "key": "MI",
                "value": "互信息",
            },
        )
        self.learn("以后把 MI 统一译为“心肌梗死”。")
        self.assertEqual(self.active()["MI"], "互信息")
        with self.assertRaises(ReaderError):
            self.b.manual({"op": "toggle", "enabled": False, "rev": stale})

    def test_language_targets(self):
        for instruction in (
            "以后用中文回答，修订用英文。",
            "Always answer in Mandarin and revise in English.",
        ):
            self.assertEqual(
                pairs(instruction), {"回答语言": "中文", "修订语言": "英文"}
            )
        self.assertEqual(pairs("Revise: Always use Mandarin."), {"修订语言": "中文"})
        self.assertEqual(
            pairs("Always use English for revisions."), {"修订语言": "英文"}
        )
        self.assertEqual(
            pairs("以后回答和修订都用中文"), {"回答语言": "中文", "修订语言": "中文"}
        )
        self.assertEqual(
            _signals("For this document, always answer in Mandarin.")[0]["scope"],
            "document",
        )

    def test_content_is_not_an_output_language(self):
        for message in (
            "以后请解释英文写作。",
            "请检查中文原文",
            "请问为什么用英文回答？",
            "Always answer in Mandarin and English.",
            "请解释以下句子。\n> 以后用中文回答",
            "What is this called in English?",
        ):
            with self.subTest(message=message):
                proposal = {
                    "kind": "style",
                    "key": "回答语言",
                    "value": "英文",
                    "evidence": message,
                }
                self.assertFalse(pairs(message, [proposal]))

    def test_term_boundaries_and_direction(self):
        self.assertEqual(pairs("以后把MI统一译为互信息。"), {"MI": "互信息"})
        self.assertEqual(pairs("以后将误差统一写作不确定度。"), {"误差": "不确定度"})
        self.assertEqual(pairs("以后用“互信息”代替“MI”。"), {"MI": "互信息"})
        self.assertEqual(pairs("Always use XYZ instead of ABC."), {"ABC": "XYZ"})
        self.assertEqual(
            pairs("Always translate MI as mutual information."),
            {"MI": "mutual information"},
        )
        for message in (
            "Use bullets for clarity",
            "Always use SI units for pressures",
            'Compare "ABC" with "DEF"',
            "Please use examples to explain",
            "请解释“把 MI 译为互信息”",
            'Explain "translate MI as mutual information"',
            'Explain "use XYZ instead of ABC"',
        ):
            with self.subTest(message=message):
                self.assertFalse(pairs(message))

    def test_model_cannot_reverse_or_restore_a_negated_mapping(self):
        message = "以后把 MI 译为互信息"
        proposal = {"kind": "term", "key": "互信息", "value": "MI", "evidence": message}
        self.assertEqual(pairs(message, [proposal]), {"MI": "互信息"})
        message = "以后不要把 MI 译为互信息"
        self.assertFalse(
            pairs(message, [dict(proposal, evidence=message, key="MI", value="互信息")])
        )

    def test_batch_edit_does_not_create_even_a_pending_preference(self):
        for message in (
            'Revise: "ABC" should be translated into "DEF" in all slides.',
            "Revise: 把 ABC 统一译为 DEF，应用到所有幻灯片。",
            "Revise: Replace ABC with DEF throughout the document.",
        ):
            proposal = {
                "kind": "term",
                "key": "ABC",
                "value": "DEF",
                "evidence": message[8:],
            }
            self.b.learn({"message": message}, [proposal], _now())
        self.assertFalse(self.b.state()["pending"])
        self.assertFalse(self.active())

    def test_direct_replacement_and_disabled_learning(self):
        self.b.learn({"message": "以后用英文回答", "direct": True}, [], _now())
        self.assertFalse(self.active())
        self.learn("以后用中文回答")
        old_request = _now()
        self.change(op="toggle", enabled=False)
        self.learn("以后用英文回答")
        self.change(op="toggle", enabled=True)
        self.learn("以后用英文回答", old_request)
        self.assertEqual(self.active(), {"回答语言": "中文"})
        self.learn("以后用英文回答")
        self.assertEqual(self.active(), {"回答语言": "英文"})

    def test_history_deduplicates_jobs_and_skips_direct_replacements(self):
        book = Preferences(self.f, "other")
        entry = {"time": _now(), "request": {"message": "请用中文回答", "job": "job-1"}}
        direct = {
            "time": _now(),
            "request": {"message": "以后用英文回答", "direct": True},
        }
        book.import_history([entry, entry, entry, direct])
        self.assertFalse(self.active(book))
        self.assertEqual(book.state()["pending"][0]["count"], 1)
        self.assertFalse(self.b.state()["pending"])

    def test_only_active_fields_leave_the_store(self):
        self.learn("以后用中文回答。请简洁一点。")
        self.assertEqual(
            Preferences.active(self.b.state()),
            [{"scope": "global", "key": "回答语言", "value": "中文", "kind": "style"}],
        )

    def test_history(self):
        b = Preferences(self.f, "b")
        history = [
            {"request": {"message": msg}, "time": _now()}
            for msg in ["以后用中文回答", "以后用英文回答", "以后用中文回答"]
        ]
        b.import_history(history)
        self.assertEqual(self.active(b)["回答语言"], "中文")
        b.manual(
            {"op": "remove", "rev": b.state()["rev"], "id": b.state()["items"][0]["id"]}
        )
        b.import_history(history)
        self.assertFalse(self.active(b))


if __name__ == "__main__":
    unittest.main()
