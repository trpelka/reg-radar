"""Obligation matrix — the part of the product that is not news.

A feed tells you what was published. A buyer needs to know what they must do,
by when, and where the sentence is. Every row carries a verbatim quote and a
source URL, or it is labelled `unverified` with what would lift it.

No row is ever rendered as a legal conclusion: the output says what the source
says and where to check it.
"""

from __future__ import annotations

import csv
import os
from datetime import date, datetime


def load(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if (r.get("obligation") or "").strip()]
    for r in rows:
        r["status"] = (r.get("status") or "unverified").strip()
        r["verified"] = r["status"].lower().startswith("verified")
        r["deadline"] = (r.get("deadline") or "").strip()
    return rows


def _when(raw: str) -> tuple[int, str]:
    if not raw:
        return (1, "")
    try:
        due = datetime.strptime(raw[:10], "%Y-%m-%d").date()
    except ValueError:
        return (1, raw)
    return (0, (due - date.today()).days.__str__().rjust(6, "0"))


def _sort_key(row: dict) -> tuple:
    """Verified rows first, then by date; unverified last but never hidden."""
    if not row["verified"]:
        return (2, row["deadline"] or "9999")
    return (0 if row["deadline"] else 1, row["deadline"] or "9999")


def render(rows: list[dict]) -> list[str]:
    lines: list[str] = []
    if not rows:
        return ["_No obligation matrix found. Pass `--obligations data/obligations.csv`._", ""]

    verified = [r for r in rows if r["verified"]]
    unverified = [r for r in rows if not r["verified"]]
    lines.append(
        f"Coverage: **{len(verified)} of {len(rows)}** obligations carry a verbatim quote from the "
        f"source. **{len(unverified)} unverified** — each names what would lift it."
    )
    lines.append("")
    for row in sorted(rows, key=_sort_key):
        due = row["deadline"] or "no date stated"
        if row["deadline"]:
            try:
                d = datetime.strptime(row["deadline"][:10], "%Y-%m-%d").date()
                delta = (d - date.today()).days
                due += f" ({'passed ' + str(abs(delta)) + 'd ago' if delta < 0 else str(delta) + 'd left'})"
            except ValueError:
                pass
        flag = "" if row["verified"] else "  **[unverified]**"
        lines.append(f"- **{row['regime']}** · {due} · {row['obligation']}{flag}")
        if row["who"]:
            lines.append(f"  who: {row['who']}")
        if row.get("quote"):
            lines.append(f"  quote: “{row['quote']}”")
        if row["status"] and not row["verified"]:
            lines.append(f"  gap: {row['status']}")
        if row.get("source_url"):
            lines.append(f"  <{row['source_url']}>")
    lines.append("")
    return lines
