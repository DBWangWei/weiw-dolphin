# All offsets in the local reader protocol count Unicode code points, [start, end).
from difflib import SequenceMatcher as _RangeMatcher


class RangeConflict(Exception):
    """An intervening edit invalidated the exact text span."""


def overlaps(parts, other):
    """Touching boundaries are safe. An insertion inside a span is a change to it."""
    return any(
        a["id"] == b["id"] and a["start"] < b["end"] and b["start"] < a["end"]
        for a in parts
        for b in other
    )


def _range_patch(key, a, b, text):
    return {"id": key, "start": a, "end": b, "text": text}


def _range_check(blocks, part):
    a, b = part["start"], part["end"]
    if (
        part["id"] not in blocks
        or type(a) is not int
        or type(b) is not int
        or not 0 <= a <= b <= len(blocks[part["id"]])
    ):
        raise RangeConflict("选区位置已失效，请重新选取原文。")


def _range_diff(key, before, after):
    # Prefer local changes to a whole-block overwrite. If an unanchored edit
    # could be in several copies of a repeated phrase, protect all candidates.
    common = min(len(before), len(after))
    left = right = 0
    while left < common and before[left] == after[left]:
        left += 1
    while right < common and before[-1 - right] == after[-1 - right]:
        right += 1
    ambiguous = left + right > common
    if ambiguous:
        left, right = common - right, common - left
    a = before[left : len(before) - right]
    b = after[left : len(after) - right]
    # Bound worst-case work on long repetitive passages.
    if ambiguous or not a or not b or len(a) * len(b) > 4000000:
        return [_range_patch(key, left, len(before) - right, b)]
    return [
        _range_patch(key, left + i, left + j, b[m:n])
        for op, i, j, m, n in _RangeMatcher(None, a, b, autojunk=False).get_opcodes()
        if op != "equal"
    ]


def make_patches(blocks, updates, parts):
    """Convert complete model outputs into edits against a single base version."""
    result = []
    for key, new in updates.items():
        old = blocks[key]
        if old == new:
            continue
        hits = [p for p in parts if p["id"] == key]
        if len(hits) == 1:
            p = hits[0]
            _range_check(blocks, p)
            a, b = p["start"], p["end"]
            cut = len(new) - (len(old) - b)
            if cut >= a and old[:a] == new[:a] and old[b:] == new[cut:]:
                result.append(_range_patch(key, a, b, new[a:cut]))
                continue
        result.extend(_range_diff(key, old, new))
    return result


def apply_patches(blocks, patches):
    """Return only changed blocks. All spans refer to the unmodified input."""
    by_id = {}
    for p in patches:
        _range_check(blocks, p)
        by_id.setdefault(p["id"], []).append(p)
    changes = {}
    for key, items in by_id.items():
        old = blocks[key]
        pieces, cursor, last_insertion = [], 0, None
        for p in sorted(items, key=lambda q: (q["start"], q["end"])):
            a, b = p["start"], p["end"]
            if a < cursor or a == b == last_insertion:
                raise RangeConflict("修改范围相互重叠，请重新选取原文。")
            if a == b:
                last_insertion = a
            pieces.extend((old[cursor:a], p["text"]))
            cursor = b
        pieces.append(old[cursor:])
        new = "".join(pieces)
        if new != old:
            changes[key] = new
    return changes


def _range_history_edits(entry, ch):
    key, old, new = ch["id"], ch["before"], ch["after"]
    request = entry.get("request") or {}
    exact = [p for p in request.get("patches", []) if p["id"] == key]
    if exact:
        if apply_patches({key: old}, exact).get(key, old) != new:
            raise RangeConflict("版本记录与修改内容不一致，请重新选择。")
        return exact
    return make_patches({key: old}, {key: new}, request.get("parts", []))


def _range_advance(parts, edits):
    # All edits within one history entry use the same unshifted coordinates.
    if overlaps(parts, edits):
        return None
    shifted = []
    for p in parts:
        a, b = p["start"], p["end"]
        if a == b and any(e["start"] == e["end"] == a for e in edits):
            return None
        delta = sum(
            len(e["text"]) - (e["end"] - e["start"]) for e in edits if e["end"] <= a
        )
        shifted.append(dict(p, start=a + delta, end=b + delta))
    return shifted


def _range_rebase(parts, history, base):
    if type(base) is not int or base < 0 or (history and base > history[-1]["version"]):
        raise RangeConflict("无法确认原文版本，请刷新页面。")
    result = [dict(p) for p in parts]
    positions = {}
    for n, p in enumerate(result):
        positions.setdefault(p["id"], []).append(n)
    entries = [event for event in history if event["version"] > base]
    for key, indices in positions.items():
        original = current = [result[i] for i in indices]
        original_text = text = None
        snapshots = {base: current}
        for event in entries:
            change = next((c for c in event["changes"] if c["id"] == key), None)
            if change:
                before, after = change["before"], change["after"]
                if original_text is None:
                    original_text = before
                    for p in current:
                        _range_check({key: before}, p)
                elif text != before:
                    raise RangeConflict("历史记录不连续，请重新选择原文。")
                target = event.get("target")
                restoring = event.get("kind") in ("undo", "redo", "restore")
                if restoring and after == original_text:
                    current = original
                elif restoring and target in snapshots:
                    current = snapshots[target]
                elif current is not None:
                    current = _range_advance(
                        current, _range_history_edits(event, change)
                    )
                text = after
            snapshots[event["version"]] = current
        if current is None:
            raise RangeConflict("原文选区已有修改，请重新选取，避免覆盖已有改动。")
        for i, p in zip(indices, current):
            if text is not None:
                _range_check({key: text}, p)
                if (
                    text[p["start"] : p["end"]]
                    != original_text[result[i]["start"] : result[i]["end"]]
                ):
                    raise RangeConflict("原文内容已变化，请重新选择。")
            result[i] = p
    return result


def rebase_parts(parts, history, base):
    return _range_rebase(parts, history, base)


def rebase_patches(patches, history, base):
    return _range_rebase(patches, history, base)


def replacement_patches(blocks, parts, text, info=None):
    """Substitute the answer verbatim. Only join adjacent paragraphs of like kind."""
    if not parts or not isinstance(text, str):
        raise RangeConflict("没有可替换的原文。")
    order = {k: n for n, k in enumerate(blocks)}
    ids = [p["id"] for p in parts]
    for p in parts:
        _range_check(blocks, p)
    last = parts[-1]
    consecutive = all(order[a] + 1 == order[b] for a, b in zip(ids, ids[1:]))
    full_join = (
        len(parts) > 1
        and consecutive
        and all(p["end"] == len(blocks[p["id"]]) for p in parts[:-1])
        and all(p["start"] == 0 for p in parts[1:])
    )
    if info is not None:
        groups = {info[k]["group"] for k in ids}
        full_join = (
            full_join
            and len(groups) == 1
            and info[ids[0]]["group"].endswith(("speech", "reason"))
        )
    # Keep newline boundaries in their existing paragraphs where possible.
    lines = text.split("\n", len(parts) - 1)
    if len(lines) > 1:
        lines[-1:-1] = [""] * (len(parts) - len(lines))
    else:
        lines.extend([""] * (len(parts) - 1))
        if full_join:
            lines[0] += blocks[last["id"]][last["end"] :]
            parts = [*parts[:-1], dict(last, end=len(blocks[last["id"]]))]
    return [
        _range_patch(p["id"], p["start"], p["end"], line)
        for p, line in zip(parts, lines)
        if blocks[p["id"]][p["start"] : p["end"]] != line
    ]
