# reg-radar

Evidence-led regulatory radar for NIS2 / DORA / CRA / national cyber rules.
It watches official feeds, records what changed, and renders a brief where every
item points back to a primary source.

Built for the boring but expensive problem: "what moved, where, since last week,
and what does the source actually say?" Not a newsletter. Not legal advice.

## What it does

- Pulls official RSS/Atom feeds (CERT-FR, CERT-PL, NCSC UK, EC Digital Strategy, EC Press Corner).
- Normalizes items, dedupes by stable ID, classifies by topic/kind.
- Stores state in SQLite and detects `new` / `changed` / `gone`.
- Emits an evidence CSV (`source, url, date, quote, grade, kind`) and a Markdown brief.
- Keeps an obligation matrix (`data/obligations.csv`) for "who must do what, by when" rows,
  with explicit `unverified` status when a quote is not yet captured.

## Why this shape

Most regulatory trackers fail in two ways: they scrape everything noisily, or
they summarize without evidence. reg-radar is conservative:

- **Source first.** A row without a URL/quote is not evidence.
- **Stateful diff.** The useful output is the delta, not 200 headlines.
- **Honest gaps.** Feeds that are broken/blocked are listed as pending; nothing is invented.
- **No LLM required.** Classification is deterministic rules over titles/summaries.

## Quick start

```bash
python -m unittest discover -s tests -v

# dry/offline run against fixtures
python -m regradar collect --fixtures tests/fixtures --db data/regradar.db --out out
python -m regradar brief   --db data/regradar.db --out out --obligations data/obligations.csv

# live run (uses network)
python -m regradar collect --db data/regradar.db --out out
python -m regradar brief   --db data/regradar.db --out out --obligations data/obligations.csv
```

No third-party dependencies. Python 3.11+.

## Output

`out/latest/brief.md` contains:

- Regulatory movement (NIS2/DORA/CRA/KSC focus)
- Deadlines stated explicitly in sources
- Operational signal (context, not law)
- Items no longer returned by feed (not treated as withdrawal)
- Source health (ok/fail, HTTP status)
- Obligation matrix with verified / unverified coverage

`out/latest/evidence.csv` columns:

```text
subject, claim, source_name, source_url, retrieved_at, language, reliability, credibility, quote, kind
```

## Sample (real run)

A real run (2026-12-03, 5/5 sources OK, 180 items) is included in `out/latest/`.
The feed window surfaced no new NIS2/DORA/CRA regulatory item that day, so the
brief says so plainly instead of padding.

The obligation matrix is the durable part:

| Obligation | Deadline | Status |
|---|---:|---|
| NIS2 transposition (Directive 2022/2555) | 2024-10-17 | verified (quoted) |
| CRA reporting obligations for actively exploited vulnerabilities / severe incidents | 2026-09-11 | verified (quoted) |
| CRA main obligations apply | 2027-12-11 | verified (quoted) |
| DORA applies to financial entities | 2025-01-17 | unverified (source access note) |
| PL KSC / NIS2 national duties | depends on national act | unverified (needs PL primary text) |

The point: a missed obligation is worse than a missed headline, so unverified rows
stay visible until a primary quote is captured.

## Sources

Live feeds (checked): CERT-PL, CERT-FR (ANSSI/CERT-FR), NCSC UK, European
Commission Digital Strategy, European Commission Press Corner.

Planned/pending (no stable feed / blocked / needs HTML adapter): BSI, NCSC-NL,
NÚKIB, CERT-EU RSS variants, CISA (bot-blocked to plain urllib in this
environment), national transposition portals.

See `regradar/sources.py` for the canonical list and status notes.

## Grading

Admiralty-style source grading:

- Reliability `A` = official primary source (regulator/CERT/EU institution)
- Credibility `2` = probably true (official publication), upgraded only with corroboration rules

Grades are labels for evidence handling; they are not legal conclusions.

## Limits

- Feed monitoring is not legal monitoring. A feed miss is not "nothing happened".
- "No longer returned by feed" is not withdrawal/repeal.
- The tool does not decide applicability. NIS2/DORA/CRA scope depends on entity/sector/role.
- No paywalled sources, no private data, no scraping behind logins.

## Tests

```bash
python -m unittest discover -s tests -v
```

Covers: parsing, dedupe, state transitions, deadline/kind detection, obligation
matrix rendering, and "unverified stays visible".

## License

MIT