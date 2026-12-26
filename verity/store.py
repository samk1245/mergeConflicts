"""SQLite persistence for pages and slices (so slice ids stay openable across restarts)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    url_key TEXT PRIMARY KEY, page_id TEXT NOT NULL, final_url TEXT, fetched_ts REAL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_pages_pid ON pages(page_id);
CREATE TABLE IF NOT EXISTS slices (
    slice_id TEXT PRIMARY KEY, page_id TEXT NOT NULL, idx INTEGER, payload TEXT NOT NULL);
"""

_PAGE_META_DROP = {"slices", "text", "links"}


class Store:
    def __init__(self, path: str):
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.RLock()
        with self._lock:
            self._db.executescript(_SCHEMA)

    def save_page(self, record: dict, keys: list[str]) -> None:
        meta = {k: v for k, v in record.items() if k not in _PAGE_META_DROP}
        payload = json.dumps(record)
        ts = record.get("fetched_ts", time.time())
        with self._lock:
            for k in set(keys):
                self._db.execute(
                    "INSERT OR REPLACE INTO pages(url_key,page_id,final_url,fetched_ts,payload) VALUES (?,?,?,?,?)",
                    (k, record["page_id"], record["final_url"], ts, payload),
                )
            for s in record["slices"]:
                self._db.execute(
                    "INSERT OR REPLACE INTO slices(slice_id,page_id,idx,payload) VALUES (?,?,?,?)",
                    (s["slice_id"], record["page_id"], s["index"], json.dumps({"slice": s, "page": meta})),
                )
            self._db.commit()

    def get_page(self, url_key: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT payload FROM pages WHERE url_key=?", (url_key,)).fetchone()
        return json.loads(row[0]) if row else None

    def get_slice(self, slice_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT payload FROM slices WHERE slice_id=?", (slice_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def all_pages(self) -> list[dict]:
        """Latest record per page_id (used by the local search index)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT payload FROM pages GROUP BY page_id HAVING fetched_ts = MAX(fetched_ts)"
            ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._db.close()
