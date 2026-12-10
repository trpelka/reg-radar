"""Network fetch with a real User-Agent, a timeout and no dependency."""

from __future__ import annotations

import gzip
import io
import ssl
import urllib.error
import urllib.request
import zlib

UA = "regradar/0.1 (+compliance monitoring; contact via published profile)"


def _context() -> ssl.SSLContext | None:
    """Prefer the certifi bundle when it exists (Windows Python often lacks the
    intermediate that public EU endpoints serve). No hard dependency."""
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001
        return None


def fetch(url: str, timeout: int = 25) -> tuple[int, str]:
    """Return (status, body). Status 0 means a transport error."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "application/rss+xml, application/xml, text/xml, */*",
            "Accept-Language": "en-GB,en;q=0.9,pl;q=0.8",
            "Cache-Control": "no-cache",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_context()) as resp:
            raw = resp.read()
            encoding = (resp.headers.get("Content-Encoding") or "").lower()
            if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            elif encoding == "deflate":
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
            charset = "utf-8"
            ctype = resp.headers.get("Content-Type") or ""
            if "charset=" in ctype:
                charset = ctype.split("charset=")[-1].split(";")[0].strip() or "utf-8"
            try:
                body = raw.decode(charset, errors="replace")
            except LookupError:
                body = raw.decode("utf-8", errors="replace")
            return resp.status, body
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except Exception as exc:  # noqa: BLE001 - transport errors are data here
        return 0, f"__ERROR__{type(exc).__name__}: {exc}"
