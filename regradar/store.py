"""SQLite store and change detection.

The store answers exactly one question well: what is different since the last
run? It never interprets a disappearance as a repeal.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
    uid         TEXT PRIMARY KEY,
    source_id   TEXT NOT NULL,
    source_name TEXT NOT NULL,
    country     TEXT NOT NULL,
    lang        TEXT NOT NULL,
    role        TEXT NOT NULL,
    title       TEXT NOT NULL,
    url         TEXT NOT NULL,
    published   TEXT,
    summary     TEXT,
    body_hash   TEXT NOT NULL,
    topics      TEXT,
    kind        TEXT,
    deadline    TEXT,
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL,
    times_seen  INTEGER NOT NULL DEFAULT 1,
    status      TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE IF NOT EXISTS changes (
    run_id   TEXT NOT NULL,
    uid      TEXT NOT NULL,
    change   TEXT NOT NULL,
    detail   TEXT,
    at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    run_id    TEXT PRIMARY KEY,
    started   TEXT NOT NULL,
    finished  TEXT,
    sources_ok    INTEGER DEFAULT 0,
    sources_fail  INTEGER DEFAULT 0,
    new_count     INTEGER DEFAULT 0,
    changed_count INTEGER DEFAULT 0,
    gone_count    INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS source_health (
    run_id    TEXT NOT NULL,
    source_id TEXT NOT NULL,
    status    TEXT NOT NULL,
    detail    TEXT,
    items     INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_changes_run ON changes(run_id);
CREATE INDEX IF NOT EXISTS idx_health_run ON source_health(run_id);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def start_run(conn: sqlite3.Connection, run_id: str) -> None:
    conn.execute("INSERT OR REPLACE INTO runs(run_id, started) VALUES (?, ?)", (run_id, now_iso()))
    conn.commit()


def finish_run(conn: sqlite3.Connection, run_id: str, counts: dict) -> None:
    conn.execute(
        """UPDATE runs SET finished=?, sources_ok=?, sources_fail=?,
           new_count=?, changed_count=?, gone_count=? WHERE run_id=?""",
        (
            now_iso(),
            counts.get("sources_ok", 0),
            counts.get("sources_fail", 0),
            counts.get("new", 0),
            counts.get("changed", 0),
            counts.get("gone", 0),
            run_id,
        ),
    )
    conn.commit()


def record_health(conn: sqlite3.Connection, run_id: str, source_id: str, status: str, detail: str = "", items: int = 0) -> None:
    conn.execute(
        "INSERT INTO source_health(run_id, source_id, status, detail, items) VALUES (?,?,?,?,?)",
        (run_id, source_id, status, detail[:400], items),
    )


def ingest(conn: sqlite3.Connection, run_id: str, items: list, seen_uids: set[str]) -> dict:
    """Insert new docs, detect hash changes, never duplicate.

    `seen_uids` accumulates every uid returned in this run across all sources, so
    the 'gone' pass can distinguish 'not in this source' from 'not anywhere'.
    """
    counts = {"new": 0, "changed": 0, "unchanged": 0}
    at = now_iso()

    for item in items:
        row = conn.execute(
            "SELECT body_hash, title, status FROM docs WHERE uid=?", (item.uid,)
        ).fetchone()
        seen_uids.add(item.uid)

        if row is None:
            conn.execute(
                """INSERT INTO docs(uid, source_id, source_name, country, lang, role, title, url,
                   published, summary, body_hash, topics, kind, deadline, first_seen, last_seen,
                   times_seen, status)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,'active')""",
                (
                    item.uid, item.source_id, item.source_name, item.country, item.lang,
                    item.role, item.title, item.url, item.published, item.summary,
                    item.body_hash, ",".join(item.topics), item.kind, item.deadline, at, at,
                ),
            )
            conn.execute(
                "INSERT INTO changes(run_id, uid, change, detail, at) VALUES (?,?,?,?,?)",
                (run_id, item.uid, "new", item.title[:300], at),
            )
            counts["new"] += 1
            continue

        if row["body_hash"] != item.body_hash:
            conn.execute(
                """UPDATE docs SET body_hash=?, title=?, summary=?, published=?, url=?,
                   topics=?, kind=?, deadline=?, last_seen=?, times_seen=times_seen+1,
                   status='active' WHERE uid=?""",
                (
                    item.body_hash, item.title, item.summary, item.published, item.url,
                    ",".join(item.topics), item.kind, item.deadline, at, item.uid,
                ),
            )
            conn.execute(
                "INSERT INTO changes(run_id, uid, change, detail, at) VALUES (?,?,?,?,?)",
                (run_id, item.uid, "changed", f"{row['title'][:140]} -> {item.title[:140]}", at),
            )
            counts["changed"] += 1
            continue

        conn.execute(
            "UPDATE docs SET last_seen=?, times_seen=times_seen+1, status='active' WHERE uid=?",
            (at, item.uid),
        )
        counts["unchanged"] += 1

    conn.commit()
    return counts


def mark_gone(conn: sqlite3.Connection, run_id: str, seen_uids: set[str]) -> int:
    """Docs that were active but did not appear anywhere in this run.

    Absence of a notice is not evidence of withdrawal; the brief says so.
    """
    at = now_iso()
    rows = conn.execute("SELECT uid, title FROM docs WHERE status='active'").fetchall()
    gone = 0
    for row in rows:
        if row["uid"] in seen_uids:
            continue
        conn.execute("UPDATE docs SET status='gone' WHERE uid=?", (row["uid"],))
        conn.execute(
            "INSERT INTO changes(run_id, uid, change, detail, at) VALUES (?,?,?,?,?)",
            (run_id, row["uid"], "gone", row["title"][:300], at),
        )
        gone += 1
    conn.commit()
    return gone


def changes_for_run(conn: sqlite3.Connection, run_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT c.change, c.detail, d.* FROM changes c JOIN docs d ON d.uid = c.uid
           WHERE c.run_id=? ORDER BY c.change, d.country, d.source_id""",
        (run_id,),
    ).fetchall()


def source_health_for_run(conn: sqlite3.Connection, run_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM source_health WHERE run_id=? ORDER BY status, source_id", (run_id,)
    ).fetchall()


def list_docs(conn: sqlite3.Connection, *, topic: str | None = None, country: str | None = None,
              kind: str | None = None, since: str | None = None, q: str | None = None,
              limit: int = 100) -> list[sqlite3.Row]:
    where = ["status != 'gone'"]
    args: list = []
    if topic:
        where.append("(',' || topics || ',') LIKE ?")
        args.append(f"%,{topic},%")
    if country:
        where.append("country = ?")
        args.append(country.upper())
    if kind:
        where.append("kind = ?")
        args.append(kind)
    if since:
        where.append("(published >= ? OR last_seen >= ?)")
        args.extend([since, since])
    if q:
        where.append("(lower(title) LIKE ? OR lower(summary) LIKE ?)")
        like = f"%{q.lower()}%"
        args.extend([like, like])
    sql = f"SELECT * FROM docs WHERE {' AND '.join(where)} ORDER BY COALESCE(published, last_seen) DESC LIMIT ?"
    args.append(limit)
    return conn.execute(sql, args).fetchall()


def recent_runs(conn: sqlite3.Connection, limit: int = 10) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM runs ORDER BY started DESC LIMIT ?", (limit,)).fetchall()
