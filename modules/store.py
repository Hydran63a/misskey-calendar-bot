"""送った通知の記録（SQLite）。"""
from __future__ import annotations

import sqlite3
from pathlib import Path


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, timeout=30)
        self._db.execute("CREATE TABLE IF NOT EXISTS sent (account TEXT, key TEXT, "
                         "at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (account, key))")
        self._db.execute("CREATE TABLE IF NOT EXISTS initialized (account TEXT PRIMARY KEY)")
        self._db.commit()

    @staticmethod
    def peek_initialized(path: Path, account: str) -> bool:
        """ファイルを作らず・変えずに、初回の通知が済んでいるかを見る（--dry-run 用）。"""
        if not path.exists():
            return False
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        try:
            return db.execute("SELECT 1 FROM initialized WHERE account=?", (account,)).fetchone() is not None
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return False
            raise
        finally:
            db.close()

    def is_initialized(self, account: str) -> bool:
        return self._db.execute("SELECT 1 FROM initialized WHERE account=?",
                                (account,)).fetchone() is not None

    def set_initialized(self, account: str) -> None:
        with self._db:
            self._db.execute("INSERT OR IGNORE INTO initialized VALUES (?)", (account,))

    def close(self) -> None:
        self._db.close()

    def is_sent(self, account: str, key: str) -> bool:
        return self._db.execute("SELECT 1 FROM sent WHERE account=? AND key=?",
                                (account, key)).fetchone() is not None

    def claim(self, account: str, key: str) -> bool:
        """投稿する前に記録する。もう記録があれば False。"""
        with self._db:
            cursor = self._db.execute("INSERT OR IGNORE INTO sent (account, key) VALUES (?, ?)",
                                      (account, key))
        return cursor.rowcount == 1

    def release(self, account: str, key: str) -> None:
        """投稿に失敗したので記録を取り消す（次の回でやり直す）。"""
        with self._db:
            self._db.execute("DELETE FROM sent WHERE account=? AND key=?", (account, key))
