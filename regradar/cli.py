"""CLI: sources | collect | brief | run."""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone

from . import brief as brief_mod
from . import fetch as fetch_mod
from . import obligations as obligations_mod
from . import sources as src
from . import store


def _out(msg: str = "") -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    print(msg)


def _run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%MZ")


def _load_sources(args) -> list[dict]:
    base = list(src.SOURCES)
    cfg = getattr(args, "config", None)
    if cfg:
        extra = src.load_config(cfg)
        base.extend(extra)
    return base


def cmd_sources(args) -> int:
    sources = _load_sources(args)
    _out(f"{'id':<12}{'country':<9}{'lang':<6}{'role':<16}verified  url")
    for s in sources:
        _out(f"{s['id']:<12}{s['country']:<9}{s['lang']:<6}{s['role']:<16}{str(s['verified']):<10}{s['url']}")
    _out("")
    _out(f"UNVERIFIED — {len(src.PENDING)} authorities without a stable feed (not covered):")
    for p in src.PENDING:
        _out(f"  {p['country']:<4}{p['authority']:<38}{p['status']:<12}{p['needs']}")
    return 0


def _load_items(source: dict, fixtures: str | None) -> tuple[int, list, str]:
    if fixtures:
        path = os.path.join(fixtures, f"{source['id']}.xml")
        if not os.path.exists(path):
            return 0, [], "fixture missing"
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        return 200, src.parse_feed(source, text), "fixture"
    status, body = fetch_mod.fetch(source["url"])
    if status == 0:
        return 0, [], (body or "transport error")[:300]
    if status != 200:
        return status, [], f"HTTP {status}"
    items = src.parse_feed(source, body)
    if not items:
        return status, [], "unparseable or empty feed"
    return status, items, ""


def cmd_collect(args) -> str:
    conn = store.connect(args.db)
    run_id = args.run_id or _run_id()
    store.start_run(conn, run_id)

    selected = [s for s in _load_sources(args) if not args.only or s["id"] in args.only]
    seen: set[str] = set()
    totals = {"new": 0, "changed": 0, "ok": 0, "fail": 0}

    for source in selected:
        status, items, detail = _load_items(source, args.fixtures)
        if status == 200 and items:
            counts = store.ingest(conn, run_id, items, seen)
            totals["new"] += counts["new"]
            totals["changed"] += counts["changed"]
            totals["ok"] += 1
            store.record_health(conn, run_id, source["id"], "ok", f"HTTP {status}", len(items))
            _out(f"  {source['id']:<12} ok   {len(items):>3} items  new {counts['new']:<3} changed {counts['changed']}")
        else:
            totals["fail"] += 1
            store.record_health(conn, run_id, source["id"], "fail", detail, 0)
            _out(f"  {source['id']:<12} FAIL {detail}")

    gone = store.mark_gone(conn, run_id, seen) if not args.fixtures else 0
    store.finish_run(conn, run_id, {
        "sources_ok": totals["ok"], "sources_fail": totals["fail"],
        "new": totals["new"], "changed": totals["changed"], "gone": gone,
    })
    _out(f"run {run_id}: ok {totals['ok']} / fail {totals['fail']} · new {totals['new']} · changed {totals['changed']} · gone {gone}")
    conn.close()
    _out(run_id)
    return run_id


def _render(args, run_id: str) -> int:
    conn = store.connect(args.db)
    changes = store.changes_for_run(conn, run_id)
    health = store.source_health_for_run(conn, run_id)
    row = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
    if row is None:
        _out(f"no such run: {run_id}")
        return 1
    counts = {
        "new": row["new_count"], "changed": row["changed_count"], "gone": row["gone_count"],
        "sources_ok": row["sources_ok"], "sources_fail": row["sources_fail"],
    }
    os.makedirs(args.out, exist_ok=True)
    md = brief_mod.render_brief(run_id, changes, health, counts, args.days,
                                focus={f for f in getattr(args, "focus", []) if f},
                                obligation_rows=obligations_mod.load(getattr(args, "obligations", "")))
    md_path = os.path.join(args.out, "brief.md")
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(md)
    csv_path = os.path.join(args.out, "evidence.csv")
    n = brief_mod.write_evidence(changes, csv_path)
    _out(f"wrote {md_path} ({len(md.splitlines())} lines)")
    _out(f"wrote {csv_path} ({n} evidence rows)")
    conn.close()
    return 0


def cmd_run(args) -> int:
    if args.run_id:
        return _render(args, args.run_id)
    run_id = cmd_collect(args)
    return _render(args, run_id)


def cmd_brief(args) -> int:
    conn = store.connect(args.db)
    row = conn.execute("SELECT run_id FROM runs ORDER BY started DESC LIMIT 1").fetchone()
    conn.close()
    if row is None:
        _out("no runs in this database yet — run `collect` first")
        return 1
    return _render(args, args.run_id or row["run_id"])



def cmd_list(args) -> int:
    conn = store.connect(args.db)
    rows = store.list_docs(
        conn,
        topic=args.topic or None,
        country=args.country or None,
        kind=args.kind or None,
        since=args.since or None,
        q=args.q or None,
        limit=args.limit,
    )
    conn.close()
    if getattr(args, "json", False):
        import json
        _out(json.dumps([dict(r) for r in rows], ensure_ascii=False, indent=2))
        return 0
    for r in rows:
        topics = (r["topics"] or "").strip()
        _out(f"[{r['published'] or r['last_seen'][:10]}] {r['country']:<3} {r['kind']:<12} {r['title']}")
        _out(f"  {r['source_name']} | {topics} | {r['url']}")
    _out(f"{len(rows)} item(s)")
    return 0


def cmd_changes(args) -> int:
    conn = store.connect(args.db)
    run_id = args.run_id
    if not run_id:
        row = conn.execute("SELECT run_id FROM runs ORDER BY started DESC LIMIT 1").fetchone()
        if row is None:
            _out("no runs yet")
            return 1
        run_id = row["run_id"]
    rows = store.changes_for_run(conn, run_id)
    conn.close()
    if getattr(args, "json", False):
        import json
        _out(json.dumps([dict(r) for r in rows], ensure_ascii=False, indent=2))
        return 0
    _out(f"run {run_id}: {len(rows)} change(s)")
    for r in rows:
        _out(f"- {r['change']:<7} {r['country']:<3} {r['title']}")
        _out(f"  {r['url']}")
    return 0


def cmd_export(args) -> int:
    conn = store.connect(args.db)
    rows = store.list_docs(conn, topic=args.topic or None, country=args.country or None,
                           kind=args.kind or None, since=args.since or None, q=args.q or None,
                           limit=args.limit)
    conn.close()
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    if args.format == "json":
        import json
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump([dict(r) for r in rows], fh, ensure_ascii=False, indent=2)
    else:
        import csv
        fields = ["uid","source_id","source_name","country","lang","role","title","url","published","summary","topics","kind","deadline","first_seen","last_seen","status"]
        with open(args.out, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            for r in rows:
                w.writerow({k: r[k] for k in fields})
    _out(f"exported {len(rows)} row(s) to {args.out}")
    return 0
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="regradar", description="NIS2 / DORA / CRA regulatory radar")
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp):
        sp.add_argument("--db", default=os.path.join("data", "regradar.db"))
        sp.add_argument("--out", default=os.path.join("out", "latest"))
        sp.add_argument("--days", type=int, default=30, help="window label for the brief")
        sp.add_argument("--only", default="", help="comma-separated source ids")
        sp.add_argument("--fixtures", default=None, help="directory of <source-id>.xml instead of network")
        sp.add_argument("--config", default=None, help="JSON config with extra RSS/Atom sources")
        sp.add_argument("--focus", default="nis2,dora,cra,ksc-pl",
                        help="comma-separated topics that count as regulatory (default: nis2,dora,cra,ksc-pl)")
        sp.add_argument("--obligations", default=os.path.join("data", "obligations.csv"),
                        help="obligation matrix CSV")
        sp.add_argument("--run-id", default=None)

    s = sub.add_parser("sources", help="list feeds and known gaps")
    s.add_argument("--config", default=None, help="JSON config with extra RSS/Atom sources")
    s.set_defaults(func=cmd_sources)

    c = sub.add_parser("collect", help="fetch feeds and record changes")
    common(c)
    c.set_defaults(func=cmd_collect)

    b = sub.add_parser("brief", help="render the brief for an existing run")
    common(b)
    b.set_defaults(func=cmd_brief)

    r = sub.add_parser("run", help="collect then render")
    common(r)
    r.set_defaults(func=cmd_run)

    ls = sub.add_parser("list", help="query stored documents")
    ls.add_argument("--db", default=os.path.join("data", "regradar.db"))
    ls.add_argument("--topic", default="")
    ls.add_argument("--country", default="")
    ls.add_argument("--kind", default="")
    ls.add_argument("--since", default="")
    ls.add_argument("--q", default="", help="title/summary substring (case-insensitive)")
    ls.add_argument("--limit", type=int, default=50)
    ls.add_argument("--json", action="store_true")
    ls.set_defaults(func=cmd_list)

    ch = sub.add_parser("changes", help="show changes recorded in a run")
    ch.add_argument("--db", default=os.path.join("data", "regradar.db"))
    ch.add_argument("--run-id", default=None)
    ch.add_argument("--json", action="store_true")
    ch.set_defaults(func=cmd_changes)

    ex = sub.add_parser("export", help="export stored documents to JSON/CSV")
    ex.add_argument("--db", default=os.path.join("data", "regradar.db"))
    ex.add_argument("--out", required=True)
    ex.add_argument("--format", choices=["json", "csv"], default="json")
    ex.add_argument("--topic", default="")
    ex.add_argument("--country", default="")
    ex.add_argument("--kind", default="")
    ex.add_argument("--since", default="")
    ex.add_argument("--q", default="")
    ex.add_argument("--limit", type=int, default=5000)
    ex.set_defaults(func=cmd_export)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "only", ""):
        args.only = [x.strip() for x in args.only.split(",") if x.strip()]
    else:
        args.only = []
    if getattr(args, "focus", None):
        args.focus = [x.strip() for x in args.focus.split(",") if x.strip()]

    if args.command in ("collect", "run"):
        os.makedirs(os.path.dirname(args.db) or ".", exist_ok=True)

    result = args.func(args)
    if isinstance(result, str):
        return 0
    return int(result)
