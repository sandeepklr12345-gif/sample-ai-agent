"""Shared working memory. SQLite for the prototype; the interface is small enough
to swap for PostgreSQL later (see README)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid


class Memory:
    def __init__(self, path: str = ":memory:"):
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions(
                    id TEXT PRIMARY KEY, problem TEXT, created REAL,
                    status TEXT, meta TEXT, result TEXT);
                CREATE TABLE IF NOT EXISTS messages(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, seq INTEGER,
                    ts REAL, stage TEXT, round INTEGER, agent TEXT, kind TEXT, data TEXT);
                CREATE INDEX IF NOT EXISTS idx_msg_session ON messages(session_id, seq);
                CREATE TABLE IF NOT EXISTS lessons(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, stage TEXT, text TEXT,
                    UNIQUE(stage, text));
                """
            )

    # --- lessons: mistakes to avoid repeating in later runs ---
    def add_lessons(self, items: list[tuple[str, str]]) -> int:
        n = 0
        with self._lock:
            for stage, txt in items:
                txt = " ".join(str(txt).split())[:300]
                if not txt:
                    continue
                cur = self._db.execute(
                    "INSERT OR IGNORE INTO lessons(ts, stage, text) VALUES(?,?,?)", (time.time(), stage, txt)
                )
                n += cur.rowcount
            self._db.commit()
        return n

    def get_lessons(self, limit: int = 10) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT stage, text FROM lessons ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [{"stage": r["stage"], "text": r["text"]} for r in rows]

    def create_session(self, problem: str, meta: dict | None = None) -> str:
        sid = uuid.uuid4().hex[:12]
        with self._lock:
            self._db.execute(
                "INSERT INTO sessions(id, problem, created, status, meta) VALUES(?,?,?,?,?)",
                (sid, problem, time.time(), "running", json.dumps(meta or {})),
            )
            self._db.commit()
        return sid

    def add_message(self, sid: str, ev: dict) -> int:
        with self._lock:
            row = self._db.execute(
                "SELECT COALESCE(MAX(seq),0)+1 FROM messages WHERE session_id=?", (sid,)
            ).fetchone()
            seq = row[0]
            self._db.execute(
                "INSERT INTO messages(session_id, seq, ts, stage, round, agent, kind, data) VALUES(?,?,?,?,?,?,?,?)",
                (sid, seq, ev["ts"], ev["stage"], ev["round"], ev["agent"], ev["kind"],
                 json.dumps(ev["data"], ensure_ascii=False)),
            )
            self._db.commit()
        return seq

    def finish_session(self, sid: str, status: str, result: dict | None) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE sessions SET status=?, result=? WHERE id=?",
                (status, json.dumps(result, ensure_ascii=False) if result is not None else None, sid),
            )
            self._db.commit()

    def messages(self, sid: str) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM messages WHERE session_id=? ORDER BY seq", (sid,)
            ).fetchall()
        return [
            {"seq": r["seq"], "ts": r["ts"], "stage": r["stage"], "round": r["round"],
             "agent": r["agent"], "kind": r["kind"], "data": json.loads(r["data"])}
            for r in rows
        ]

    def get_session(self, sid: str) -> dict | None:
        with self._lock:
            r = self._db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if not r:
            return None
        return {"id": r["id"], "problem": r["problem"], "created": r["created"], "status": r["status"],
                "meta": json.loads(r["meta"] or "{}"),
                "result": json.loads(r["result"]) if r["result"] else None}

    def list_sessions(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, problem, created, status FROM sessions ORDER BY created DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]
