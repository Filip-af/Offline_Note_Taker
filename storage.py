"""
storage.py
Manages local transcript storage in text / JSON / SQLite formats.
No external dependencies beyond the standard library.
"""

from __future__ import annotations
import os
import json
import sqlite3
from datetime import datetime
from pathlib import Path


class StorageManager:
    """
    Writes transcripts to one or more local formats.
    Call start_session() before write(), close_session() when done.
    """

    def __init__(self, out_dir: str, fmt: str = "text"):
        self._dir    = Path(out_dir)
        self._fmt    = fmt                   # "text" | "json" | "sqlite" | "all"
        self._dir.mkdir(parents=True, exist_ok=True)

        self._session_id: str = ""
        self._txt_path:  Path | None = None
        self._json_path: Path | None = None
        self._db_path:   Path | None = None

        self._txt_fh  = None       # open file handle
        self._db_conn = None
        self._json_entries: list[dict] = []

    # ─────────────────────────────────────────
    def start_session(self, started_at: datetime):
        ts  = started_at.strftime("%Y%m%d_%H%M%S")
        sid = f"session_{ts}"
        self._session_id     = sid
        self._json_entries   = []

        if self._use("text"):
            self._txt_path = self._dir / f"{sid}.txt"
            self._txt_fh   = self._txt_path.open("w", encoding="utf-8", buffering=1)
            self._txt_fh.write(
                f"# Offline Audio Transcript\n"
                f"# Session: {started_at.isoformat()}\n"
                f"# ─────────────────────────────────────────\n\n"
            )

        if self._use("json"):
            self._json_path = self._dir / f"{sid}.json"

        if self._use("sqlite"):
            self._db_path  = self._dir / "transcripts.db"
            self._db_conn  = sqlite3.connect(str(self._db_path))
            self._init_db()

    # ─────────────────────────────────────────
    def write(self, timestamp: str, text: str, source: str = "SYS"):
        entry = {
            "session": self._session_id,
            "ts":      timestamp,
            "source":  source,
            "text":    text,
        }

        if self._use("text") and self._txt_fh:
            self._txt_fh.write(f"[{timestamp}] <{source}> {text}\n")
            self._txt_fh.flush()

        if self._use("json"):
            self._json_entries.append(entry)
            # write/overwrite the whole file each time (small overhead)
            self._flush_json()

        if self._use("sqlite") and self._db_conn:
            self._db_conn.execute(
                "INSERT INTO segments (session_id, timestamp, source, text) "
                "VALUES (?, ?, ?, ?)",
                (self._session_id, timestamp, source, text)
            )
            self._db_conn.commit()

    # ─────────────────────────────────────────
    def close_session(self):
        if self._txt_fh:
            self._txt_fh.write(
                f"\n# ─────────────────────────────────────────\n"
                f"# Session ended {datetime.now().isoformat()}\n"
                f"# Segments: {len(self._json_entries)}\n"
            )
            self._txt_fh.close()
            self._txt_fh = None

        if self._use("json") and self._json_path:
            self._flush_json()

        if self._db_conn:
            self._db_conn.close()
            self._db_conn = None

    # ─────────────────────────────────────────
    #  DB schema
    # ─────────────────────────────────────────
    def _init_db(self):
        self._db_conn.execute("""
            CREATE TABLE IF NOT EXISTS segments (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT    NOT NULL,
                timestamp  TEXT    NOT NULL,
                source     TEXT    NOT NULL DEFAULT 'SYS',
                text       TEXT    NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        self._db_conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                started_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        self._db_conn.execute(
            "INSERT OR IGNORE INTO sessions (session_id) VALUES (?)",
            (self._session_id,)
        )
        self._db_conn.commit()

    # ─────────────────────────────────────────
    #  Helpers
    # ─────────────────────────────────────────
    def _use(self, fmt: str) -> bool:
        return self._fmt == fmt or self._fmt == "all"

    def _flush_json(self):
        if not self._json_path:
            return
        with self._json_path.open("w", encoding="utf-8") as f:
            json.dump({
                "session":  self._session_id,
                "segments": self._json_entries,
            }, f, indent=2, ensure_ascii=False)

    # ─────────────────────────────────────────
    #  Static helper: query a session from SQLite
    # ─────────────────────────────────────────
    @staticmethod
    def query_sessions(db_path: str) -> list[dict]:
        conn = sqlite3.connect(db_path)
        rows = conn.execute(
            "SELECT s.session_id, s.started_at, COUNT(g.id) "
            "FROM sessions s LEFT JOIN segments g ON s.session_id = g.session_id "
            "GROUP BY s.session_id ORDER BY s.started_at DESC"
        ).fetchall()
        conn.close()
        return [{"session": r[0], "started": r[1], "segments": r[2]} for r in rows]

    @staticmethod
    def get_session_text(db_path: str, session_id: str) -> list[dict]:
        conn = sqlite3.connect(db_path)
        rows = conn.execute(
            "SELECT timestamp, source, text FROM segments "
            "WHERE session_id = ? ORDER BY id",
            (session_id,)
        ).fetchall()
        conn.close()
        return [{"ts": r[0], "source": r[1], "text": r[2]} for r in rows]
