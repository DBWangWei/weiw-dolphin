"""Persistent chat and append-only document edits for the local reader."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime as _JournalClock


class Conflict(Exception):
    """Another client committed a document change since the request started."""


class Journal:
    def __init__(self, path, initial):
        if not isinstance(initial, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in initial.items()
        ):
            raise ValueError("Invalid initial blocks")
        self.path = path
        with self._transaction(write=True) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS reader_events "
                "(seq INTEGER PRIMARY KEY, event TEXT NOT NULL)"
            )
            first = db.execute(
                "SELECT event FROM reader_events ORDER BY seq LIMIT 1"
            ).fetchone()
            if first is None:
                self._append(db, kind="initial", blocks=initial)
            elif json.loads(first[0])["blocks"] != initial:
                raise ValueError("This history belongs to different document content")

    @contextmanager
    def _transaction(self, write=False):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            # Serialize the base-version check and insert even across processes.
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    @staticmethod
    def _append(db, **event):
        event["time"] = (
            _JournalClock.now().astimezone().isoformat(timespec="milliseconds")
        )
        try:
            payload = json.dumps(
                event, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid journal data") from exc
        db.execute("INSERT INTO reader_events(event) VALUES (?)", (payload,))

    @staticmethod
    def _read(db):
        history, chat, undo, redo = [], [], [], []
        blocks = {}
        for (payload,) in db.execute("SELECT event FROM reader_events ORDER BY seq"):
            event = json.loads(payload)
            kind, target = event["kind"], event.get("target")
            request, updates = event.get("request", {}), event.get("updates", {})
            if kind == "initial":
                blocks = event["blocks"]
            # History is an audit trail. Only the navigation stacks lose a
            # redo branch when a new revision or restore is committed.
            if kind == "undo":
                redo.append(undo.pop())
            elif kind == "redo":
                undo.append(redo.pop())
            elif kind == "initial" or updates:
                undo.append(len(history))
                redo.clear()
            if kind == "initial" or updates:
                changes = [
                    {"id": key, "before": blocks[key], "after": value}
                    for key, value in updates.items()
                ]
                blocks.update(updates)
                history.append(
                    {
                        "version": len(history),
                        "kind": kind,
                        "time": event["time"],
                        "target": target,
                        "request": request,
                        "changes": changes,
                    }
                )
            if kind in ("question", "revision"):
                chat.append(
                    {
                        "version": len(history) - 1,
                        "kind": kind,
                        "time": event["time"],
                        "request": request,
                        "answer": event["answer"],
                    }
                )
        state = {
            "version": len(history) - 1,
            "blocks": blocks,
            "history": history,
            "chat": chat,
            "canUndo": len(undo) > 1,
            "canRedo": bool(redo),
        }
        return state, undo, redo

    def state(self):
        with self._transaction() as db:
            return self._read(db)[0]

    def _checked(self, db, base):
        if type(base) is not int or base < 0:
            raise ValueError("Invalid document version")
        state, undo, redo = self._read(db)
        if state["version"] != base:
            raise Conflict("Document changed. Reload the current version and retry.")
        return state, undo, redo

    def record(self, base, kind, request, answer, updates):
        with self._transaction(write=True) as db:
            state, _, _ = self._checked(db, base)
            blocks = state["blocks"]
            if (
                kind not in ("revision", "question")
                or not isinstance(request, dict)
                or not isinstance(answer, str)
                or not isinstance(updates, dict)
            ):
                raise ValueError("Invalid chat entry")
            if kind == "question" and updates:
                raise ValueError("Questions cannot modify text")
            ids = request.get("ids", [])
            if (
                not isinstance(ids, list)
                or any(not isinstance(i, str) or i not in blocks for i in ids)
                or any(
                    key not in blocks or not isinstance(text, str)
                    for key, text in updates.items()
                )
            ):
                raise ValueError("Invalid block id or text")
            edits = {key: text for key, text in updates.items() if text != blocks[key]}
            self._append(db, kind=kind, request=request, answer=answer, updates=edits)
            return self._read(db)[0]

    def move(self, base, kind, target=None, guard=None):
        with self._transaction(write=True) as db:
            state, undo, redo = self._checked(db, base)
            if kind == "undo" and len(undo) > 1:
                target = undo[-2]
            elif kind == "redo" and redo:
                target = redo[-1]
            elif (
                kind != "restore" or type(target) is not int or not 0 <= target <= base
            ):
                raise ValueError("Unavailable history action or invalid target")
            # Roll back just the affected blocks, including changes made by
            # intermediate undo/redo actions. Any prior audit entry is valid.
            edits = {}
            for entry in reversed(state["history"][target + 1 :]):
                for change in entry["changes"]:
                    edits[change["id"]] = change["before"]
            edits = {
                key: text for key, text in edits.items() if text != state["blocks"][key]
            }
            if not edits:
                return state
            request = {"patches": guard(state["blocks"], edits)} if guard else {}
            self._append(db, kind=kind, target=target, updates=edits, request=request)
            return self._read(db)[0]
