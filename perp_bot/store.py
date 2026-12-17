"""SQLite state: which coins are currently 'in' (passing), their alert message, and mutes."""
import json
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS coins (
  symbol         TEXT PRIMARY KEY,
  active         INTEGER NOT NULL DEFAULT 0,   -- passing right now (after exit confirmation)
  misses         INTEGER NOT NULL DEFAULT 0,   -- scans in a row without passing while active
  alert_msg_id   INTEGER,                      -- message to reply to when it drops out
  alert_price    REAL,
  alert_at       REAL,                         -- unix time of the last alert sent
  entered_at     REAL,
  muted_until    REAL
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


class Store:
    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.commit()

    def coin(self, symbol: str) -> dict:
        with self.lock:
            r = self.db.execute("SELECT * FROM coins WHERE symbol = ?", (symbol,)).fetchone()
        return dict(r) if r else {"symbol": symbol, "active": 0, "misses": 0, "alert_msg_id": None,
                                  "alert_price": None, "alert_at": None, "entered_at": None, "muted_until": None}

    def save(self, c: dict) -> None:
        with self.lock:
            self.db.execute(
                """INSERT INTO coins (symbol, active, misses, alert_msg_id, alert_price, alert_at, entered_at, muted_until)
                   VALUES (:symbol, :active, :misses, :alert_msg_id, :alert_price, :alert_at, :entered_at, :muted_until)
                   ON CONFLICT(symbol) DO UPDATE SET active=excluded.active, misses=excluded.misses,
                     alert_msg_id=excluded.alert_msg_id, alert_price=excluded.alert_price, alert_at=excluded.alert_at,
                     entered_at=excluded.entered_at, muted_until=excluded.muted_until""", c)
            self.db.commit()

    def active(self) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM coins WHERE active = 1 ORDER BY symbol")]

    def mute(self, symbol: str, until: float | None) -> None:
        c = self.coin(symbol)
        c["muted_until"] = until
        self.save(c)

    def muted(self, now: float | None = None) -> list[dict]:
        now = now or time.time()
        with self.lock:
            return [dict(r) for r in self.db.execute(
                "SELECT * FROM coins WHERE muted_until > ? ORDER BY muted_until", (now,))]

    def get(self, k: str, default=None):
        with self.lock:
            r = self.db.execute("SELECT v FROM kv WHERE k = ?", (k,)).fetchone()
        return json.loads(r["v"]) if r else default

    def put(self, k: str, v) -> None:
        with self.lock:
            self.db.execute("INSERT INTO kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                            (k, json.dumps(v)))
            self.db.commit()
