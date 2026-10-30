"""SQLite: пользователи, загрузки, настройки."""
from __future__ import annotations

import sqlite3
import time
from urllib.parse import urlparse

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT, name TEXT,
  first_seen INTEGER, last_seen INTEGER,
  banned INTEGER DEFAULT 0, allowed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS downloads(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, url TEXT, site TEXT,
  fmt TEXT, size INTEGER, ok INTEGER, error TEXT, ts INTEGER);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS admins(id INTEGER PRIMARY KEY, owner INTEGER DEFAULT 0, added_by INTEGER, ts INTEGER);
"""


class DB:
    def __init__(self, path: str):
        self.c = sqlite3.connect(path, check_same_thread=False)
        self.c.row_factory = sqlite3.Row
        self.c.executescript(SCHEMA)
        self.c.commit()

    # ---- settings
    def get(self, key: str, default=None):
        r = self.c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    def set(self, key: str, value) -> None:
        self.c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, str(value)))
        self.c.commit()

    # ---- users
    def touch(self, uid: int, username: str | None, name: str | None) -> None:
        now = int(time.time())
        self.c.execute(
            "INSERT INTO users(id,username,name,first_seen,last_seen) VALUES(?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET username=excluded.username, name=excluded.name, "
            "last_seen=excluded.last_seen", (uid, username, name, now, now))
        self.c.commit()

    def user(self, uid: int):
        return self.c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

    def set_flag(self, uid: int, flag: str, val: bool) -> None:
        assert flag in ("banned", "allowed")
        self.c.execute("INSERT OR IGNORE INTO users(id,first_seen,last_seen) VALUES(?,?,?)",
                       (uid, int(time.time()), 0))
        self.c.execute(f"UPDATE users SET {flag}=? WHERE id=?", (int(val), uid))
        self.c.commit()

    def users(self, offset=0, limit=10):
        return self.c.execute("SELECT * FROM users ORDER BY last_seen DESC LIMIT ? OFFSET ?",
                              (limit, offset)).fetchall()

    def user_count(self) -> int:
        return self.c.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def all_user_ids(self) -> list[int]:
        return [r[0] for r in self.c.execute("SELECT id FROM users WHERE banned=0")]

    def allowed_ids(self) -> set[int]:
        return {r[0] for r in self.c.execute("SELECT id FROM users WHERE allowed=1")}

    # ---- downloads
    def log_download(self, uid, url, fmt, size, ok, error=None) -> None:
        site = (urlparse(url).hostname or "?").removeprefix("www.")
        self.c.execute("INSERT INTO downloads(user_id,url,site,fmt,size,ok,error,ts) "
                       "VALUES(?,?,?,?,?,?,?,?)",
                       (uid, url, site, fmt, size or 0, int(ok), error, int(time.time())))
        self.c.commit()

    def today_count(self, uid: int) -> int:
        start = int(time.time()) - int(time.time()) % 86400
        return self.c.execute("SELECT COUNT(*) FROM downloads WHERE user_id=? AND ok=1 AND ts>=?",
                              (uid, start)).fetchone()[0]

    def stats(self) -> dict:
        q = self.c.execute
        total, size = q("SELECT COUNT(*), COALESCE(SUM(size),0) FROM downloads WHERE ok=1").fetchone()
        errors = q("SELECT COUNT(*) FROM downloads WHERE ok=0").fetchone()[0]
        by_day = q("SELECT date(ts,'unixepoch') d, COUNT(*) n FROM downloads WHERE ok=1 "
                   "GROUP BY d ORDER BY d DESC LIMIT 7").fetchall()
        sites = q("SELECT site, COUNT(*) n FROM downloads WHERE ok=1 GROUP BY site "
                  "ORDER BY n DESC LIMIT 5").fetchall()
        return {"users": self.user_count(), "downloads": total, "size": size, "errors": errors,
                "by_day": [(r[0], r[1]) for r in by_day], "sites": [(r[0], r[1]) for r in sites]}

    def last_errors(self, n=10):
        return self.c.execute("SELECT ts,user_id,url,error FROM downloads WHERE ok=0 "
                              "ORDER BY id DESC LIMIT ?", (n,)).fetchall()

    # ---- admins
    def seed_owners(self, ids) -> None:
        for i in ids:
            self.c.execute("INSERT INTO admins(id,owner,ts) VALUES(?,1,?) "
                           "ON CONFLICT(id) DO UPDATE SET owner=1", (i, int(time.time())))
        self.c.commit()

    def admins(self):
        return self.c.execute("SELECT a.id,a.owner,u.username,u.name FROM admins a "
                              "LEFT JOIN users u ON u.id=a.id ORDER BY a.owner DESC, a.ts").fetchall()

    def is_admin(self, uid: int) -> bool:
        return self.c.execute("SELECT 1 FROM admins WHERE id=?", (uid,)).fetchone() is not None

    def is_owner(self, uid: int) -> bool:
        return self.c.execute("SELECT 1 FROM admins WHERE id=? AND owner=1", (uid,)).fetchone() is not None

    def add_admin(self, uid: int, by: int) -> str:
        if not self.is_owner(by):
            return "Только владелец может добавлять админов."
        if self.is_admin(uid):
            return "Уже админ."
        self.c.execute("INSERT INTO admins(id,owner,added_by,ts) VALUES(?,0,?,?)",
                       (uid, by, int(time.time())))
        self.c.commit()
        return "ok"

    def remove_admin(self, uid: int, by: int) -> str:
        if not self.is_owner(by):
            return "Только владелец может удалять админов."
        if self.is_owner(uid):
            return "Владельца (ADMIN_IDS в .env) удалить нельзя."
        if not self.is_admin(uid):
            return "Это не админ."
        cnt = self.c.execute("SELECT COUNT(*) FROM admins").fetchone()[0]
        if uid == by and cnt <= 1:
            return "Нельзя удалить последнего админа."
        self.c.execute("DELETE FROM admins WHERE id=?", (uid,))
        self.c.commit()
        return "ok"

    def find_user(self, ref: str):
        ref = ref.strip().lstrip("@")
        if ref.lstrip("-").isdigit():
            return int(ref)
        r = self.c.execute("SELECT id FROM users WHERE lower(username)=lower(?)", (ref,)).fetchone()
        return r[0] if r else None

    def history(self, uid: int, n=10):
        return self.c.execute("SELECT ts,url,fmt,size,ok FROM downloads WHERE user_id=? "
                              "ORDER BY id DESC LIMIT ?", (uid, n)).fetchall()
