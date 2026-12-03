"""Small, dependency-free helpers."""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sys
import tempfile
import unicodedata
from decimal import Decimal, ROUND_HALF_UP
from html.parser import HTMLParser
from pathlib import Path

_JSON_PROGRESS = False


def set_json_progress(flag: bool) -> None:
    global _JSON_PROGRESS
    _JSON_PROGRESS = flag


def progress(event: str, **data) -> None:
    """Progress always goes to stderr so stdout stays machine-readable in --json mode."""
    if _JSON_PROGRESS:
        sys.stderr.write(json.dumps({"progress": event, **data}, default=str) + "\n")
    else:
        extra = " ".join(f"{k}={v}" for k, v in data.items())
        sys.stderr.write(f"  · {event} {extra}\n")
    sys.stderr.flush()


def round_half_up(x: float) -> int:
    return int(Decimal(str(x)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        if tag in ("br", "p", "div", "li"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(value) -> str:
    """Untrusted remote HTML -> plain text. Never rendered, never executed."""
    if value is None:
        return ""
    if isinstance(value, list):
        value = " ".join(str(v) for v in value)
    s = str(value)
    if "<" in s or "&" in s:
        p = _TextExtractor()
        try:
            p.feed(s)
            p.close()
            s = "".join(p.parts)
        except Exception:
            s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    return re.sub(r"\s+", " ", s).strip()


def fold(s: str) -> str:
    """Lowercase + strip accents for matching."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s.lower()).strip()


def slugify(s: str, max_len: int = 48) -> str:
    s = fold(s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    s = s[:max_len].rstrip("-")
    return s or "asset"


_BAD = re.compile(r'[\x00-\x1f<>:"/\\|?*]')


def safe_filename(name: str, max_len: int = 120) -> str:
    name = unicodedata.normalize("NFC", name)
    name = _BAD.sub("_", name).strip(" .")
    if name in ("", ".", ".."):
        name = "file"
    return name[:max_len]


def contained_path(root: Path, *parts: str) -> Path:
    """Join and refuse anything that escapes root (path traversal from remote names)."""
    root = root.resolve()
    p = root.joinpath(*[safe_filename(x) for x in parts]).resolve()
    if root != p and root not in p.parents:
        raise ValueError(f"refusing to write outside {root}")
    return p


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, 0o666 & ~_umask())  # mkstemp creates 0600; exported files should be readable like normal files
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _umask() -> int:
    m = os.umask(0)
    os.umask(m)
    return m


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: Path, obj) -> None:
    atomic_write_text(path, json.dumps(obj, indent=2, ensure_ascii=False, default=str) + "\n")


def sha1_file(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def short_hash(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:10]


def parse_aspect(a: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[:x/]\s*(\d+(?:\.\d+)?)\s*", a)
    if not m:
        raise ValueError(f"bad aspect {a!r}; use e.g. 9:16")
    w, h = float(m.group(1)), float(m.group(2))
    if w <= 0 or h <= 0:
        raise ValueError(f"bad aspect {a!r}")
    return (w, h)


def aspect_tag(a: str) -> str:
    return a.replace(":", "x")


def fmt_tc(seconds: float) -> str:
    seconds = max(0.0, seconds)
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds - h * 3600 - m * 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"
