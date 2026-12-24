"""Plan one local Canvas edit against the host's current, LF-normalized source."""

import html

from document import clean_text
from errors import ReaderError

MAX_TEXT = 2_000_000  # Same limit as saving a manual source edit.


def _text(value):
    try:
        value = clean_text(value, MAX_TEXT, empty=True)
    except ValueError as exc:
        raise ReaderError("请提供有效的文字，长度不能超过 200 万字符。") from exc
    return value.replace("\r\n", "\n").replace("\r", "\n")


def annotation_movement(raw):
    """Retain the minimum normalized inputs needed after a whole-file tool edit."""
    op = raw["op"]
    if op == "move":
        return {key: raw[key] for key in ("op", "start", "end", "destination")}
    if op == "replaceAll":
        return dict(op=op, query=_text(raw["query"]), length=len(_text(raw["text"])))
    return None


def _check_size(size):
    if size > MAX_TEXT:
        raise ReaderError("修改后的正文超过 200 万字符，请缩小修改范围。")


def _replace_all(source, query, text):
    if not query:
        raise ReaderError("请填写要查找的文字。")
    hits = source.count(query)
    if not hits:
        raise ReaderError("未找到要替换的文字。")
    if query == text:
        raise ReaderError("替换前后的文字相同。")
    # count and replace both use non-overlapping literal matches. Bound the
    # resulting document *before* multiplying arbitrary user-supplied strings.
    _check_size(len(source) + hits * (len(text) - len(query)))
    return source.replace(query, text)


def _move(source, start, end, destination):
    """The destination is a boundary in the original source before removal."""
    if (
        type(destination) is not int
        or not 0 <= destination <= len(source)
        or start <= destination <= end
    ):
        raise ReaderError("请在当前源码的选区之外指定移动位置，避开选区两端。")
    _check_size(len(source))
    chunk = source[start:end]
    if destination < start:
        moved = source[:destination] + chunk + source[destination:start] + source[end:]
    else:
        moved = source[:start] + source[end:destination] + chunk + source[destination:]
    if moved == source:
        raise ReaderError("移动后正文没有变化。")
    return moved


def plan_edit(doc, raw):
    """Return (scope, span, replacement) for Workspace.propose. Never write here."""
    if not isinstance(raw, dict):
        raise ReaderError("无效的编辑请求。")
    op = raw.get("op")
    view = raw.get("view", "preview")
    whole = raw.get("whole", False)
    if view not in ("preview", "source") or type(whole) is not bool:
        raise ReaderError("请核对当前视图和修改范围。")
    source = doc.text
    document = dict(version=doc.version, start=0, end=len(source), whole=True)
    if whole:
        # Both operations replace raw source. They must be approved as a
        # document edit even when the resulting text differs in only one spot.
        if op == "replace":
            return "document", document, _text(raw.get("text"))
        if op == "replaceAll":
            result = _replace_all(
                source, _text(raw.get("query")), _text(raw.get("text"))
            )
            return "document", document, result
        raise ReaderError("此操作需要指定一个原文选区。")
    if op == "replaceAll":
        raise ReaderError("全部替换需要明确选择全文。")
    if op not in ("replace", "insertBefore", "insertAfter", "delete", "move"):
        raise ReaderError("不支持的编辑操作。")

    a, b = raw.get("start"), raw.get("end")
    if (
        type(a) is not int
        or type(b) is not int
        or not 0 <= a < b <= len(source)
        or raw.get("quote") != source[a:b]
    ):
        raise ReaderError("选区和当前原文不一致，请重新选择。")

    if op == "move":
        if view != "source":
            raise ReaderError("请切换到源码视图后移动文字。")
        return "document", document, _move(source, a, b, raw.get("destination"))

    span = dict(version=doc.version, start=a, end=b)
    text = "" if op == "delete" else _text(raw.get("text"))
    if op in ("insertBefore", "insertAfter") and not text:
        raise ReaderError("请填写要插入的文字。")
    if doc.format == "html" and view == "preview":
        text = html.escape(text, quote=False)
    # Keep the original span as the protected target even for insertion.
    if op == "insertBefore":
        text += source[a:b]
    elif op == "insertAfter":
        text = source[a:b] + text
    _check_size(len(source) - (b - a) + len(text))
    return "selection", span, text
