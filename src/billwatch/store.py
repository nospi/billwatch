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

-- Every document version we have seen. Rows are never changed or deleted.
CREATE TABLE IF NOT EXISTS versions (
    id       INTEGER PRIMARY KEY,
    bill_id  TEXT NOT NULL REFERENCES bills(id),
    kind     TEXT NOT NULL,          -- "bill" or "em"
    label    TEXT NOT NULL,          -- "first-reps", "third-reps", "aspassed", EM file name
    ord      INTEGER NOT NULL,       -- position on the bill page (bill text oldest first)
    url      TEXT NOT NULL UNIQUE,
    sha256   TEXT NOT NULL,          -- of the downloaded file
    fetched  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS versions_bill ON versions(bill_id, kind, ord);

-- Searchable units: one clause or schedule item of a bill, or a group of EM paragraphs.
CREATE TABLE IF NOT EXISTS chunks (
    id          INTEGER PRIMARY KEY,
    version_id  INTEGER NOT NULL REFERENCES versions(id),
    ord         INTEGER NOT NULL,
    ref         TEXT NOT NULL,       -- "cl 126", "Sch 1 item 12", "EM para 40"
    heading     TEXT NOT NULL,
    location    TEXT NOT NULL,
    text        TEXT NOT NULL,
    sha256      TEXT NOT NULL        -- of heading + text, to find changed clauses
);
CREATE INDEX IF NOT EXISTS chunks_version ON chunks(version_id, ord);

-- Chapter, Part and Schedule headings of a bill version (the bill's own table of contents).
CREATE TABLE IF NOT EXISTS headings (
    version_id  INTEGER NOT NULL REFERENCES versions(id),
    ord         INTEGER NOT NULL,
    kind        TEXT NOT NULL,      -- "Chapter", "Part" or "Schedule"
    num         TEXT NOT NULL,
    title       TEXT NOT NULL,
    generic     INTEGER NOT NULL    -- 1 for titles like "Preliminary" or "Amendments"
);
CREATE INDEX IF NOT EXISTS headings_version ON headings(version_id, ord);

-- Committee inquiries (from the APH Current Inquiries page).
CREATE TABLE IF NOT EXISTS inquiries (
    key         TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    url         TEXT,
    committee   TEXT,
    chamber     TEXT,
    referred    TEXT,
    closes      TEXT,           -- submissions close (ISO date)
    reports     TEXT,           -- reporting date (ISO date)
    status      TEXT,
    bills       TEXT NOT NULL DEFAULT '[]',  -- JSON list of linked bill ids
    current     INTEGER NOT NULL DEFAULT 1,  -- 0 when it leaves the Current Inquiries page
    first_seen  TEXT NOT NULL,
    checked     TEXT NOT NULL
);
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

    def version(self, url: str) -> dict | None:
        row = self.db.execute("SELECT * FROM versions WHERE url = ?", (url,)).fetchone()
        return dict(row) if row else None

    def versions(self, bill_id: str, kind: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM versions WHERE bill_id = ?", [bill_id]
        if kind:
            sql += " AND kind = ?"
            args.append(kind)
        return [dict(r) for r in self.db.execute(sql + " ORDER BY kind, ord", args)]

    def add_version(self, version: dict, chunks: list[dict]) -> int:
        """Store a document version and its chunks in one transaction."""
        with self.db:
            cur = self.db.execute(
                "INSERT INTO versions (bill_id, kind, label, ord, url, sha256, fetched)"
                " VALUES (:bill_id, :kind, :label, :ord, :url, :sha256, :fetched)",
                version,
            )
            vid = cur.lastrowid
            self.db.executemany(
                "INSERT INTO chunks (version_id, ord, ref, heading, location, text, sha256)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (vid, i, c["ref"], c["heading"], c["location"], c["text"], c["sha256"])
                    for i, c in enumerate(chunks)
                ],
            )
        return vid

    def replace_headings(self, version_id: int, rows: list[dict]) -> None:
        with self.db:
            self.db.execute("DELETE FROM headings WHERE version_id = ?", (version_id,))
            self.db.executemany(
                "INSERT INTO headings (version_id, ord, kind, num, title, generic)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (version_id, i, h["kind"], h["num"], h["title"], int(h["generic"]))
                    for i, h in enumerate(rows)
                ],
            )

    def headings(self, version_id: int) -> list[dict]:
        rows = self.db.execute(
            "SELECT kind, num, title, generic FROM headings WHERE version_id = ? ORDER BY ord",
            (version_id,),
        )
        return [dict(r) for r in rows]

    def replace_chunks(self, version_id: int, chunks: list[dict]) -> None:
        """Rebuild the chunks of a version (they come from the document, so this is safe)."""
        with self.db:
            self.db.execute("DELETE FROM chunks WHERE version_id = ?", (version_id,))
            self.db.executemany(
                "INSERT INTO chunks (version_id, ord, ref, heading, location, text, sha256)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (version_id, i, c["ref"], c["heading"], c["location"], c["text"], c["sha256"])
                    for i, c in enumerate(chunks)
                ],
            )

    def amended(self) -> list[str]:
        """Bills with more than one stored text version."""
        rows = self.db.execute(
            "SELECT bill_id FROM versions WHERE kind = 'bill' GROUP BY bill_id HAVING COUNT(*) > 1"
        )
        return [r[0] for r in rows]

    def inquiry(self, key: str) -> dict | None:
        row = self.db.execute("SELECT * FROM inquiries WHERE key = ?", (key,)).fetchone()
        return _inq(row) if row else None

    def upsert_inquiry(self, inq: dict) -> None:
        inq = {**inq, "bills": json.dumps(inq["bills"])}
        cols = ", ".join(inq)
        marks = ", ".join(f":{k}" for k in inq)
        updates = ", ".join(f"{k} = excluded.{k}" for k in inq if k not in ("key", "first_seen"))
        with self.db:
            self.db.execute(
                f"INSERT INTO inquiries ({cols}) VALUES ({marks})"
                f" ON CONFLICT(key) DO UPDATE SET {updates}",
                inq,
            )

    def set_current_inquiries(self, keys: list[str]) -> None:
        with self.db:
            self.db.execute("UPDATE inquiries SET current = 0")
            self.db.executemany(
                "UPDATE inquiries SET current = 1 WHERE key = ?", [(k,) for k in keys]
            )

    def inquiries(self, current_only: bool = True) -> list[dict]:
        sql = "SELECT * FROM inquiries" + (" WHERE current = 1" if current_only else "")
        return [_inq(r) for r in self.db.execute(sql)]

    def inquiries_for(self, bill_id: str) -> list[dict]:
        return [i for i in self.inquiries(current_only=False) if bill_id in i["bills"]]

    def titles(self) -> dict[str, str]:
        return {r[0]: r[1] for r in self.db.execute("SELECT id, title FROM bills")}

    def all_versions(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM versions ORDER BY id")]

    def chunks(self, version_id: int) -> list[dict]:
        rows = self.db.execute(
            "SELECT * FROM chunks WHERE version_id = ? ORDER BY ord", (version_id,)
        )
        return [dict(r) for r in rows]

    def without_versions(self) -> list[str]:
        rows = self.db.execute(
            "SELECT id FROM bills WHERE id NOT IN (SELECT DISTINCT bill_id FROM versions)"
        )
        return [r[0] for r in rows]

    def all_ids(self) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT id FROM bills")]

    def mark_seen(self, ids: list[str], seen: bool = True) -> int:
        cur = self.db.executemany(
            "UPDATE bills SET seen = ? WHERE id = ?", [(int(seen), i) for i in ids]
        )
        self.db.commit()
        return cur.rowcount


def _inq(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["bills"] = json.loads(d["bills"])
    return d


def _decode(row: sqlite3.Row) -> dict:
    d = dict(row)
    for k in _JSON:
        if d.get(k) is not None:
            d[k] = json.loads(d[k])
    return d
