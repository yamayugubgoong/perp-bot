"""SQLite state: rule sets, per-rule alert state of each coin, and mutes (per coin, across all rules)."""
import json
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS rules (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  body        TEXT NOT NULL,             -- rule JSON (see rules.py)
  updated_at  REAL NOT NULL,
  updated_by  TEXT
);
CREATE TABLE IF NOT EXISTS hits (
  rule_id        INTEGER NOT NULL,
  symbol         TEXT NOT NULL,
  active         INTEGER NOT NULL DEFAULT 0,   -- passing right now (after exit confirmation)
  misses         INTEGER NOT NULL DEFAULT 0,   -- scans in a row without passing while active
  alert_msg_id   INTEGER,                      -- message to reply to when it drops out
  alert_price    REAL,
  alert_at       REAL,                         -- unix time of the last alert sent
  entered_at     REAL,
  PRIMARY KEY (rule_id, symbol)
);
CREATE TABLE IF NOT EXISTS mutes (symbol TEXT PRIMARY KEY, until REAL NOT NULL);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""

HIT_FIELDS = ("rule_id", "symbol", "active", "misses", "alert_msg_id", "alert_price", "alert_at", "entered_at")


class Store:
    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.commit()

    # ---- rules ----
    def rules(self, enabled_only: bool = False) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT * FROM rules ORDER BY id").fetchall()
        out = []
        for r in rows:
            body = json.loads(r["body"])
            if enabled_only and not body.get("enabled"):
                continue
            out.append({"id": r["id"], **body, "updated_at": r["updated_at"], "updated_by": r["updated_by"]})
        return out

    def rule(self, rule_id: int) -> dict | None:
        return next((r for r in self.rules() if r["id"] == rule_id), None)

    @staticmethod
    def _body(rule: dict) -> str:
        return json.dumps({k: rule[k] for k in ("name", "enabled", "universe", "funding", "rsi", "oi")},
                          ensure_ascii=False)

    def add_rule(self, rule: dict, by: str | None = None) -> int:
        with self.lock:
            cur = self.db.execute("INSERT INTO rules (body, updated_at, updated_by) VALUES (?, ?, ?)",
                                  (self._body(rule), time.time(), by))
            self.db.commit()
            return cur.lastrowid

    def update_rule(self, rule_id: int, rule: dict, by: str | None = None) -> bool:
        with self.lock:
            cur = self.db.execute("UPDATE rules SET body = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                                  (self._body(rule), time.time(), by, rule_id))
            # a changed rule starts fresh: coins that pass the new version get a new alert
            self.db.execute("DELETE FROM hits WHERE rule_id = ?", (rule_id,))
            self.db.commit()
            return cur.rowcount > 0

    def delete_rule(self, rule_id: int) -> bool:
        with self.lock:
            cur = self.db.execute("DELETE FROM rules WHERE id = ?", (rule_id,))
            self.db.execute("DELETE FROM hits WHERE rule_id = ?", (rule_id,))
            self.db.commit()
            return cur.rowcount > 0

    # ---- per-rule coin state ----
    def hit(self, rule_id: int, symbol: str) -> dict:
        with self.lock:
            r = self.db.execute("SELECT * FROM hits WHERE rule_id = ? AND symbol = ?", (rule_id, symbol)).fetchone()
        return dict(r) if r else {"rule_id": rule_id, "symbol": symbol, "active": 0, "misses": 0,
                                  "alert_msg_id": None, "alert_price": None, "alert_at": None, "entered_at": None}

    def save_hit(self, h: dict) -> None:
        with self.lock:
            self.db.execute(
                f"INSERT OR REPLACE INTO hits ({', '.join(HIT_FIELDS)}) VALUES ({', '.join('?' * len(HIT_FIELDS))})",
                tuple(h[k] for k in HIT_FIELDS))
            self.db.commit()

    def active_hits(self, rule_id: int) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(
                "SELECT * FROM hits WHERE rule_id = ? AND active = 1 ORDER BY symbol", (rule_id,))]

    def drop_hits_except(self, rule_ids: list[int]) -> None:
        """Forget alert state of rules that are switched off or gone (no drop-out messages for them)."""
        with self.lock:
            q = "DELETE FROM hits"
            if rule_ids:
                q += f" WHERE rule_id NOT IN ({', '.join('?' * len(rule_ids))})"
            self.db.execute(q, tuple(rule_ids))
            self.db.commit()

    # ---- mutes ----
    def mute(self, symbol: str, until: float | None) -> None:
        with self.lock:
            if until:
                self.db.execute("INSERT OR REPLACE INTO mutes (symbol, until) VALUES (?, ?)", (symbol, until))
            else:
                self.db.execute("DELETE FROM mutes WHERE symbol = ?", (symbol,))
            self.db.commit()

    def muted_until(self, symbol: str, now: float) -> float | None:
        with self.lock:
            r = self.db.execute("SELECT until FROM mutes WHERE symbol = ? AND until > ?", (symbol, now)).fetchone()
        return r["until"] if r else None

    def muted(self, now: float | None = None) -> list[dict]:
        now = now or time.time()
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM mutes WHERE until > ? ORDER BY until", (now,))]

    # ---- misc ----
    def get(self, k: str, default=None):
        with self.lock:
            r = self.db.execute("SELECT v FROM kv WHERE k = ?", (k,)).fetchone()
        return json.loads(r["v"]) if r else default

    def put(self, k: str, v) -> None:
        with self.lock:
            self.db.execute("INSERT INTO kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                            (k, json.dumps(v)))
            self.db.commit()
