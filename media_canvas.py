"""Media targets use an immutable time interval, never a character range."""

import json
import re
import secrets
from dataclasses import dataclass
from decimal import Decimal

from annotations import MAX_ITEMS, SidecarStore, _unique_keys
from document import clean_text
from errors import ReaderError
from workspace_model import COLORS, validate_fields

# Native players report seconds as doubles. Round once, at the browser boundary.
MAX_MS = 2**53 - 1
_BAD_RANGE = "请在媒体时长内选取时间段，结束时间须晚于起点。"
_BAD_NOTE = "请检查批注颜色和文字。批注需填写内容，最多 8,000 字。"


def check_range(start, end, duration):
    if not (
        type(start) is int
        and type(end) is int
        and type(duration) is int
        and 0 <= start < end <= duration <= MAX_MS
    ):
        raise ReaderError(_BAD_RANGE)


def _time(ms):
    minutes, seconds = divmod(ms // 1000, 60)
    return f"{minutes:02}:{seconds:02}.{ms % 1000:03}"


def capture_media(doc, raw, parent_target=None):
    """Validate view facts as hints. Never accept paths or a body-write grant."""
    doc.assert_current()
    state = raw.get("media")
    if not isinstance(state, dict) or set(state) != {
        "positionMs",
        "durationMs",
        "paused",
    }:
        raise ReaderError("请等待播放器载入媒体。")
    now, duration = state["positionMs"], state["durationMs"]
    if (
        type(now) is not int
        or type(duration) is not int
        or type(state["paused"]) is not bool
        or not 0 <= now <= duration <= MAX_MS
        or not duration
    ):
        raise ReaderError("播放器的时间无效。")
    selection = raw.get("selection")
    target = None
    if raw.get("answerId") is not None:
        if selection is not None:
            raise ReaderError("请只引用回答或时间段。")
        target = parent_target
    elif raw.get("scope") == "selection":
        if not isinstance(selection, dict) or set(selection) != {"startMs", "endMs"}:
            raise ReaderError(_BAD_RANGE)
        target = dict(
            kind="timeRange",
            version=doc.version,
            fingerprint=doc.fingerprint,
            **selection,
        )
    elif raw.get("scope") != "visible" or selection is not None:
        raise ReaderError("音视频只支持时间信息和时间段。")
    context = dict(state)
    quote = f"播放位置 {_time(now)} / {_time(duration)}"
    if target:
        a, b = target["startMs"], target["endMs"]
        check_range(a, b, duration)
        context["selection"] = dict(startMs=a, endMs=b)
        quote = f"时间段 {_time(a)} – {_time(b)}"
    return context, target, quote


@dataclass(frozen=True)
class MediaGrant:
    access: str
    ops: tuple
    duration_ms: int
    may_replace_source = False
    program_marks = False  # The Python text helpers only understand source offsets.
    rules = """Choose one allowed canvasAction={op,query,text,color}. Leave unused strings empty.
Use seek with query = absolute decimal seconds, at most three fractional digits, within duration.
Calculate relative seeks from the supplied positionMs. play and pause take no arguments.
Use note for the selected time range only, with non-empty text and a color from annotationColors.
Return none for unsupported or unauthorized actions and during tool calls. Never claim it already ran."""

    @classmethod
    def discover(cls, state, target, access):
        if access not in ("view", "annotate"):
            raise ReaderError("媒体原件只读。可选择播放控制或时间批注。")
        ops = ["none", "seek", "play" if state["paused"] else "pause"]
        if target and access == "annotate":
            ops.append("note")
        else:
            access = "view"
        return cls(access, tuple(ops), state["durationMs"])

    @property
    def may_mark(self):
        return "note" in self.ops

    def validate(self, item):
        op = validate_fields(item, self.ops)
        if (op != "seek" and item["query"]) or (
            op != "note" and (item["text"] or item["color"])
        ):
            raise ReaderError("媒体动作包含多余参数。")
        if op == "none":
            return None
        if op == "seek":
            if not re.fullmatch(r"[0-9]{1,13}(?:\.[0-9]{1,3})?", item["query"]):
                raise ReaderError("跳转时间应为秒数。")
            ms = int(Decimal(item["query"]) * 1000)
            if ms > self.duration_ms:
                raise ReaderError("跳转时间超过本文件时长。")
            return dict(op=op, timeMs=ms)
        if op == "note":
            _style(item["color"], item["text"])
            return dict(op=op, color=item["color"], text=item["text"])
        return dict(op=op)


def _style(color, note):
    if color not in COLORS:
        raise ReaderError(_BAD_NOTE)
    try:
        clean_text(note, 8000)
    except ValueError as exc:
        raise ReaderError(_BAD_NOTE) from exc


class MediaNotes(SidecarStore):
    """The same atomic persistence and conflict checks as document notes."""

    format = "weiw-reader.media-annotations"

    def _load_items(self, data):
        body = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique_keys)
        if (
            not isinstance(body, dict)
            or set(body) != {"format", "version", "items"}
            or body["format"] != self.format
            or type(body["version"]) is not int
            or body["version"] != 1
            or not isinstance(body["items"], list)
            or len(body["items"]) > MAX_ITEMS
        ):
            raise ValueError("invalid media sidecar")
        items = {}
        for item in body["items"]:
            if (
                not isinstance(item, dict)
                or set(item)
                != {"id", "kind", "startMs", "endMs", "fingerprint", "note", "color"}
                or not re.fullmatch("[0-9a-f]{32}", item["id"])
                or item["id"] in items
                or item["kind"] != "note"
                or not re.fullmatch("[0-9a-f]{64}", item["fingerprint"])
            ):
                raise ValueError("invalid time annotation")
            check_range(item["startMs"], item["endMs"], MAX_MS)
            _style(item["color"], item["note"])
            items[item["id"]] = item
        self._items = items

    def view(self):
        items = []
        for x in self._items.values():
            row = x.copy()
            row["orphaned"] = row.pop("fingerprint") != self.doc.fingerprint
            items.append(row)
        return dict(revision=self.revision, warning=self.warning, items=items)

    def edit(self, raw):
        self._check_revision(raw.get("revision"))
        op = raw.get("op")
        key = raw.get("id")
        items = self._items.copy()
        if op == "add":
            check_range(raw.get("startMs"), raw.get("endMs"), raw.get("durationMs"))
            key = secrets.token_hex(16)
            items[key] = dict(
                id=key,
                kind="note",
                fingerprint=self.doc.fingerprint,
                startMs=raw["startMs"],
                endMs=raw["endMs"],
            )
        elif (
            op not in ("update", "remove")
            or not isinstance(key, str)
            or key not in items
        ):
            raise ReaderError("时间批注已删除或操作无效。")
        if op == "remove":
            del items[key]
        else:
            color, note = raw.get("color"), raw.get("note")
            _style(color, note)
            items[key] = dict(items[key], color=color, note=note)
        self._commit(items)

    def add_suggestion(self, revision, target, suggestion):
        self.edit(
            dict(
                op="add",
                revision=revision,
                color=suggestion["color"],
                note=suggestion["text"],
                startMs=target["startMs"],
                endMs=target["endMs"],
                durationMs=suggestion["durationMs"],
            )
        )
