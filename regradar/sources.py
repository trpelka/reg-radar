"""Source registry, feed parsing and per-item classification.

Deliberately stdlib-only so the tool runs on a bare Python install and can be
scheduled by GitHub Actions without a dependency step.

Every source here was probed live on 2026-12-03. Sources that answered with a
real feed are in SOURCES. Authorities whose sites have no stable machine feed
are in PENDING with the URL that failed, so nobody has to rediscover it and
nobody is tempted to scrape a SPA and pretend the result is reliable.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from html import unescape

# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------

SOURCES: list[dict] = [
    {
        "id": "cert-pl",
        "name": "CERT Polska (NASK)",
        "country": "PL",
        "lang": "pl",
        "url": "https://cert.pl/feed/",
        "role": "national CERT",
        "verified": True,
    },
    {
        "id": "cert-fr",
        "name": "CERT-FR (ANSSI)",
        "country": "FR",
        "lang": "fr",
        "url": "https://www.cert.ssi.gouv.fr/feed/",
        "role": "national CERT",
        "verified": True,
    },
    {
        "id": "ncsc-uk",
        "name": "NCSC UK",
        "country": "GB",
        "lang": "en",
        "url": "https://www.ncsc.gov.uk/api/1/services/v1/report-rss-feed.xml",
        "role": "national CERT",
        "verified": True,
        "note": "not EU law — supplier relevance only",
    },
    {
        "id": "ec-digital",
        "name": "European Commission — Digital Strategy",
        "country": "EU",
        "lang": "en",
        "url": "https://digital-strategy.ec.europa.eu/en/rss.xml",
        "role": "EU policy",
        "verified": True,
    },
    {
        "id": "ec-press",
        "name": "European Commission — Press Corner",
        "country": "EU",
        "lang": "en",
        "url": "https://ec.europa.eu/commission/presscorner/api/rss?language=en",
        "role": "EU policy",
        "verified": True,
    },
]

# Probed on 2026-12-03, no usable feed. Kept as a work list, not as coverage.
PENDING: list[dict] = [
    {"country": "US", "authority": "CISA", "url": "https://www.cisa.gov/cybersecurity-advisories/all.xml", "status": "403 to urllib (200 in browser)", "needs": "browser-UA fetch or CI runner"},
    {"country": "DE", "authority": "BSI", "url": "https://www.bsi.bund.de/SiteGlobals/Functions/RSSFeed/DE/RSSNewsfeed/RSS_Newsfeed.xml", "status": "404", "needs": "HTML adapter or newsletter import"},
    {"country": "ES", "authority": "INCIBE", "url": "https://www.incibe.es/incibe/sala-de-prensa/rss", "status": "html only", "needs": "HTML adapter"},
    {"country": "IT", "authority": "ACN", "url": "https://www.acn.gov.it/", "status": "untested", "needs": "source discovery"},
    {"country": "NL", "authority": "NCSC-NL", "url": "https://www.ncsc.nl/rss", "status": "SPA html", "needs": "HTML adapter"},
    {"country": "SE", "authority": "MSB", "url": "https://www.msb.se/sv/aktuellt/rss", "status": "404", "needs": "HTML adapter"},
    {"country": "NO", "authority": "NSM", "url": "https://www.nsm.stat.no/rss", "status": "html only", "needs": "HTML adapter"},
    {"country": "DK", "authority": "CFCS", "url": "https://www.cfcs.dk/da/nyheder/rss", "status": "html only", "needs": "HTML adapter"},
    {"country": "FI", "authority": "Traficom", "url": "https://www.traficom.fi/en/rss", "status": "404", "needs": "HTML adapter"},
    {"country": "CZ", "authority": "NUKIB", "url": "https://www.nukib.cz/en/news/rss", "status": "404", "needs": "HTML adapter"},
    {"country": "PL", "authority": "Ministerstwo Cyfryzacji (KSC/NIS2)", "url": "https://www.gov.pl/web/cyfryzacja", "status": "html only", "needs": "HTML adapter — highest value for the PL product"},
]

# --------------------------------------------------------------------------
# Classification
# --------------------------------------------------------------------------

TOPICS: dict[str, re.Pattern] = {
    "nis2": re.compile(r"\bnis\s*-?\s*2\b|2022/2555|network and information security", re.I),
    "dora": re.compile(r"\bdora\b|2022/2554|digital operational resilience|operational resilience", re.I),
    "cra": re.compile(r"cyber[-\s]?resilience act|\bcra\b|2024/2847", re.I),
    "ai-act": re.compile(r"\bai act\b|2024/1689|artificial intelligence act", re.I),
    "gdpr": re.compile(r"\bgdpr\b|\brodo\b|2016/679", re.I),
    "ksc-pl": re.compile(r"\bksc\b|krajowy system cyberbezpiecze|s46|krajow(?:y|ego) systemu cyberbezpiecze", re.I),
    "supply-chain": re.compile(r"supply[-\s]?chain|łańcuch dostaw|lieferkette|chaîne d'approvisionnement", re.I),
}

KIND_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("regulation", re.compile(r"\b(rozporządzenie|dyrektywa|ustawa|regulation|directive|implementing|delegated|\brts\b|\bits\b|entry into force|wchodzi w życie)\b", re.I)),
    ("consultation", re.compile(r"\b(konsultacje|consultation|call for evidence|opinia publiczna)\b", re.I)),
    ("guidance", re.compile(r"\b(wytyczne|rekomendacje|guidance|guidelines|guide|good practice|best practice|poradnik|handbook)\b", re.I)),
    ("incident", re.compile(r"(vuln[eé]rab|podatnoś\w*|schwachstell\w*|\bluka\b|\bavis\b|\balert\w*\b|zagrożeni\w*|exploit|cve-\d{4}-\d+|ransomware|\batak\w*)", re.I)),
    ("report", re.compile(r"\b(raport|report|annual review|sprawozdanie|analiza)\b", re.I)),
]

DEADLINE_WORDS = re.compile(
    r"(deadline|due|by|before|no later than|termin|do dnia|najpóźniej|nie później niż|"
    r"przed|frist|bis|délai|avant|au plus tard|plazo|antes del|entro|termine|scadenza|"
    r"prazo|até|apply from|applies from|stosuje się od|obowiązuje od)",
    re.I,
)

MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "januar": 1, "februar": 2, "märz": 3, "mai": 5, "juni": 6, "juli": 7, "oktober": 10, "dezember": 12,
    "stycznia": 1, "lutego": 2, "marca": 3, "kwietnia": 4, "maja": 5, "czerwca": 6,
    "lipca": 7, "sierpnia": 8, "września": 9, "października": 10, "listopada": 11, "grudnia": 12,
    "janvier": 1, "février": 2, "mars": 3, "avril": 4, "juin": 6, "juillet": 7,
    "août": 8, "septembre": 9, "octobre": 10, "novembre": 11, "décembre": 12,
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def clean(text: str | None) -> str:
    if not text:
        return ""
    return _WS_RE.sub(" ", unescape(_TAG_RE.sub(" ", text))).strip()


def normalize(text: str) -> str:
    """Lowercase + fold diacritics, for matching only. Never for display."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def detect_topics(*texts: str) -> list[str]:
    blob = " ".join(t for t in texts if t)
    return [name for name, pat in TOPICS.items() if pat.search(blob)]


def detect_kind(title: str, summary: str = "") -> str:
    """Classify from the title only.

    Feed summaries carry boilerplate that mentions 'regulation' in almost every
    item, which made the first live run label DSA enforcement news as
    regulation. The title is the only field a reader would accept as evidence
    for the label, so it is the only field used.
    """
    blob = title
    for kind, pat in KIND_PATTERNS:
        if pat.search(blob):
            return kind
    return "notice"


def detect_deadline(*texts: str) -> str:
    """Return a raw date string only when it sits next to a deadline word.

    No inference: if the sentence does not say 'by/termin/deadline', nothing is
    returned. A wrong deadline is worse than a blank one.
    """
    blob = clean(" ".join(t for t in texts if t))
    for m in DEADLINE_WORDS.finditer(blob):
        window = blob[m.end(): m.end() + 80]
        iso = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", window)
        if iso:
            return iso.group(0)
        dotted = re.search(r"\b(\d{1,2})[./](\d{1,2})[./](20\d{2})\b", window)
        if dotted:
            d, mo, y = dotted.groups()
            return f"{y}-{int(mo):02d}-{int(d):02d}"
        named = re.search(r"\b(\d{1,2})\s+([A-Za-zÀ-ž]+)\.?\s+(20\d{2})\b", window)
        if named:
            day, month, year = named.groups()
            num = MONTHS.get(normalize(month).strip("."))
            if num:
                return f"{year}-{num:02d}-{int(day):02d}"
    return ""


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _first_text(node: ET.Element, *names: str) -> str:
    for child in node:
        if _local(child.tag) in names:
            if child.text and child.text.strip():
                return child.text.strip()
            href = child.get("href")
            if href:
                return href
    return ""


_UID_KEYS = ("utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "fbclid", "gclid")


def normalize_url(url: str) -> str:
    if not url:
        return ""
    base, _, frag = url.partition("#")
    if "?" in base:
        path, _, query = base.partition("?")
        kept = [p for p in query.split("&") if p and p.split("=")[0].lower() not in _UID_KEYS]
        base = path + (("?" + "&".join(kept)) if kept else "")
    else:
        path = base
    if "://" in base:
        scheme, _, rest = base.partition("://")
        host, _, tail = rest.partition("/")
        base = f"{scheme}://{host.lower()}" + (("/" + tail) if tail else "")
    return base.rstrip("/") or path.rstrip("/")


@dataclass
class Item:
    uid: str
    title: str
    url: str
    published: str
    summary: str
    source_id: str
    source_name: str
    country: str
    lang: str
    role: str
    topics: list[str]
    kind: str
    deadline: str

    @property
    def body_hash(self) -> str:
        basis = f"{self.title}\n{self.summary}".strip()
        return hashlib.sha1(basis.encode("utf-8")).hexdigest()


def make_uid(*candidates: str) -> str:
    for c in candidates:
        if c:
            basis = normalize_url(c) if c.startswith("http") else c.strip()
            return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:20]
    return ""


def parse_feed(source: dict, text: str) -> list[Item]:
    """Parse RSS 2.0 or Atom. Returns [] on anything unparseable — never guesses."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []

    items: list[Item] = []
    for node in root.iter():
        if _local(node.tag) not in ("item", "entry"):
            continue
        title = clean(_first_text(node, "title"))
        if not title:
            continue
        url = _first_text(node, "link")
        if not url.startswith("http"):
            url = ""
        guid = _first_text(node, "guid", "id")
        published = clean(_first_text(node, "pubdate", "published", "updated", "date"))
        summary = clean(_first_text(node, "description", "summary", "content", "encoded"))
        uid = make_uid(guid, url, title)
        items.append(
            Item(
                uid=uid,
                title=title,
                url=normalize_url(url) if url else normalize_url(guid),
                published=published,
                summary=summary[:600],
                source_id=source["id"],
                source_name=source["name"],
                country=source["country"],
                lang=source["lang"],
                role=source["role"],
                topics=detect_topics(title, summary),
                kind=detect_kind(title, summary),
                deadline=detect_deadline(title, summary),
            )
        )
    return items


def load_config(path: str) -> list[dict]:
    # Load extra sources from JSON: {"sources":[{"id","name","country","lang","url","role","verified"?}, ...]}
    # Only http(s) URLs accepted. verified defaults False unless explicitly set true.
    import json
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    items = data.get("sources") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("config must be a list or {'sources': [...]} ")
    out = []
    seen = set()
    for raw in items:
        if not isinstance(raw, dict):
            continue
        sid = str(raw.get("id") or "").strip()
        url = str(raw.get("url") or "").strip()
        name = str(raw.get("name") or sid).strip()
        if not sid or not url:
            continue
        if not url.startswith(("http://", "https://")):
            continue
        if sid in seen:
            continue
        seen.add(sid)
        out.append({
            "id": sid,
            "name": name,
            "country": str(raw.get("country") or "??").upper()[:4],
            "lang": str(raw.get("lang") or "en").lower()[:8],
            "url": url,
            "role": str(raw.get("role") or "custom feed"),
            "verified": bool(raw.get("verified", False)),
        })
    return out
