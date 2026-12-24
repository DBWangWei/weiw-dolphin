"""Recognize common batch-edit phrases at both the edit and preference boundaries."""

import re

from errors import ReaderError

# A usability guard for recognizable requests. The hard boundary is the
# allowlist and patch validation, independent of matching human language.
BROAD_EDIT = re.compile(
    r"全文|全稿|全篇|整(?:个|份|本|套|篇)(?:文档|演示|讲稿|报告|材料|幻灯片|PPT|文章)|"
    r"(?:每一?|所有|全部|各|其他|其它|其余|别的|另外的?)(?:的)?(?:一|个|张)?(?:页面?|页码|幻灯片|段落|章节|段|地方|位置|部分|PPT|投影片|出现|匹配)|"
    r"整套|整份|整本|下一页|上一页|全局(?:统一|替换|修改|改|翻译)|一键替换|跨页|通篇|整篇|处处替换|"
    r"\b(?:all|every|other|remaining|each|each of the|all of the|all the|each and every)\s+(?:slides?|pages?|sections?|paragraphs?|occurrences?|instances?|matches?)\b|"
    r"\b(?:everywhere|globally|throughout|across the deck|replace all|entire (?:document|deck|presentation|file)|whole (?:document|deck|presentation|file))\b",
    re.I,
)


def broad_instruction(message):
    text = re.sub(r"\s+(?=[\u4e00-\u9fff])", "", message)
    return bool(BROAD_EDIT.search(text))


def check_scope(message, page):
    mentions = re.findall(
        r"(?:第\s*(\d+)\s*页|\b(?:page|slide)\s+(\d+)\b)", message, re.I
    )
    if broad_instruction(message) or any(int(x or y) != page for x, y in mentions):
        raise ReaderError(
            "当前仅支持选区及必要的同页衔接修改，无法跨页或批量替换。本次没有写入。请逐处选择并修订，或去掉 Revise: 先提问。"
        )
