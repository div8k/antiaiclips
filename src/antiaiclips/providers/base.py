"""Shared provider helpers: dates with precision, URL hygiene."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], 1)}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def parse_date(value, field: str, source: str | None) -> dict | None:
    """Return {value, year, precision, field, source, raw} or None. Never guesses a
    more precise date than the text supports."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    s = raw.lower()
    m = re.search(r"\b(1[5-9]\d\d|20\d\d)-(\d\d)-(\d\d)", s)
    if m:
        y, mo, d = map(int, m.groups())
        # IA stores bare years as YYYY-01-01T00:00:00Z; treat Jan 1 midnight as year precision
        if mo == 1 and d == 1 and ("t00:00:00" in s or len(s) == 10) and field in ("date", "year"):
            return {"value": f"{y:04d}", "year": y, "precision": "year", "field": field, "source": source, "raw": raw}
        return {"value": f"{y:04d}-{mo:02d}-{d:02d}", "year": y, "precision": "day", "field": field, "source": source, "raw": raw}
    m = re.search(r"\b(\d{1,2})\s+(" + "|".join(MONTHS) + r")\s+(1[5-9]\d\d|20\d\d)\b", s)
    if m:
        d, mo, y = int(m.group(1)), MONTHS[m.group(2)], int(m.group(3))
        return {"value": f"{y:04d}-{mo:02d}-{d:02d}", "year": y, "precision": "day", "field": field, "source": source, "raw": raw}
    m = re.search(r"\b(" + "|".join(MONTHS) + r")\s+(\d{1,2}),?\s+(1[5-9]\d\d|20\d\d)\b", s)
    if m:
        mo, d, y = MONTHS[m.group(1)], int(m.group(2)), int(m.group(3))
        return {"value": f"{y:04d}-{mo:02d}-{d:02d}", "year": y, "precision": "day", "field": field, "source": source, "raw": raw}
    m = re.search(r"\b(1[5-9]\d\d|20\d\d)-(\d\d)\b", s)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12:
            return {"value": f"{y:04d}-{mo:02d}", "year": y, "precision": "month", "field": field, "source": source, "raw": raw}
    m = re.search(r"\b(1[5-9]\d)(\d)s\b", s)
    if m:
        y = int(m.group(1) + m.group(2))
        return {"value": f"{y}s", "year": y, "precision": "decade", "field": field, "source": source, "raw": raw}
    years = re.findall(r"\b(1[5-9]\d\d|20\d\d)\b", s)
    if years:
        y = int(years[0])
        prec = "approximate" if re.search(r"\b(c\.|ca\.|circa|about|around|\?)", s) else "year"
        return {"value": f"{y:04d}", "year": y, "precision": prec, "field": field, "source": source, "raw": raw}
    return None


def strip_tracking(url: str | None) -> str | None:
    if not url:
        return url
    parts = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(parts.query) if not k.startswith("utm_")]
    if parts.scheme == "" and url.startswith("//"):
        parts = urlsplit("https:" + url)
    return urlunsplit((parts.scheme or "https", parts.netloc, parts.path, urlencode(q), ""))


VIDEO_EXT = (".mp4", ".webm", ".mov", ".ogv", ".m4v", ".mkv", ".mpeg", ".mpg", ".avi")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp")
