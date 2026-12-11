"""A tiny thread-safe on-disk cache (SQLite) with per-entry TTL."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


def default_cache_path() -> Path:
    from platformdirs import user_cache_dir

    return Path(user_cache_dir("bridgeday")) / "cache.sqlite3"


class Cache:
    """Key/value store for JSON-serialisable values.

    ``ttl_seconds`` applies on read: entries older than that are treated as
    missing (and overwritten on the next ``set``). A TTL of 0 disables reads.
    """

    def __init__(self, path: Path | str | None = None, ttl_seconds: float = 6 * 3600):
        self.path = Path(path) if path is not None else default_cache_path()
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30)
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS entries ("
                " key TEXT PRIMARY KEY, created REAL NOT NULL, value TEXT NOT NULL)"
            )
            self._conn.commit()

    def get(self, key: str) -> Any | None:
        if self.ttl_seconds <= 0:
            self.misses += 1
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT created, value FROM entries WHERE key = ?", (key,)
            ).fetchone()
        if row is None or time.time() - row[0] > self.ttl_seconds:
            self.misses += 1
            return None
        self.hits += 1
        return json.loads(row[1])

    def set(self, key: str, value: Any) -> None:
        payload = json.dumps(value, separators=(",", ":"))
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO entries (key, created, value) VALUES (?, ?, ?)",
                (key, time.time(), payload),
            )
            self._conn.commit()

    def purge_expired(self, max_age_seconds: float | None = None) -> int:
        """Delete entries older than ``max_age_seconds`` (default: the TTL)."""
        age = self.ttl_seconds if max_age_seconds is None else max_age_seconds
        with self._lock:
            cur = self._conn.execute("DELETE FROM entries WHERE created < ?", (time.time() - age,))
            self._conn.commit()
        return cur.rowcount

    def clear(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM entries")
            self._conn.commit()
        return cur.rowcount

    def __len__(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0])

    def close(self) -> None:
        with self._lock:
            self._conn.close()
