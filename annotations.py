"""Portable annotations anchored to the exact document snapshot they describe."""

import hashlib
import json
import os
import re
import secrets
import stat
import tempfile
from pathlib import Path

from document import clean_text
from errors import ReaderError
from workspace_model import COLORS, MARKS, current_span

_FORMAT = "weiw-reader.annotations"
_MAX_BYTES = 8 * 1024 * 1024
MAX_ITEMS = 2000
_LIMIT = "每个文档最多保存 2,000 条批注，文件大小上限为 8 MiB。"
_BAD_EDIT = "请核对批注范围、类型和颜色。文字批注须填写内容，最多 8,000 字。"
_INVALID = "批注文件格式无效或版本不受支持，已保留原文件。请检查后重新打开。"
_CONFLICT = "批注文件已在工作台外改变，未覆盖。请重新打开文档。"


def check_mark(record, source):
    """Only accept an exact span on the source that the caller owns."""
    if not isinstance(record, dict) or set(record) != {
        "op",
        "start",
        "end",
        "quote",
        "color",
        "note",
    }:
        raise ReaderError(_BAD_EDIT)
    a, b = record["start"], record["end"]
    if (
        type(a) is not int
        or type(b) is not int
        or not 0 <= a < b <= len(source)
        or source[a:b] != record["quote"]
    ):
        raise ReaderError("批注选区与原文不一致，请重新请求动作。")
    style = dict(kind=record["op"], color=record["color"], note=record["note"])
    try:
        _style(style)
        clean_text(record["quote"], 100_000)
    except (ValueError, TypeError) as exc:
        raise ReaderError(_BAD_EDIT) from exc
    return dict(start=a, end=b, **style)


def _hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read(path):
    """Do not follow a sidecar symlink, consume a pipe, or split a hard link."""
    if path.parent.resolve(strict=True) != path.parent:
        raise ReaderError(_CONFLICT)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ReaderError("批注路径指向链接或特殊文件，请检查后重新打开。")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ReaderError(_CONFLICT)
        data = stream.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ReaderError("批注文件超过 8 MiB，未读取或改写。")
    return data


def _style(item):
    if item["kind"] not in MARKS or item["color"] not in COLORS:
        raise ValueError("unknown annotation type or color")
    clean_text(item["note"], 8000, empty=item["kind"] != "note")


def _anchor(item):
    a, b = item["start"], item["end"]
    quote = clean_text(item["quote"], 100_000)
    if type(a) is not int or type(b) is not int or a < 0 or b - a != len(quote):
        raise ValueError("invalid range")


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _decode(data, text, digest):
    payload = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique_keys)
    if (
        not isinstance(payload, dict)
        or set(payload) != {"format", "version", "items"}
        or payload["format"] != _FORMAT
        or type(payload["version"]) is not int
        or payload["version"] != 1
        or not isinstance(payload["items"], list)
        or len(payload["items"]) > MAX_ITEMS
    ):
        raise ValueError("unknown schema")
    items = {}
    for item in payload["items"]:
        if not isinstance(item, dict) or set(item) != {
            "id",
            "kind",
            "color",
            "note",
            "start",
            "end",
            "quote",
            "textHash",
        }:
            raise ValueError("malformed annotation")
        key = item["id"]
        if (
            not re.fullmatch("[0-9a-f]{32}", key)
            or key in items
            or not re.fullmatch("[0-9a-f]{64}", item["textHash"])
        ):
            raise ValueError("invalid id or digest")
        _style(item)
        _anchor(item)
        if (
            item["textHash"] == digest
            and text[item["start"] : item["end"]] != item["quote"]
        ):
            raise ValueError("invalid quote")
        items[key] = item
    return items


def _manual_offset(old, new, item):
    """Whole-buffer saves have no edit span. Require one unchanged side and a unique quote."""
    quote = item["quote"]
    a, b = item["start"], item["end"]
    pos = new.find(quote)
    if (
        old.find(quote) != a
        or old.find(quote, a + 1) >= 0
        or pos < 0
        or new.find(quote, pos + 1) >= 0
    ):
        return None
    if old[:a] == new[:pos] or old[b:] == new[pos + len(quote) :]:
        return pos
    return None


def _tool_offsets(items, before, operation):
    """A single document grant may move many untouched, even repeated, quotes."""
    mapped = {}
    if operation["op"] == "move":
        start, end, dest = (operation[k] for k in ("start", "end", "destination"))
        # Moving a block swaps two adjacent slices. No anchor may cross a cut.
        left, middle, right = sorted((start, end, dest))
        for key, row in items.items():
            a, b = row["start"], row["end"]
            if b <= left or a >= right:
                mapped[key] = a
            elif left <= a and b <= middle:
                mapped[key] = a + right - middle
            elif middle <= a and b <= right:
                mapped[key] = a - (middle - left)
    elif operation["op"] == "patches":
        changes = iter(operation["spans"])
        patch, shift = next(changes, None), 0
        for key, row in sorted(items.items(), key=lambda pair: pair[1]["start"]):
            while patch and patch[1] <= row["start"]:
                a, b, n = patch
                shift += n - (b - a)
                patch = next(changes, None)
            if not patch or patch[0] >= row["end"]:
                mapped[key] = row["start"] + shift
    return mapped


def _relocate(items, before, version, doc, operation=None):
    """Keep the old anchor intact on conflict so an exact restore can revive it."""
    history = doc.history()
    previous, digest = _hash(before), _hash(doc.text)
    manual = doc.version == version + 1 and history[-1]["span"] is None
    offsets = _tool_offsets(items, before, operation) if operation else None
    moved = items.copy()
    for key, item in items.items():
        if item["textHash"] != previous:
            continue
        if before[item["start"] : item["end"]] != item["quote"]:
            raise ValueError("invalid prior quote")
        if offsets is not None:
            start = offsets.get(key)
        elif manual:
            start = _manual_offset(before, doc.text, item)
        else:
            span = current_span(dict(item, version=version), history)
            start = span["start"] if span and span["version"] == doc.version else None
        if start is not None and doc.text.startswith(item["quote"], start):
            moved[key] = dict(
                item, start=start, end=start + len(item["quote"]), textHash=digest
            )
    return moved


class SidecarStore:
    """One atomic, revision-checked sidecar per file, shared by the adapters."""

    def __init__(self, doc):
        self.doc = doc
        self.path = doc.path.with_name(doc.name + ".weiw.json")
        self._items = {}
        self._data = None
        self._version = doc.version
        self.revision = secrets.token_hex(16)
        self.warning = ""
        try:
            self._data = _read(self.path)
            if self._data is not None:
                self._load_items(self._data)
        except ReaderError as exc:
            self.warning = str(exc)
        except OSError:
            self.warning = "无法读取批注文件，未改动该文件。请检查权限后重新打开。"
        except (ValueError, TypeError, RecursionError):
            self.warning = _INVALID

    def _load_items(self, data):
        raise NotImplementedError

    def _check_disk(self):
        try:
            self.doc._check_disk()
            if _read(self.path) != self._data:
                raise ReaderError(_CONFLICT)
        except OSError as exc:
            raise ReaderError("无法核对文档和批注文件，请重新打开。") from exc

    def _save(self, items):
        if self.warning:
            raise ReaderError(self.warning)
        data = (
            json.dumps(
                dict(format=self.format, version=1, items=list(items.values())),
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        ).encode("utf-8")
        if len(data) > _MAX_BYTES or len(items) > MAX_ITEMS:
            raise ReaderError(_LIMIT)
        try:
            stream = tempfile.NamedTemporaryFile(
                dir=self.path.parent, prefix=".weiw-annotations-", delete=False
            )
            tmp = Path(stream.name)
            try:
                with stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                self._check_disk()
                if self._data is not None:
                    mode = stat.S_IMODE(self.path.lstat().st_mode) & 0o777
                    if not mode & 0o222 or not os.access(self.path, os.W_OK):
                        raise ReaderError("批注文件为只读，未保存。")
                    tmp.chmod(mode)
                    os.replace(tmp, self.path)
                elif os.name == "nt":
                    os.rename(tmp, self.path)
                else:
                    os.link(tmp, self.path)
            finally:
                tmp.unlink(missing_ok=True)
        except OSError as exc:
            raise ReaderError("无法保存批注，请检查目录权限和磁盘空间。") from exc
        self._data = data

    def _check_revision(self, revision):
        if self.warning:
            raise ReaderError(self.warning)
        if revision != self.revision:
            raise ReaderError("批注已更新，请核对后重试。")
        if self.doc.version != self._version or self.doc._lease is None:
            raise ReaderError("文档已更改或关闭，请重新打开。")

    def _commit(self, items):
        self._save(items)
        self._items = items
        self.revision = secrets.token_hex(16)


class AnnotationStore(SidecarStore):
    """Text annotations are relocated after each source commit."""

    format = _FORMAT

    def __init__(self, doc):
        self._text = doc.text
        self._digest = _hash(doc.text)
        super().__init__(doc)

    def _load_items(self, data):
        self._items = _decode(data, self._text, self._digest)
        if self._version and any(
            i["textHash"] != self._digest for i in self._items.values()
        ):
            # Recover a source save interrupted before its sidecar was updated.
            old = self.doc.at(self._version - 1)
            self._items = _relocate(self._items, old, self._version - 1, self.doc)

    def _orphaned(self, item):
        return item["textHash"] != self._digest or (
            self._text[item["start"] : item["end"]] != item["quote"]
        )

    def view(self):
        items = []
        for item in self._items.values():
            row = item.copy()
            del row["textHash"]
            row["orphaned"] = self._orphaned(item)
            items.append(row)
        return dict(revision=self.revision, items=items, warning=self.warning)

    def _new_item(self, start, end, style):
        item = dict(
            style,
            id=secrets.token_hex(16),
            start=start,
            end=end,
            quote=self._text[start:end],
            textHash=self._digest,
        )
        _anchor(item)
        return item

    def add_many(self, revision, ranges, kind, color, note=""):
        return self.add_marks(
            revision,
            (
                dict(start=a, end=b, kind=kind, color=color, note=note)
                for a, b in ranges
            ),
        )

    def add_marks(self, revision, marks):
        """Validate the whole list and commit once. Do not partially apply a loop."""
        self._check_revision(revision)
        items = self._items.copy()

        def key(row):
            return tuple(row[k] for k in ("start", "end", "kind", "color", "note"))

        try:
            seen = {key(row) for row in items.values() if not self._orphaned(row)}
            size = 0
            for mark in marks:
                style = {k: mark[k] for k in ("kind", "color", "note")}
                _style(style)
                item = self._new_item(mark["start"], mark["end"], style)
                if key(item) in seen:
                    continue
                size += len(item["quote"]) + len(item["note"])
                if len(items) >= MAX_ITEMS or size > _MAX_BYTES:
                    raise ReaderError(_LIMIT)
                seen.add(key(item))
                items[item["id"]] = item
        except (TypeError, ValueError) as exc:
            raise ReaderError(_BAD_EDIT) from exc
        added = len(items) - len(self._items)
        if added:
            self._commit(items)
        else:
            # A repeat is successful only if the matched annotations still exist.
            self._check_disk()
        return added

    def edit(self, raw):
        if not isinstance(raw, dict):
            raise ReaderError(_BAD_EDIT)
        self._check_revision(raw.get("revision"))
        op = raw.get("op")
        items = self._items.copy()
        try:
            if op == "add":
                style = dict(
                    kind=raw["kind"],
                    color=raw.get("color", "yellow"),
                    note=raw.get("note", ""),
                )
                _style(style)
                item = self._new_item(raw["start"], raw["end"], style)
                if item["quote"] != raw["quote"]:
                    raise ReaderError("批注选区与正文不一致，请重新选择。")
                items[item["id"]] = item
            elif op in ("update", "remove"):
                key = raw["id"]
                if key not in items:
                    raise ReaderError("该批注已删除或不属于当前文档。")
                if op == "remove":
                    del items[key]
                else:
                    item = items[key].copy()
                    for field in ("kind", "color", "note"):
                        if field in raw:
                            item[field] = raw[field]
                    _style(item)
                    items[key] = item
            else:
                raise ValueError("unknown annotation operation")
        except (KeyError, TypeError, ValueError) as exc:
            raise ReaderError(_BAD_EDIT) from exc
        self._commit(items)

    def changed(self, operation=None):
        if self.doc.version == self._version:
            return
        previous, version = self._text, self._version
        self._text, self._version = self.doc.text, self.doc.version
        self.revision = secrets.token_hex(16)
        try:
            self._digest = _hash(self._text)
            if not self._items or self.warning:
                return
            moved = _relocate(self._items, previous, version, self.doc, operation)
            if moved != self._items:
                self._items = moved
                self._save(moved)
        except Exception:
            # The source already has a durable commit. Never ask to apply it twice.
            self.warning = (
                "正文已保存，但批注位置未能保存。请备份批注文件并重新打开文档。"
            )
