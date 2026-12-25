"""Document-scoped configuration and an append-only log of the application/CLI boundary."""

import json
import sqlite3
from contextlib import closing
from urllib.parse import parse_qs

from document import packed
from errors import ReaderError
from preferences import _now

SWITCHES = ("session", "python", "bash", "autoMarks")


class AgentJournal:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS agent_config (
                    document TEXT PRIMARY KEY, config TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS agent_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, document TEXT NOT NULL,
                    job TEXT NOT NULL, time TEXT NOT NULL, kind TEXT NOT NULL,
                    data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS events_by_file ON agent_events(document, seq);
                CREATE INDEX IF NOT EXISTS events_by_job ON agent_events(document, job, seq);
            """)

    def open(self, doc_id):
        # The workspace holds the document's exclusive lease before recovery.
        with closing(sqlite3.connect(self.path)) as db, db:
            row = db.execute(
                "SELECT config FROM agent_config WHERE document=?", (doc_id,)
            ).fetchone()
            active = db.execute(
                """
                SELECT job FROM agent_events WHERE document=? AND job != ''
                GROUP BY job HAVING SUM(kind='queued') > 0 AND
                SUM(kind IN ('done','error','discarded','interrupted'))=0
            """,
                (doc_id,),
            ).fetchall()
            for (job,) in active:
                db.execute(
                    "INSERT INTO agent_events(document,job,time,kind,data) VALUES (?,?,?,?,?)",
                    (
                        doc_id,
                        job,
                        _now(),
                        "interrupted",
                        packed("上次服务已退出。请核对文件与对话记录，未自动重试。"),
                    ),
                )
        return (
            json.loads(row[0])
            if row
            else dict.fromkeys(SWITCHES, False) | {"revision": 0, "id": None}
        )

    def save(self, doc_id, cfg):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO agent_config VALUES(?,?)", (doc_id, packed(cfg))
            )

    def configure(self, doc_id, old, raw, backend):
        if type(raw.get("revision")) is not int or raw["revision"] != old["revision"]:
            raise ReaderError("设置已更新，请重新打开设置。")
        if (
            any(type(raw.get(k)) is not bool for k in SWITCHES)
            or type(raw.get("reset", False)) is not bool
        ):
            raise ReaderError("请核对智能助手设置。")
        if (raw["python"] or raw["bash"]) and not backend:
            raise ReaderError("本机没有可用的隔离环境。未在宿主系统执行代码。")
        config = {k: raw[k] for k in SWITCHES}
        reset = raw.get("reset") or not config["session"]
        config.update(revision=old["revision"] + 1, id=None if reset else old["id"])
        config["since"] = (
            _now() if reset or not old["session"] else old.get("since", "")
        )
        self.save(doc_id, config)
        self.append(doc_id, "", "session", dict(config, id=None, reset=bool(reset)))
        return config

    def append(self, doc_id, job, kind, data):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO agent_events(document,job,time,kind,data) VALUES(?,?,?,?,?)",
                (doc_id, job, _now(), kind, packed(data)),
            )

    def read(self, query, documents):
        params = parse_qs(query, max_num_fields=5)
        if any(len(v) != 1 for v in params.values()):
            raise ValueError("duplicate filter")
        args = {k: v[0] for k, v in params.items()}
        doc_id = args.get("documentId")
        if doc_id not in documents:
            raise ReaderError("请先打开对应文件。")
        sql = "SELECT seq, job, time, kind, data FROM agent_events WHERE document=?"
        values = [doc_id]
        if args.get("job"):
            sql += " AND job=?"
            values.append(args["job"])
        for key, sign in (("before", "<"), ("after", ">")):
            if key in args:
                n = int(args[key])
                if not 0 <= n < 2**63:
                    raise ValueError("cursor")
                sql += " AND seq" + sign + "?"
                values.append(n)
        order = "ASC" if "after" in args else "DESC"
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                sql + " ORDER BY seq " + order + " LIMIT 41", values
            ).fetchall()
        events = [
            dict(seq=n, job=job, time=t, kind=kind, data=json.loads(data))
            for n, job, t, kind, data in rows[:40]
        ]
        return dict(events=events, more=len(rows) > 40)
