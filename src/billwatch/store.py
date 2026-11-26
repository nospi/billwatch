"""SQLite store for bills, their progress and analysis results."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS bills (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    type        TEXT,
    who         TEXT,          -- portfolio (government bills) or sponsor (private bills)
    house       TEXT,
    status      TEXT,
    summary     TEXT,
    url         TEXT,
    updated     TEXT,          -- creation time of the record in the APH feed (ISO 8601)
    activity    TEXT,          -- date of the latest stage (ISO 8601 date)
    first_seen  TEXT NOT NULL, -- when billwatch first saw the bill
    progress    TEXT NOT NULL DEFAULT '[]',
    bill_doc    TEXT,
    em_doc      TEXT,
    score       INTEGER,
    hits        TEXT,          -- JSON list of rule hits with clause citations
    rights      TEXT,          -- JSON list of rights from the EM, or null if no statement
    analysed    TEXT,
    seen        INTEGER NOT NULL DEFAULT 0  -- 1 after the user marks the bill as read
);
CREATE INDEX IF NOT EXISTS bills_updated ON bills(updated);
"""

_JSON = ("progress", "hits", "rights")


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(bills)")}
        if "activity" not in cols:  # databases created before 0.1.1
            self.db.execute("ALTER TABLE bills ADD COLUMN activity TEXT")

    def get(self, bill_id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM bills WHERE id = ?", (bill_id,)).fetchone()
        return _decode(row) if row else None

    def upsert(self, bill: dict) -> None:
        bill = {k: json.dumps(v) if k in _JSON else v for k, v in bill.items()}
        cols = ", ".join(bill)
        marks = ", ".join(f":{k}" for k in bill)
        updates = ", ".join(f"{k} = excluded.{k}" for k in bill if k not in ("id", "first_seen"))
        self.db.execute(
            f"INSERT INTO bills ({cols}) VALUES ({marks}) ON CONFLICT(id) DO UPDATE SET {updates}",
            bill,
        )
        self.db.commit()

    def query(self, since: str | None = None, unseen: bool = False) -> list[dict]:
        sql, args = "SELECT * FROM bills WHERE 1=1", []
        if since:
            # Recent if it was introduced or had a stage in the window.
            sql += " AND (updated >= ? OR activity >= ?)"
            args += [since, since[:10]]
        if unseen:
            sql += " AND seen = 0"
        return [_decode(r) for r in self.db.execute(sql, args)]

    def all_ids(self) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT id FROM bills")]

    def mark_seen(self, ids: list[str], seen: bool = True) -> int:
        cur = self.db.executemany(
            "UPDATE bills SET seen = ? WHERE id = ?", [(int(seen), i) for i in ids]
        )
        self.db.commit()
        return cur.rowcount


def _decode(row: sqlite3.Row) -> dict:
    d = dict(row)
    for k in _JSON:
        if d.get(k) is not None:
            d[k] = json.loads(d[k])
    return d
