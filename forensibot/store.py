"""SQLite persistence: runs (with the full agent conversation, so a paused run survives a restart),
files and the audit log. Anyone can open the .db file afterwards and check what happened."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, case_id TEXT, status TEXT, state_json TEXT, messages_json TEXT,
  created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, ts REAL, actor TEXT, event TEXT,
  file_id TEXT, reason TEXT, message TEXT, data_json TEXT);
CREATE INDEX IF NOT EXISTS audit_run ON audit(run_id);
"""


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # runs
    def new_run_id(self) -> str:
        return "run_" + uuid.uuid4().hex[:10]

    def save_run(self, run_id: str, state: Dict[str, Any], messages: List[Dict[str, Any]]) -> None:
        now = time.time()
        with self._lock:
            self._db.execute(
                "INSERT INTO runs(run_id, case_id, status, state_json, messages_json, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(run_id) DO UPDATE SET status=excluded.status, "
                "state_json=excluded.state_json, messages_json=excluded.messages_json, updated_at=excluded.updated_at",
                (run_id, state["case"]["case_id"], state["status"], json.dumps(state), json.dumps(messages), now, now))
            self._db.commit()

    def load_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if not row:
            return None
        return {"state": json.loads(row["state_json"]), "messages": json.loads(row["messages_json"])}

    def runs_today(self) -> int:
        since = time.time() - 86400
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM runs WHERE created_at>?", (since,)).fetchone()[0]

    # audit
    def add_audit(self, run_id: str, actor: str, event: str, message: str = "", file_id: Optional[str] = None,
                  reason: Optional[str] = None, data: Optional[Dict[str, Any]] = None) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO audit(run_id, ts, actor, event, file_id, reason, message, data_json) VALUES(?,?,?,?,?,?,?,?)",
                (run_id, time.time(), actor, event, file_id, reason, message, json.dumps(data or {})))
            self._db.commit()

    def audit(self, run_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM audit WHERE run_id=? ORDER BY id", (run_id,)).fetchall()
        return [{"seq": i + 1, "ts": r["ts"], "actor": r["actor"], "event": r["event"], "file_id": r["file_id"],
                 "reason": r["reason"], "message": r["message"], "data": json.loads(r["data_json"])}
                for i, r in enumerate(rows)]
