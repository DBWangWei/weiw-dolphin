"""Resolve a Canvas quote to one source file. Codex never supplies coordinates or a path."""

import html

from codex_client import CONTRACT, QUESTION
from document import clean_text, packed
from errors import ReaderError
from preferences import Preferences
from ranges import make_patches, overlaps

MAX_CONTEXT = 100_000
NEAR = 420

REVISION = """Return zero or one edit with an id from allowed and the replacement text, using outputFormat.
'selection' replaces ONLY selected. 'nearby' replaces the exact concatenation before + selected + after,
including all unchanged context verbatim. It must touch the selection. 'document' replaces the entire
document. Do not use a partial edit for a whole-document instruction. Preserve source markup unless
the user explicitly requests changes to it. Do not add active elements, external resources or scripts.
All reference files are read-only. If unsupported, explain why in answer and return edits: []."""


ACTION_RULES = """Recommend at most ONE action. Only use canvasActions listed in the input.
Return canvasAction={op,text,query,color}, all strings. No files, IDs, offsets or commands.
Unused fields are empty strings. Use op=none if unsupported. For highlight, underline, strike
or note, color is yellow, green, blue, pink, purple or orange and text is an optional comment
(required for note). These annotating actions, hide, show, replace, insertBefore, insertAfter
and delete act on the supplied selection only.
For ALL occurrences of a specific phrase in the active file use highlightAll, underlineAll,
strikeAll or noteAll, even in PDF preview or without a selection. Set query to the literal
phrase only, color and text as for a single mark. This is ONE annotation action. The host
searches locally, ignoring case and allowing PDF line wraps. Do not count occurrences yourself,
ask for a manual selection, or use replaceAll for marks. Only suggest a file-wide mark when
the user requests all occurrences. Never invent the phrase from unrelated context. Use none
if asked for a semantic category, partial scope or exceptions you cannot express.
For replace and insert*, text is the new content only. For find or makeVisible, query is a literal search string. For replaceAll (whole file only),
query is the exact nonempty literal and text its replacement. showAll reveals hidden passages.
revealNext reveals one. Never add active elements, external resources or scripts.
Reference files are read-only. Explain the suggestion without claiming it has run."""

MARKS = ("highlight", "underline", "strike", "note")
BATCH_MARKS = {kind + "All": kind for kind in MARKS}


def action_options(target):
    ops = ["none", "find", "makeVisible", "revealNext", "showAll", *BATCH_MARKS]
    if target and target.get("whole"):
        ops.append("replaceAll")
    elif target:
        ops.extend(
            [*MARKS, "hide", "show", "replace", "insertBefore", "insertAfter", "delete"]
        )
    return ops


def validate_action(item, target):
    """Accept only typed suggestions. Coordinates are never supplied by Codex."""
    if (
        not isinstance(item, dict)
        or set(item) != {"op", "query", "text", "color"}
        or not all(isinstance(v, str) for v in item.values())
    ):
        raise ReaderError("动作建议的格式不正确。")
    op = item["op"]
    if op not in action_options(target):
        raise ReaderError("建议超出当前允许的操作范围。")
    if op == "none":
        return None
    result = {"op": op}
    if op in ("find", "makeVisible", "replaceAll") or op in BATCH_MARKS:
        result["query"] = clean_text(item["query"], 6000)
    kind = BATCH_MARKS.get(op, op)
    if kind in MARKS:
        if item["color"] not in ("yellow", "green", "blue", "pink", "purple", "orange"):
            raise ReaderError("不支持这种批注颜色。")
        result["color"] = item["color"]
        result["text"] = clean_text(item["text"], 8000, kind != "note")
    if op in ("replace", "replaceAll", "insertBefore", "insertAfter"):
        result["text"] = clean_text(
            item["text"], MAX_CONTEXT, op in ("replace", "replaceAll")
        )
    return result


def current_span(target, history):
    """Rebase only through precisely recorded, non-overlapping accepted edits."""
    if target is None:
        return None
    a, b, version = target["start"], target["end"], target["version"]
    for entry in history:
        if entry["version"] <= version:
            continue
        change = entry.get("span")
        if target.get("whole") or not change or entry["version"] != version + 1:
            return None
        if change["end"] <= a:
            delta = change["length"] - (change["end"] - change["start"])
            a, b = a + delta, b + delta
        elif change["start"] < b:
            return None
        version = entry["version"]
    return dict(target, start=a, end=b, version=version)


def capture(doc, raw):
    scope = raw.get("scope")
    if scope == "document":
        return dict(version=doc.version, start=0, end=len(doc.text), whole=True), ""
    if scope == "visible":
        if raw.get("selection"):
            raise ValueError("scope")
        return None, clean_text(raw.get("visible"), MAX_CONTEXT)
    if scope != "selection":
        raise ReaderError("请选择引用范围。")
    selected = raw.get("selection")
    if not isinstance(selected, dict):
        raise ReaderError("请先在文档中选择文字。")
    text = clean_text(selected.get("text"), MAX_CONTEXT)
    if "start" not in selected and "end" not in selected:
        return None, text
    a, b = selected.get("start"), selected.get("end")
    if (
        type(a) is not int
        or type(b) is not int
        or not 0 <= a < b <= len(doc.text)
        or doc.text[a:b] != text
    ):
        raise ReaderError("选区和源码不一致，请重新选择。")
    return dict(version=doc.version, start=a, end=b), text


def prepare(
    doc,
    target,
    quote,
    view,
    instruction,
    refs,
    parent,
    revision,
    template,
    settings,
    *,
    surroundings=None,
    suggest=False,
):
    """Freeze context on submission. No implicit other files, full source, or transcript."""
    preview_html = view == "preview" and doc.format == "html"
    allowed = {}
    data = dict(
        instruction=instruction,
        fileName=doc.name,
        view=view,
        format=doc.format,
        references=refs,
        activePreferences=Preferences.active(settings),
        outputFormat="text" if doc.format == "pdf" or preview_html else doc.format,
    )
    if parent:
        data.update(parent)
    if target is None:
        if revision:
            raise ReaderError(
                "选区无法精确映射到当前源码，只能提问。请重新选取或切换到源码。"
            )
        data["context"] = quote
    else:
        a, b = target["start"], target["end"]
        if target.get("whole"):
            data["document"] = doc.text
            data["outputFormat"] = "text" if doc.format == "pdf" else doc.format
            allowed["document"] = target
        else:
            start, end = max(0, a - NEAR), min(len(doc.text), b + NEAR)
            if preview_html:
                # Never include hidden elements or tag attributes on either side.
                start = (
                    doc.text.rfind(">", start, a) + 1
                    if ">" in doc.text[start:a]
                    else start
                )
                if "<" in doc.text[b:end]:
                    end = doc.text.index("<", b, end)
            data.update(
                before=doc.text[start:a], selected=doc.text[a:b], after=doc.text[b:end]
            )
            allowed["selection"] = target
            if (start, end) != (a, b) and not preview_html:
                allowed["nearby"] = dict(target, start=start, end=end)
    if surroundings is not None:
        if not isinstance(surroundings, dict):
            raise ValueError("surroundings")
        data.pop("context", None)
        data.update(
            selected=quote,
            before=clean_text(surroundings.get("before"), NEAR, True),
            after=clean_text(surroundings.get("after"), NEAR, True),
        )
    data["allowed"] = list(allowed) if revision else []
    if suggest:
        data["canvasActions"] = action_options(target)
    payload = packed(data)
    if len(payload) > MAX_CONTEXT:
        raise ReaderError("本次上下文超过 10 万字符，请缩小选区或减少引用文件。")
    prompt = "\n\n".join(
        (
            template,
            CONTRACT,
            ACTION_RULES if suggest else REVISION if revision else QUESTION,
            payload,
        )
    )
    return prompt, allowed if revision else {}


def plan(doc, allowed, result, view):
    """Parse one bounded proposal. 'nearby' cannot be upgraded to the whole file."""
    edits = result.get("edits")
    if not isinstance(edits, list) or len(edits) > 1:
        raise ReaderError("每次只能对同一份文档提交一处替换。")
    if not edits:
        return None
    edit = edits[0]
    if (
        not isinstance(edit, dict)
        or not isinstance(edit.get("id"), str)
        or edit["id"] not in allowed
    ):
        raise ReaderError("修改超出本次允许的范围，未写入。")
    scope = edit["id"]
    span = allowed[scope]
    text = (
        clean_text(edit.get("text"), MAX_CONTEXT, True)
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )
    if scope == "nearby":
        source = doc.at(span["version"])
        selection = allowed["selection"]
        a, b = span["start"], span["end"]
        left = source[a : selection["start"]]
        right = source[selection["end"] : b]
        if (
            text.startswith(left)
            and text.endswith(right)
            and len(text) >= len(left) + len(right)
        ):
            text = text[len(left) : len(text) - len(right)]
            span, scope = selection, "selection"
        else:
            # A changed neighbour cannot justify a write that ignores the quote.
            old = source[a:b]
            selected = source[selection["start"] : selection["end"]]
            if selected in text:
                # A repeated copy of the quote may legitimately survive elsewhere.
                # Avoid a quadratic diff for very large ambiguous proposals.
                part = dict(id="nearby", start=len(left), end=len(left) + len(selected))
                if len(old) * len(text) > 4_000_000 or not overlaps(
                    make_patches({"nearby": old}, {"nearby": text}, [part]), [part]
                ):
                    raise ReaderError("无法确认建议修改了选区，请重新选择目标。")
    if doc.format == "html" and view == "preview" and scope == "selection":
        text = html.escape(text, quote=False)
    return scope, span, text
