"""Rendering: a one-page brief plus evidence rows in intel-core's CSV schema.

Grading follows the Admiralty convention already used by `intel-core` in this
workspace, without importing it, so reg-radar stays installable on its own.

Reliability  A = official authority, B = recognised republisher, C = vendor/press.
Credibility  1 = corroborated by an independent source in this run,
             2 = single authoritative source, probably true,
             3 = single non-authoritative source.
"""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from datetime import date, datetime

from . import obligations as obligations_mod

REGULATORY_TOPICS = {"nis2", "dora", "cra", "ai-act", "ksc-pl"}

_TOKEN_RE = re.compile(r"[a-z0-9]{4,}")


def _tokens(title: str) -> set[str]:
    return set(_TOKEN_RE.findall(title.lower()))


def corroboration(docs: list) -> dict[str, list[str]]:
    """uid -> other source names whose title is near-identical."""
    out: dict[str, list[str]] = defaultdict(list)
    for i, a in enumerate(docs):
        ta = _tokens(a["title"])
        if not ta:
            continue
        for b in docs[i + 1:]:
            if a["source_id"] == b["source_id"]:
                continue
            tb = _tokens(b["title"])
            if not tb:
                continue
            overlap = len(ta & tb) / len(ta | tb)
            if overlap >= 0.55:
                out[a["uid"]].append(b["source_name"])
                out[b["uid"]].append(a["source_name"])
    return out


def grade(doc, corroborated_by: list[str]) -> tuple[str, str]:
    reliability = "A" if doc["role"] in ("EU policy", "national CERT") else "B"
    if reliability == "A":
        credibility = "1" if corroborated_by else "2"
    else:
        credibility = "2" if corroborated_by else "3"
    return reliability, credibility


def confidence_label(rel: str, cred: str) -> str:
    if rel == "A" and cred == "1":
        return "HIGH"
    if rel in ("A", "B") and cred in ("1", "2"):
        return "MODERATE"
    return "LOW"


def is_regulatory(doc, focus: set[str] | None = None) -> bool:
    topics = set((doc["topics"] or "").split(",")) - {""}
    return doc["kind"] == "regulation" or bool(topics & (focus or REGULATORY_TOPICS))


def days_left(raw: str) -> str:
    try:
        due = datetime.strptime(raw[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return ""
    delta = (due - date.today()).days
    if delta < 0:
        return f"passed {abs(delta)}d ago"
    return f"{delta}d left"


def _row(doc, corr: list[str]) -> str:
    rel, cred = grade(doc, corr)
    topics = (doc["topics"] or "").replace(",", " ")
    bits = [f"`{doc['country']}`", f"**{doc['title']}**"]
    meta = [doc["source_name"], doc["kind"], f"{rel}{cred}", confidence_label(rel, cred)]
    if topics:
        meta.append(topics.strip())
    if doc["deadline"]:
        left = days_left(doc["deadline"])
        meta.append(f"deadline {doc['deadline']}" + (f" ({left})" if left else ""))
    if corr:
        meta.append("corroborated: " + ", ".join(sorted(set(corr))))
    line = " · ".join(bits) + "\n  " + " · ".join(meta)
    if doc["url"]:
        line += f"\n  <{doc['url']}>"
    return line


def render_brief(run_id: str, changes: list, health: list, counts: dict, window_days: int,
                 focus: set[str] | None = None, obligation_rows: list | None = None) -> str:
    docs = [dict(row) for row in changes]
    corr = corroboration(docs)

    live = [d for d in docs if d["change"] != "gone"]
    gone = [d for d in docs if d["change"] == "gone"]
    reg = [d for d in live if is_regulatory(d, focus)]
    ops = [d for d in live if not is_regulatory(d, focus)]
    deadlines = [d for d in live if d["deadline"]]

    lines: list[str] = []
    lines.append(f"# Regulatory radar — {run_id}")
    lines.append("")
    lines.append(
        f"Window: last {window_days} days · new **{counts.get('new', 0)}** · "
        f"changed **{counts.get('changed', 0)}** · no longer returned **{counts.get('gone', 0)}** · "
        f"sources ok **{counts.get('sources_ok', 0)}** / fail **{counts.get('sources_fail', 0)}**"
    )
    lines.append("")
    lines.append("> Machine-collected from official authority feeds. Not legal advice. "
                 "A row is a pointer to the primary document, not a legal conclusion.")
    lines.append("")
    lines.append("> First run against a new database is a baseline. Later runs show only what moved.")
    lines.append("")

    lines.append("## Regulatory and legal movement")
    lines.append("")
    if reg:
        by_country: dict[str, list] = defaultdict(list)
        for d in reg:
            by_country[d["country"]].append(d)
        for country in sorted(by_country):
            lines.append(f"### {country}")
            lines.append("")
            for d in sorted(by_country[country], key=lambda x: x["published"] or "", reverse=True):
                lines.append("- " + _row(d, corr.get(d["uid"], [])))
            lines.append("")
    else:
        lines.append("_No regulatory item in this window. That is a fact about the feeds, not about the law._")
        lines.append("")

    lines.append("## Deadlines the text states explicitly")
    lines.append("")
    if deadlines:
        for d in sorted(deadlines, key=lambda x: x["deadline"]):
            left = days_left(d["deadline"])
            lines.append(f"- **{d['deadline']}**{' (' + left + ')' if left else ''} — {d['country']}: {d['title']} <{d['url']}>")
    else:
        lines.append("_None extracted. Dates are only recorded when the sentence itself says 'by' / 'termin'._")
    lines.append("")

    lines.append("## Obligations: who must do what, by when")
    lines.append("")
    lines.extend(obligations_mod.render(obligation_rows or []))

    lines.append("## Operational signal (context, not law)")
    lines.append("")
    if ops:
        for d in ops[:25]:
            lines.append("- " + _row(d, corr.get(d["uid"], [])))
        if len(ops) > 25:
            lines.append(f"\n_+{len(ops) - 25} more in the evidence CSV._")
    else:
        lines.append("_None._")
    lines.append("")

    lines.append("## No longer returned by the feed")
    lines.append("")
    if gone:
        for d in gone[:15]:
            lines.append(f"- `{d['country']}` {d['title']} — {d['source_name']}")
        if len(gone) > 15:
            lines.append(f"\n_+{len(gone) - 15} more in the evidence CSV._")
        lines.append("")
        lines.append("_Absence is not withdrawal. The document may have moved, aged out of the feed, "
                     "or been re-published under a new URL. Open the source before acting._")
    else:
        lines.append("_Nothing dropped out of the feeds in this run._")
    lines.append("")

    lines.append("## Source health")
    lines.append("")
    lines.append("| source | status | items | detail |")
    lines.append("|---|---|---:|---|")
    for h in health:
        lines.append(f"| {h['source_id']} | {h['status']} | {h['items']} | {(h['detail'] or '').replace('|', '/')} |")
    lines.append("")

    lines.append("## What this does not tell you")
    lines.append("")
    lines.append("- **Not legal advice.** Applicability depends on your entity's size, sector and role.")
    lines.append("- **A missing row is not a repeal.** It means the feed did not return it in this run.")
    lines.append("- **Transposition gaps are invisible here.** National implementation status must be checked in the national text.")
    lines.append("- **Language coverage is partial.** Authorities without a stable feed are listed in `regradar.sources.PENDING`.")
    lines.append("")
    return "\n".join(lines)


def write_evidence(docs: list, path: str) -> int:
    """intel-core CSV schema, so a reg-radar row can drop into the same ledger."""
    corr = corroboration([dict(d) for d in docs])
    fieldnames = ["subject", "claim", "source_name", "source_url", "retrieved_at",
                  "language", "reliability", "credibility", "quote", "kind"]
    n = 0
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for doc in docs:
            rel, cred = grade(doc, corr.get(doc["uid"], []))
            writer.writerow({
                "subject": f"{doc['country']} regulatory change",
                "claim": f"{doc['source_name']} published: {doc['title']}",
                "source_name": doc["source_name"],
                "source_url": doc["url"],
                "retrieved_at": doc["last_seen"][:10],
                "language": doc["lang"],
                "reliability": rel,
                "credibility": cred,
                "quote": doc["title"],
                "kind": doc["kind"],
            })
            n += 1
    return n
